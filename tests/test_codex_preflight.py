"""No Codex installation, credential or network access needed for these tests."""

import io
import json
import os
import subprocess
import tempfile
import time
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from ai_factory import codex_preflight as probe


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.ready = {
            "codexHome": "/private/codex", "platformFamily": "unix",
            "platformOs": "linux", "userAgent": "untrusted",
        }
        self.account = {"account": None, "requiresOpenaiAuth": True}
        self.model = {
            "id": "demo", "model": "demo", "description": "fixture", "displayName": "Demo",
            "hidden": False, "isDefault": True, "defaultReasoningEffort": "low",
            "supportedReasoningEfforts": [{"reasoningEffort": "low", "description": "fixture"}],
        }
        self.catalog = {"data": [self.model], "nextCursor": None}
        self.messages = [
            {"id": 1, "result": self.ready},
            {"method": "account/updated", "params": {"detail": "untrusted"}},
            {"id": 2, "result": self.account},
            {"id": 3, "result": self.catalog},
        ]
        self.sent = io.BytesIO()

    def exchange(self, rows):
        return probe.exchange(self.sent, iter(rows))

    def test_only_metadata_is_requested_and_results_are_sanitized(self):
        result = self.exchange(self.messages)
        calls = [json.loads(row) for row in self.sent.getvalue().splitlines()]
        self.assertEqual([call["method"] for call in calls], [
            "initialize", "initialized", "account/read", "model/list",
        ])
        self.assertIs(calls[2]["params"]["refreshToken"], False)
        self.assertEqual(result["listed_models"], 1)
        self.assertFalse(result["authenticated"])
        self.assertFalse(result["execution_authorized"])
        self.assertFalse(result["release_authorized"])
        self.assertNotIn("untrusted", json.dumps(result))
        self.assertNotIn("demo", json.dumps(result))

    def test_rejects_unexpected_requests_errors_ambiguous_ids_and_overflow(self):
        for rows in (
            [], [{"id": 1, "method": "item/commandExecution/requestApproval"}],
            [{"id": True, "result": self.ready}], [{"id": 2, "result": self.ready}],
            [{"id": 1, "error": {"message": "untrusted"}}],
            [{"id": 1, "error": None, "result": self.ready}],
            [{"method": "event"}] * 33 + self.messages,
        ):
            with self.subTest(rows=len(rows)), self.assertRaises(ValueError):
                self.exchange(rows)

    def test_wrong_home_or_unexpected_account_never_passes(self):
        self.ready["codexHome"] = "/host"
        with self.assertRaises(ValueError):
            self.exchange(self.messages)
        self.ready["codexHome"] = "/private/codex"
        for account in ({}, {"account": {"type": "apiKey"}}, {"account": False}):
            self.messages[2]["result"] = account
            with self.subTest(account=account), self.assertRaises(ValueError):
                self.exchange(self.messages)

    def test_rejects_malformed_catalogs(self):
        for catalog in ({}, {"data": ["not metadata"]}, {"data": [{"id": ""}]},
                        {"data": [self.catalog["data"][0]] * 2}):
            self.messages[3]["result"] = catalog
            with self.subTest(catalog=catalog), self.assertRaises(ValueError):
                self.exchange(self.messages)

    def test_only_visible_and_well_formed_models_count(self):
        for changes in (
            {"hidden": True}, {"hidden": 0}, {"description": False}, {"displayName": None},
            {"isDefault": 1}, {"defaultReasoningEffort": ""}, {"supportedReasoningEfforts": [{}]},
            {"supportedReasoningEfforts": "high"}, {"supportedReasoningEfforts": [None]},
        ):
            self.catalog["data"] = [{**self.model, **changes}]
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.exchange(self.messages)
        self.catalog["data"] = [{"id": "demo", "model": "demo"}]
        with self.assertRaises(ValueError):
            self.exchange(self.messages)

    def test_catalog_reports_pagination_without_returning_the_cursor(self):
        self.catalog["nextCursor"] = True
        with self.assertRaises(ValueError):
            self.exchange(self.messages)
        self.catalog["nextCursor"] = "private-cursor"
        valid = self.exchange(self.messages)
        self.assertIs(valid["more_pages"], True)
        self.assertNotIn("private-cursor", json.dumps(valid))

    def test_protocol_reader_is_bounded_and_rejects_duplicate_keys(self):
        for data in (b'{"id":1,"id":2}\n', b'[]\n', b'{}', b'{"id":NaN}\n',
                     b'{"x":"' + b'a' * 256 + b'"}\n'):
            read, write = os.pipe()
            with os.fdopen(read, "rb") as source, os.fdopen(write, "wb") as sink:
                sink.write(data)
                sink.close()
                with self.subTest(size=len(data)), self.assertRaises(ValueError):
                    next(probe.replies(source, deadline=time.monotonic() + 1, limit=128))

    def test_timeout_does_not_wait_for_an_idle_server(self):
        read, write = os.pipe()
        with os.fdopen(read, "rb") as source, os.fdopen(write, "wb"), self.assertRaises(TimeoutError):
            next(probe.replies(source, deadline=0))

    def test_invalid_binary_is_never_started(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        binary = root / "codex"
        binary.write_bytes(b"fixture")
        binary.chmod(0o700)
        link = root / "link"
        link.symlink_to(binary)
        with patch.object(subprocess, "Popen") as launch:
            for path, pin in ((binary, "0" * 64), (binary, "invalid"),
                              (link, sha256(b"fixture").hexdigest())):
                with self.subTest(path=path), self.assertRaises((OSError, ValueError)):
                    probe.check(path, pin)
            launch.assert_not_called()

    def test_offline_command_restricts_mounts_environment_and_resources(self):
        with patch.object(probe.project, "supported_host", return_value=True):
            args = probe._command(17)
        self.assertEqual(Path(args[0]).name, "bwrap")
        for flag in ("--unshare-all", "--disable-userns", "--die-with-parent",
                     "--new-session", "--clearenv"):
            self.assertIn(flag, args)
        self.assertEqual(args[args.index("--cap-drop") + 1], "ALL")
        self.assertNotIn("--share-net", args)
        mounts = [args[i:i + 3] for i, arg in enumerate(args) if "bind" in arg]
        allowed = ("/usr/lib", "/usr/lib64", "/usr/bin/python3", "/usr/bin/prlimit")
        self.assertCountEqual(mounts, [
            *[["--ro-bind", path, path] for path in allowed],
            ["--ro-bind-fd", "17", "/bin/codex"],
        ])
        self.assertCountEqual(
            [args[i + 1:i + 3] for i, arg in enumerate(args) if arg == "--setenv"],
            [["PATH", "/bin"], ["HOME", "/private/home"], ["CODEX_HOME", "/private/codex"]],
        )
        self.assertCountEqual(
            [args[i - 2:i + 2] for i, arg in enumerate(args) if arg == "--tmpfs"],
            [["--size", "16777216", "--tmpfs", "/tmp"],
             ["--size", "33554432", "--tmpfs", "/private"]],
        )
        self.assertEqual(args[args.index("--remount-ro"):args.index("--")], [
            "--remount-ro", "/", "/usr/bin/prlimit", "--cpu=5", "--nofile=128", "--fsize=16777216",
        ])

    def test_denied_sandbox_startup_never_retries_on_host(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        binary = root / "codex"
        binary.write_bytes(b"fixture")
        binary.chmod(0o700)
        pin = sha256(b"fixture").hexdigest()
        with (
            patch.object(probe.project, "supported_host") as supported,
            patch.object(subprocess, "Popen", side_effect=PermissionError) as launch,
        ):
            supported.return_value = False
            with self.assertRaisesRegex(RuntimeError, "sandbox unavailable"):
                probe.check(binary, pin)
            launch.assert_not_called()
            supported.return_value = True
            with self.assertRaises(PermissionError):
                probe.check(binary, pin)
            launch.assert_called_once()
            self.assertEqual(Path(launch.call_args.args[0][0]).name, "bwrap")
            (fd,) = launch.call_args.kwargs["pass_fds"]
            with self.assertRaises(OSError):
                os.fstat(fd)

    def test_server_stays_isolated_and_must_exit_cleanly(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        binary = root / "codex"
        binary.write_bytes(b"fixture")
        binary.chmod(0o700)
        pin = sha256(b"fixture").hexdigest()
        with (
            patch.object(probe.project, "sandbox_args", return_value=["bwrap", "--clearenv"]),
            patch.object(subprocess, "Popen") as launch,
        ):
            process = launch.return_value.__enter__.return_value
            process.stdin = io.BytesIO()
            process.wait.return_value = 1
            process.poll.return_value = 1
            read, write = os.pipe()
            with os.fdopen(write, "wb") as writer:
                for message in self.messages:
                    writer.write(json.dumps(message).encode() + b"\n")
            with os.fdopen(read, "rb") as source, self.assertRaisesRegex(ValueError, "shutdown"):
                process.stdout = source
                probe.check(binary, pin)
            args = launch.call_args.args[0]
            self.assertEqual(launch.call_args.kwargs["env"], {})
            self.assertIn("--ro-bind-fd", args)
            self.assertNotIn(str(binary), args)
            self.assertEqual(args[-4:], ["/bin/codex", "app-server", "--listen", "stdio://"])
            self.assertTrue(process.stdin.closed)
            process.stdin = io.BytesIO()
            process.poll.return_value = None
            with patch.object(probe, "exchange", side_effect=TimeoutError), self.assertRaises(TimeoutError):
                probe.check(binary, pin)
            process.kill.assert_called_once_with()

    def test_failure_does_not_echo_runtime_errors(self):
        with patch.object(probe, "check", side_effect=RuntimeError("untrusted")), \
                patch("sys.stderr", new_callable=io.StringIO) as errors:
            rc = probe.main(["--binary", "/test", "--sha256", "a" * 64])
        self.assertEqual(rc, 2)
        self.assertNotIn("untrusted", errors.getvalue())
