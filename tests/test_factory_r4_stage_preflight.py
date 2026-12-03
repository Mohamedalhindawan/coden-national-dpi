"""Review-only R4 staging checks; no package execution."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ai_factory import factory_r4_stage_preflight as review


class R4StagePreflightTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.directory = Path(t.name)
        self.body = b"synthetic staging fixture"
        self.pin = (len(self.body), hashlib.sha256(self.body).hexdigest())
        self.fixture = {"fixture.whl": self.pin}

    def test_exact_staged_file_never_grants_admission(self):
        (self.directory / "fixture.whl").write_bytes(self.body)
        with patch.object(review, "_pins", return_value=self.fixture):
            result = review.review_inputs(self.directory, "build")
        self.assertTrue(result["input_bytes_match"])
        self.assertEqual(result["matched"], 1)
        for key in ("build_authorized", "installation_authorized", "release_authorized",
                    "independent_approval", "immutable_mount_verified",
                    "root_outputs_built", "live_conversation_authorized"):
            self.assertIs(result[key], False)

    def test_missing_wrong_digest_and_wrong_size(self):
        path = self.directory / "fixture.whl"
        with patch.object(review, "_pins", return_value=self.fixture):
            self.assertEqual(review.review_inputs(self.directory, "build")["files"][path.name], "MISSING")
            path.write_bytes(b"x" * len(self.body))
            self.assertEqual(review.review_inputs(self.directory, "build")["files"][path.name], "DIGEST_MISMATCH")
            path.write_bytes(b"short")
            self.assertEqual(review.review_inputs(self.directory, "build")["files"][path.name], "SIZE_MISMATCH")

    def test_reject_extra_files_even_when_expected_matches(self):
        (self.directory / "fixture.whl").write_bytes(self.body)
        (self.directory / "runtime-extra.whl").write_bytes(b"unreviewed")
        with patch.object(review, "_pins", return_value=self.fixture):
            result = review.review_inputs(self.directory, "build")
        self.assertFalse(result["input_bytes_match"])
        self.assertEqual(result["unexpected_entries"], 1)

    def test_reject_links_and_fifo(self):
        path = self.directory / "fixture.whl"
        outside = self.directory / "other"
        outside.write_bytes(self.body)
        with patch.object(review, "_pins", return_value=self.fixture):
            path.symlink_to(outside)
            self.assertNotEqual(review.review_inputs(self.directory, "build")["files"][path.name], "MATCH")
            path.unlink()
            os.link(outside, path)
            self.assertNotEqual(review.review_inputs(self.directory, "build")["files"][path.name], "MATCH")
            path.unlink()
            os.mkfifo(path)
            self.assertNotEqual(review.review_inputs(self.directory, "build")["files"][path.name], "MATCH")

    def test_reject_symlink_directory(self):
        alias = self.directory / "alias"
        alias.symlink_to(self.directory, target_is_directory=True)
        with self.assertRaises(OSError):
            review.review_inputs(alias, "build")

    def test_exact_candidate_sets_and_legacy_not_substituted(self):
        self.assertEqual(len(review._pins("build")), 4)
        self.assertEqual(len(review._pins("runtime")), 126)
        self.assertEqual(len(review._pins("source")), 3)
        self.assertEqual(len(review._pins("metadata")), 2)
        self.assertEqual(sum(v[0] for v in review._pins("build").values()), 119521058)
        self.assertEqual(sum(v[0] for v in review._pins("runtime").values()), 103216645)
        self.assertNotIn("pyo3-candidate.lock", review._pins("metadata"))
        self.assertIn("CODEN_R4_Target_Dependency_Lock_REVIEW_ONLY.json", review._pins("metadata"))
        self.assertNotIn("CODEN_R2_Patched_Source_REVIEW_ONLY.tar.gz", review._pins("source"))

    def test_lock_tamper_blocks_runtime_pin_derivation(self):
        with patch.object(review, "_lock_bytes", return_value=b"{}"):
            with self.assertRaises(ValueError):
                review._pins("runtime")

    def test_invalid_scope_rejected(self):
        with self.assertRaises(ValueError):
            review.review_inputs(self.directory, "install")
