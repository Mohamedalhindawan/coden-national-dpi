"""One supervised Python transform through the existing private review queue."""

import fcntl
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from ai_factory import checkpoint, project, reconcile
from ai_factory import queued_review as q
from ai_factory.durable_queue import DurableQueue


class QueuedProjectTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = self.root / "operator"
        self.store.mkdir(mode=0o700)
        self.spec = self.root / "task.json"
        self.task = {
            "id": "project1", "title": "Synthetic totals", "description": "Sum the values.",
            "data_classification": "synthetic", "requested_actions": ["run_tests"],
            "estimated_cost_usd": 0, "recipe": "python-transform",
            "cases": [{"input": [1, 2], "expected": 3}],
            "review_cases": [{"input": [4519], "expected": 4519}],
        }
        self.spec.write_text(json.dumps(self.task))
        self.source = "def transform(value):\n    return sum(value)\n"
        self.result = self.root / "answer.json"
        self.branch, self.commit = "review/private", "b" * 40
        self.db = self.store / "queue.sqlite3"
        self.cli = [sys.executable, "-m", "ai_factory.queued_review", "--store", str(self.store)]

    def prepare(self):
        receipt = q.prepare_project(self.store, self.spec, self.branch, self.commit)
        self.pin = receipt["task_sha256"]
        self.answer = {"task_sha256": self.pin, "source": self.source}
        self.result.write_text(json.dumps(self.answer))
        self.result_pin = project.digest(self.result)
        return receipt

    def package(self):
        return q.package(self.store, "project1", self.pin, self.result, self.result_pin)

    def row(self):
        return DurableQueue.peek(self.db, task_id="project1")

    def scan(self):
        return reconcile.scan(self.db, self.store / "journal", self.store / "tasks")["conditions"]

    def require_sandbox(self):
        if not project.supported_host() and os.getenv("CODEN_REQUIRE_SANDBOX") != "1":
            self.skipTest("requires supported sandbox")

    def test_restored_metadata_cannot_rebind_pinned_project(self):
        self.prepare()
        self.assertEqual(q.task_status(self.store, "project1", self.pin)["condition"], "consistent_queued")
        self.assertFalse(q.store_health(self.store)["needs_attention"])
        journal = self.store / "journal"
        (journal / "project1.jsonl").unlink()
        checkpoint.create(journal, "project1", branch=self.branch, commit="c"*40)
        db = sqlite3.connect(self.db)
        self.addCleanup(db.close)
        with db:
            db.execute("UPDATE tasks SET commit_sha=?", ("c"*40,))
        with self.assertRaises(ValueError):
            q.task_status(self.store, "project1", self.pin)
        with self.assertRaises(ValueError):
            q.store_health(self.store)
        self.assertEqual(self.row()["attempts"], 0)

    def test_cli_from_queue_to_sandboxed_package_once(self):
        self.require_sandbox()
        first = json.loads(subprocess.check_output([
            *self.cli, "prepare-project", "--task", str(self.spec),
            "--branch", self.branch, "--commit", self.commit,
        ], timeout=10))
        self.assertEqual(first["status"], "queued")
        pin = first["task_sha256"]
        self.result.write_text(json.dumps({"task_sha256": pin, "source": self.source}))
        args = [*self.cli, "package", "project1", "--task-sha256", pin,
                "--codex-result", str(self.result), "--result-sha256", project.digest(self.result)]
        result = json.loads(subprocess.check_output(args, timeout=20))
        path = Path(result["directory"])
        self.assertEqual(result["status"], "awaiting_human_review")
        self.assertEqual(result["result_sha256"], project.digest(self.result))
        self.assertEqual(result["source_sha256"], sha256(self.source.encode()).hexdigest())
        self.assertEqual(result["package_sha256"], project.digest(path / "candidate.pyz"))
        self.assertEqual(project.execute(path / "candidate.pyz", [5, -3]), 2)
        self.assertEqual(self.scan(), {"consistent_review": 1})
        self.assertIs(result["execution_authorized"], False)
        self.assertIs(result["release_authorized"], False)
        self.assertNotIn("lease_token", result)
        self.assertEqual(subprocess.run(args, check=False, capture_output=True, timeout=10).returncode, 2)
        self.assertEqual(self.row()["attempts"], 1)

    def test_handoff_shares_visible_examples_only_and_does_not_claim(self):
        self.prepare()
        before = {p: p.read_bytes() for p in self.store.rglob("*") if p.is_file()}
        request = q.handoff(self.store, "project1", self.pin)
        self.assertEqual(before, {p: p.read_bytes() for p in self.store.rglob("*") if p.is_file()})
        prompt = request["input"][0]["text"]
        self.assertIn("transform(value)", prompt)
        self.assertIn("Sum the values.", prompt)
        self.assertIn("expected", prompt)
        for private in ("4519", "review_cases", self.branch, self.commit, "project1", str(self.store)):
            self.assertNotIn(private, json.dumps(request))
        schema = request["outputSchema"]
        self.assertEqual(set(schema["required"]), {"task_sha256", "source"})
        self.assertEqual(schema["properties"]["task_sha256"]["enum"], [self.pin])
        self.assertIs(schema["additionalProperties"], False)
        self.assertFalse(request["execution_authorized"])
        self.assertEqual(self.scan(), {"consistent_queued": 1})

    def test_scope_and_identity_checked_before_registration(self):
        for change in ({"estimated_cost_usd": 1}, {"estimated_cost_usd": False},
                       {"data_classification": "private"}, {"requested_actions": ["deploy"]},
                       {"review_cases": []}, {"recipe": "status-counts"}, {"branch": "injected"},
                       {"job_pins": []}, {"id": "../escape"}):
            self.spec.write_text(json.dumps({**self.task, **change}))
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.prepare()
        self.spec.write_text(json.dumps(self.task))
        for branch, commit in (("", self.commit), (self.branch, "short"), ("../unsafe", self.commit)):
            with self.assertRaises(ValueError):
                q.prepare_project(self.store, self.spec, branch, commit)
        self.assertEqual(list(self.store.iterdir()), [])

    def test_unverified_or_partial_result_cannot_take_a_lease(self):
        self.prepare()
        original = self.result.read_bytes()
        for raw in (b"", original[:-1], original + b" ", b"x" * 32769):
            self.result.write_bytes(raw)
            with self.assertRaises(ValueError):
                self.package()
        for item in ({**self.answer, "source": ""}, {**self.answer, "task_sha256": "0"*64},
                     {**self.answer, "source": "import os"}, {**self.answer, "source": []},
                     {**self.answer, "source": "a" * (project.LIMIT + 1)},
                     {**self.answer, "other": True}, {"task_sha256": self.pin, "sql": "SELECT 1"}):
            self.result.write_text(json.dumps(item))
            self.result_pin = project.digest(self.result)
            with self.subTest(fields=list(item)), self.assertRaises(ValueError):
                self.package()
        self.result.write_bytes(b'{"source":"changed",' + original[1:])
        self.result_pin = project.digest(self.result)
        with self.assertRaises(ValueError):
            self.package()
        self.assertEqual(self.row()["attempts"], 0)
        self.assertEqual(self.scan(), {"consistent_queued": 1})

    def test_sql_command_cannot_consume_a_project(self):
        self.prepare()
        sql = self.root / "answer.sql"
        sql.write_text("SELECT 1")
        with self.assertRaises(ValueError):
            q.review(self.store, "project1", self.pin, sql)
        self.assertEqual(self.row()["attempts"], 0)

    def test_missing_sandbox_or_changed_task_preserves_pending_work(self):
        self.prepare()
        with patch.object(project, "supported_host", return_value=False), self.assertRaises(RuntimeError):
            self.package()
        path = self.store / "tasks/project1.json"
        path.write_bytes(path.read_bytes() + b" ")
        with self.assertRaises(ValueError):
            self.package()
        self.assertEqual(self.row()["attempts"], 0)
        self.assertEqual(self.scan(), {"task_hash_mismatch": 1})

    def test_broken_worker_retains_a_single_inspectable_lease(self):
        self.prepare()
        with (patch.object(project, "supported_host", return_value=True),
              patch.object(project, "run", side_effect=OSError("private")) as run):
            with self.assertRaises(OSError):
                self.package()
            with self.assertRaises(ValueError):
                self.package()
            self.assertEqual(run.call_count, 1)
        self.assertEqual(self.row()["status"], "leased")
        state = checkpoint.read(self.store / "journal", "project1")
        self.assertEqual(state["pause_reason"], "worker_failed")

    def test_sandbox_rejection_is_terminal_without_approval(self):
        self.require_sandbox()
        self.source = "def transform(value):\n    return 3\n"
        self.prepare()
        result = self.package()
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["release_authorized"])
        self.assertNotIn("package_sha256", result)
        self.assertEqual(self.scan(), {"consistent_blocked": 1})

    def test_active_journal_reader_cannot_leave_a_project_leased(self):
        receipt = self.prepare()
        path = self.store / "journal" / "project1.jsonl"
        before = path.read_bytes()
        with (path.open("rb") as reader, patch.object(project, "supported_host", return_value=True),
              patch.object(project, "run") as run):
            fcntl.flock(reader, fcntl.LOCK_SH)
            self.assertEqual(q.handoff(self.store, "project1", self.pin)["status"], "queued")
            with self.assertRaises(checkpoint.JournalBusy):
                self.package()
            run.assert_not_called()
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.row(), receipt)
        self.assertEqual(list((self.store / "runs").iterdir()), [])

    def test_two_operators_cannot_package_twice(self):
        self.prepare()

        def attempt(_):
            try:
                return self.package()["status"]
            except ValueError:
                return "refused"

        with (patch.object(project, "supported_host", return_value=True),
              patch.object(project, "run", return_value=(self.root, "failed")) as run,
              ThreadPoolExecutor(max_workers=2) as pool):
            self.assertCountEqual(pool.map(attempt, range(2)), ["failed", "refused"])
            self.assertEqual(run.call_count, 1)
        self.assertEqual(self.row()["attempts"], 1)

    def test_restored_queue_cannot_change_the_claimed_revision(self):
        self.prepare()
        claim = DurableQueue.claim

        def restore(queue, *args, **kwargs):
            db = sqlite3.connect(self.db)
            try:
                with db:
                    db.execute("UPDATE tasks SET commit_sha=?", ("d" * 40,))
            finally:
                db.close()
            return claim(queue, *args, **kwargs)

        with (patch.object(DurableQueue, "claim", restore),
              patch.object(project, "supported_host", return_value=True),
              patch.object(project, "run", return_value=(self.root, "failed")) as run,
              self.assertRaises(ValueError)):
            self.package()
        run.assert_not_called()
        self.assertEqual(self.row()["attempts"], 0)
        self.assertEqual(self.scan(), {"identity_mismatch": 1})

    def test_worker_uses_the_exact_immutable_bytes_reviewed_by_the_operator(self):
        self.require_sandbox()
        self.prepare()
        run = project.run

        def replace_files(task, root, path, **kwargs):
            # The inspected input must have no mutable path at worker entry.
            self.result.write_text("changed")
            self.assertIsNone(path)
            self.assertEqual(kwargs["reviewed_source"], self.source.encode())
            return run(task, root, path, **kwargs)

        with patch.object(project, "run", replace_files):
            result = self.package()
        self.assertEqual(result["source_sha256"], sha256(self.source.encode()).hexdigest())
        self.assertEqual(result["status"], "awaiting_human_review")
        program = Path(result["directory"]) / "program.py"
        self.assertEqual(program.read_bytes(), (self.source + "\n" + project.ENTRY).encode())

    def test_lost_receipt_write_cannot_be_reported_as_a_normal_rejection(self):
        self.require_sandbox()
        self.prepare()
        write = Path.write_text

        def interrupt(path, *args, **kwargs):
            if path.name == "review.json":
                raise OSError("storage unavailable")
            return write(path, *args, **kwargs)

        with patch.object(Path, "write_text", interrupt), self.assertRaises(OSError):
            self.package()
        self.assertEqual(self.row()["status"], "leased")
        self.assertEqual(checkpoint.read(self.store / "journal", "project1")["pause_reason"], "worker_failed")
        self.assertTrue(reconcile.scan(self.db, self.store / "journal", self.store / "tasks")["needs_attention"])
        with self.assertRaises(ValueError):
            self.package()

    def test_pending_receipt_with_prior_attempts_is_not_a_fresh_handoff(self):
        self.prepare()
        db = sqlite3.connect(self.db)
        try:
            with db:
                db.execute("UPDATE tasks SET attempts=1")
        finally:
            db.close()
        with self.assertRaises(ValueError):
            q.handoff(self.store, "project1", self.pin)
        with patch.object(project, "supported_host", return_value=True), self.assertRaises(ValueError):
            self.package()
        self.assertEqual(self.row()["attempts"], 1)

    def test_revision_pin_cannot_be_used_without_a_full_receipt(self):
        self.prepare()
        queue = DurableQueue(self.db, create=False)
        for args in ({"expected_revision": (self.branch, self.commit)},
                     {"expected_revision": (self.branch,), "expected_task_sha256": self.pin},
                     {"expected_revision": (self.branch, "bad"), "expected_task_sha256": self.pin}):
            with self.subTest(keys=list(args)), self.assertRaises(ValueError):
                queue.claim("review", expected_task_id="project1", **args)
        self.assertIsNone(queue.claim("review", expected_task_id="project1", expected_task_sha256=self.pin,
                                      expected_revision=("other", self.commit)))
        self.assertEqual(self.row()["attempts"], 0)

    def test_ambiguous_or_oversized_source_never_reaches_the_sandbox(self):
        for options in ({"source_path": self.spec}, {"local_assets": ("not", "used")},
                        {"reviewed_source": b"a" * (project.LIMIT + 1)}, {"reviewed_source": b""}):
            kwargs = {"reviewed_source": self.source.encode(), **options}
            with patch.object(project, "execute") as execute:
                _, status = project.run(self.task, self.root, **kwargs)
                self.assertEqual(status, "blocked")
                execute.assert_not_called()

    def test_packaging_bad_review_hash_does_not_finalize_the_queue(self):
        self.require_sandbox()
        self.prepare()
        run = project.run

        def damaged(*args, **kwargs):
            path, status = run(*args, **kwargs)
            (path / "candidate.pyz").write_bytes(b"restored partial archive")
            return path, status

        with patch.object(project, "run", damaged), self.assertRaises(ValueError):
            self.package()
        self.assertEqual(self.row()["status"], "leased")
        self.assertEqual(self.scan(), {"journal_ahead_of_queue": 1})

    def test_recover_a_lost_stdout_receipt_without_replaying_the_worker(self):
        self.require_sandbox()
        self.prepare()
        result = self.package()
        original = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.store.rglob("*") if p.is_file()}
        args = [*self.cli, "verify", "project1", "--task-sha256", self.pin]
        recovered = json.loads(subprocess.check_output(args, timeout=10))
        self.assertEqual(recovered["receipt_sha256"], result["receipt_sha256"])
        self.assertEqual(recovered["artifact_sha256"], result["package_sha256"])
        self.assertEqual(recovered["answer_sha256"], self.result_pin)
        self.assertEqual(recovered["files_verified"], 6)
        self.assertEqual(recovered["attempts"], 1)
        self.assertTrue(recovered["read_only"])
        self.assertFalse(recovered["execution_authorized"])
        self.assertFalse(recovered["release_authorized"])
        self.assertFalse(recovered["automatic_retry_allowed"])
        for private in ("directory", "lease_token", self.source, str(self.store)):
            self.assertNotIn(private, json.dumps(recovered))
        args.extend(["--receipt-sha256", result["receipt_sha256"]])
        self.assertEqual(json.loads(subprocess.check_output(args, timeout=10)), recovered)
        args[-1] = "1" * 64
        failure = subprocess.run(args, capture_output=True, timeout=10, check=False)
        self.assertEqual(failure.returncode, 2)
        self.assertEqual(failure.stdout, b"")
        self.assertEqual(original, {p: (p.read_bytes(), p.stat().st_mtime_ns)
                                    for p in self.store.rglob("*") if p.is_file()})

    def test_incomplete_or_altered_evidence_blocks_receipt_recovery(self):
        self.require_sandbox()
        self.prepare()
        result = self.package()
        root = Path(result["directory"])
        files = [*root.iterdir(), self.store / "tasks/project1.json", self.store / "journal/project1.jsonl"]
        pins = [("project1", self.pin, result["receipt_sha256"])]
        with patch.object(project, "run") as worker:
            self.assertFalse(q.audit(self.store, pins)["needs_attention"])
            for path in files:
                raw = path.read_bytes()
                path.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
                with self.subTest(file=path.name), self.assertRaises((OSError, ValueError)):
                    q.verify(self.store, "project1", self.pin)
                self.assertEqual(q.audit(self.store, pins)["unverified_pins"], 1)
                path.write_bytes(raw)
            (root / "extra.txt").write_text("unexpected")
            with self.assertRaises(ValueError):
                q.verify(self.store, "project1", self.pin)
            worker.assert_not_called()
        self.assertEqual(self.row()["attempts"], 1)

    def test_no_receipt_before_finish_or_when_output_directory_is_ambiguous(self):
        self.require_sandbox()
        self.prepare()
        with self.assertRaises(ValueError):
            q.verify(self.store, "project1", self.pin)
        root = Path(self.package()["directory"])
        with self.assertRaises(ValueError):
            q.verify(self.store, "project1", "1"*64)
        (root.parent / "coden-project-alternate").mkdir()
        with self.assertRaises(ValueError):
            q.verify(self.store, "project1", self.pin)

    def test_receipt_and_finish_are_atomic_on_database_failure(self):
        self.require_sandbox()
        self.prepare()
        db = sqlite3.connect(self.db)
        try:
            with db:
                db.execute("CREATE TABLE review_receipts (unexpected TEXT)")
        finally:
            db.close()
        with self.assertRaises(sqlite3.Error):
            self.package()
        self.assertEqual(self.row()["status"], "leased")
        self.assertEqual(self.scan(), {"journal_ahead_of_queue": 1})
        with self.assertRaises(ValueError):
            self.package()
        self.assertEqual(self.row()["attempts"], 1)

    def test_restore_refuses_a_missing_or_replaced_database_pin(self):
        self.require_sandbox()
        self.prepare()
        result = self.package()
        db = sqlite3.connect(self.db)
        try:
            with db:
                db.execute("UPDATE review_receipts SET answer_sha256=?", ("f" * 64,))
            with self.assertRaises(ValueError):
                q.verify(self.store, "project1", self.pin, result["receipt_sha256"])
            with db:
                db.execute("DROP TABLE review_receipts")
            before = self.db.read_bytes()
            with self.assertRaises(ValueError):
                q.verify(self.store, "project1", self.pin)
            audit = q.audit(self.store, [("project1", self.pin, result["receipt_sha256"])])
            self.assertTrue(audit["needs_attention"])
            self.assertEqual(audit["verified_reviews"], 0)
            self.assertEqual(before, self.db.read_bytes())
            self.assertEqual(self.scan(), {"consistent_review": 1})
        finally:
            db.close()

    def test_handoff_explains_constraints_the_coding_step_needed(self):
        self.prepare()
        prompt = q.handoff(self.store, "project1", self.pin)["input"][0]["text"]
        self.assertIn("nested if", prompt)
        self.assertIn("no comprehensions", prompt)
        self.assertIn("not (x in y)", prompt)
        self.assertIn("16384", prompt)
