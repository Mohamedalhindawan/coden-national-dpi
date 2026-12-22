"""Synthetic output fixtures for the proposed R4 metadata review route only."""
import hashlib
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_factory import factory_wheel_notice_audit as audit
from test_factory_root_wheel_review import candidate, NOTICE

EVIDENCE = Path(__file__).resolve().parents[1] / "docs" / "evidence"


class R4RootMetadataReviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lock = (EVIDENCE / "CODEN_R4_Target_Dependency_Lock_REVIEW_ONLY.json").read_bytes()
        cls.source = (EVIDENCE / "CODEN_R5_Root_Metadata_Source_Reconciliation_20261203_REVIEW_ONLY.json").read_bytes()
        cls.roots = json.loads(cls.source)["root_manifests"]

    def setUp(self):
        pin = patch.object(audit, "ROOT_NOTICE_SHA256", hashlib.sha256(NOTICE).hexdigest())
        pin.start()
        self.addCleanup(pin.stop)

    def rows(self, mutate=None):
        result = []
        for root in self.roots:
            headers = ["Requires-Dist: " + x for x in root["requires_dist"]]
            for extra, requirements in root["optional_dependencies"].items():
                headers.append("Provides-Extra: " + extra)
                headers.extend("Requires-Dist: " + x + "; extra == '" + extra + "'" for x in requirements)
            if mutate and root["name"] == "openhands-sdk":
                headers = mutate(headers)
            result.append(candidate(root["name"], headers="\n".join(headers) + "\n"))
        return result

    def review(self, rows, *, lock=None, source=None):
        from ai_factory.factory_r4_root_metadata_review import review_r4_root_metadata
        return review_r4_root_metadata(rows, lock_bytes=self.lock if lock is None else lock,
                                       source_receipt_bytes=self.source if source is None else source)

    def test_exact_contract_for_four_synthetic_roots(self):
        result = self.review(self.rows())
        self.assertEqual(result["root_count"], 4)
        self.assertEqual(result["metadata_requirement_count"], 51)
        self.assertTrue(result["record_verified"])
        self.assertTrue(result["proposed_metadata_match"])
        for flag in ("source_to_wheel_verified", "notice_adopted", "independent_approval",
                     "build_authorized", "installation_authorized", "release_authorized"):
            self.assertIs(result[flag], False)

    def test_reject_changed_direct_or_optional_requirements(self):
        for mutation in (lambda x: x + ["Requires-Dist: browser-use-sdk"],
                         lambda x: [s for s in x if "toolshield" not in s],
                         lambda x: [s.replace("certifi>=2026.10.19", "certifi>=0") for s in x],
                         lambda x: x + ["Provides-Extra: unexpected"],
                         lambda x: x + [x[0]]):
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                self.review(self.rows(mutation))

    def test_reject_unpinned_inputs(self):
        for kwargs in ({"lock": self.lock+b"\n"}, {"source": self.source+b"\n"}):
            with self.subTest(kwargs=list(kwargs)), self.assertRaises(ValueError):
                self.review(self.rows(), **kwargs)

    def test_reject_missing_root_or_wrong_notice(self):
        with self.assertRaises(ValueError):
            self.review(self.rows()[:-1])
        rows = self.rows()
        rows[0] = candidate(self.roots[0]["name"], notice=b"wrong")
        with self.assertRaises(ValueError):
            self.review(rows)

    def test_existing_r2_lock_gate_still_rejects_r4(self):
        with self.assertRaises(ValueError):
            audit.inspect_root_wheel_outputs(self.rows(), lock_bytes=self.lock)
