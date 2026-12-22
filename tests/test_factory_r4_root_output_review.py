"""Synthetic integration fixtures; no actual OpenHands output or admission."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_factory import factory_root_source_payload as payload
from ai_factory import factory_wheel_notice_audit as audit
from test_factory_root_wheel_review import candidate, NOTICE

EVIDENCE = Path(__file__).resolve().parents[1] / "docs" / "evidence"


class R4OutputDirectoryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.lock = (EVIDENCE / "CODEN_R4_Target_Dependency_Lock_REVIEW_ONLY.json").read_bytes()
        self.source = (EVIDENCE / "CODEN_R5_Root_Metadata_Source_Reconciliation_20261203_REVIEW_ONLY.json").read_bytes()
        roots = {}
        for row in json.loads(self.source)["root_manifests"]:
            name = row["name"]
            headers = ["Requires-Dist: " + x for x in row["requires_dist"]]
            for extra, reqs in row["optional_dependencies"].items():
                headers.append("Provides-Extra: " + extra)
                headers.extend("Requires-Dist: " + x + "; extra == '" + extra + "'" for x in reqs)
            raw, _ = candidate(name, headers="\n".join(headers) + "\n")
            (self.directory / (name.replace("-", "_") + "-1.63.1-py3-none-any.whl")).write_bytes(raw)
            path = "openhands/" + name.removeprefix("openhands-").replace("-", "_") + "/fixture.py"
            data = b"# synthetic only\n"
            roots[name] = {path: {"sha256": hashlib.sha256(data).hexdigest(),
                                  "bytes": len(data), "required": True}}
        self.expected = json.dumps({"roots": roots}).encode()
        for obj, key, raw in ((audit, "ROOT_NOTICE_SHA256", NOTICE),
                              (payload, "EXPECTED_SHA256", self.expected)):
            p = patch.object(obj, key, hashlib.sha256(raw).hexdigest())
            p.start()
            self.addCleanup(p.stop)

    def check(self, expected=None):
        from ai_factory.factory_r4_root_output_review import review_r4_output_directory
        return review_r4_output_directory(self.directory, lock_bytes=self.lock,
            source_receipt_bytes=self.source,
            expectations_bytes=self.expected if expected is None else expected)

    def test_combined_byte_metadata_and_source_payload_review(self):
        result = self.check()
        self.assertEqual(result["wheel_count"], 4)
        self.assertEqual(result["matched_payload_files"], 4)
        self.assertEqual(result["metadata_requirement_count"], 51)
        self.assertTrue(result["proposed_metadata_match"])
        self.assertTrue(result["filename_identity_match"])
        self.assertTrue(result["source_payload_match"])
        for flag in ("immutable_snapshot_verified", "builder_provenance_verified",
                     "source_to_wheel_verified", "independent_approval", "notice_adopted",
                     "build_authorized", "installation_authorized", "release_authorized"):
            self.assertIs(result[flag], False)

    def test_wrong_payload_even_if_contract_is_pinned(self):
        changed = json.loads(self.expected)
        row = next(iter(next(iter(changed["roots"].values())).values()))
        row["sha256"] = "0" * 64
        raw = json.dumps(changed).encode()
        with patch.object(payload, "EXPECTED_SHA256", hashlib.sha256(raw).hexdigest()):
            with self.assertRaises(ValueError):
                self.check(raw)

    def test_tampered_expectations_rejected(self):
        with self.assertRaises(ValueError):
            self.check(self.expected + b"\n")

    def test_swapped_output_names_rejected(self):
        a, b = sorted(self.directory.iterdir())[:2]
        x, y = a.read_bytes(), b.read_bytes()
        a.write_bytes(y)
        b.write_bytes(x)
        with self.assertRaises(ValueError):
            self.check()

    def test_missing_and_extra_outputs_rejected(self):
        p = self.directory / "extra.whl"
        p.write_bytes(b"unexpected")
        with self.assertRaises(ValueError):
            self.check()
        p.unlink()
        next(self.directory.iterdir()).unlink()
        with self.assertRaises(ValueError):
            self.check()
