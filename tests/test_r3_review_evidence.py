"""Regression checks for archived review metadata, not runtime admission."""
import hashlib
import json
from pathlib import Path
import unittest

EVIDENCE = Path(__file__).resolve().parents[1] / "docs" / "evidence"
LOCK = "CODEN_R2_Runtime_Wheel_Lock_R3_REVIEW_ONLY.json"
PINS = {
    LOCK: "55dd5dc99a938b217b85b42cebc1df3a03007bbe82ea1b30f26872b4c22f6d18",
    "CODEN_R3_runtime_REVIEW_ONLY.requirements.txt": "813f835218da16da5b43c499085e496fe2de6b38957dfff87a5d84ddc301122d",
    "CODEN_R3_build_REVIEW_ONLY.requirements.txt": "b6e4669888b1bb621d8ac82034d2a8a56f10eb8b512f3bece69e435ee61e9dee",
    "r2-original-metadata/modeb-r2-import-contract-UNAPPROVED.json": "c22cbd20bf72167164dbfbb04a5912f42dbe849c6738d30899e2841911099157",
    "r2-original-metadata/modeb-r2-remediation-candidate.json": "35147ce68c413cae772c9afe3782e0f3e3e07c7e9e5ba12a8324b199c7fb98f2",
    "r2-original-metadata/root-wheel-build-manifest-UNAPPROVED.json": "f396d96fe5e8f3cf1f38c2c786f749929f4bc3cc40cd9470a590c43facb9d19b",
    "r2-original-metadata/r2-offline-installation-manifest-UNAPPROVED.json": "b307d4bd91c3e2e9705aaf23872345b4910740deacdc08150ca8e7041a0c4819",
}


class R3ReviewEvidenceTest(unittest.TestCase):
    def test_archived_bytes_match_pins(self):
        for name, expected in PINS.items():
            with self.subTest(name=name):
                self.assertEqual(hashlib.sha256((EVIDENCE / name).read_bytes()).hexdigest(), expected)

    def test_runtime_projection_matches_source_records(self):
        lock = json.loads((EVIDENCE / LOCK).read_text())
        manifest = json.loads((EVIDENCE / "r2-original-metadata/modeb-r2-remediation-candidate.json").read_text())
        keys = ("name", "version", "filename", "sha256", "url", "compressed_bytes")
        self.assertEqual(len(lock["runtime_wheels"]), 126)
        self.assertEqual(len({r["name"] for r in lock["runtime_wheels"]}), 126)
        self.assertEqual({tuple(r[k] for k in keys) for r in lock["runtime_wheels"]},
                         {tuple(r[k] for k in keys) for r in manifest["rows"]})

    def test_requirements_are_exact_offline_projections(self):
        lock = json.loads((EVIDENCE / LOCK).read_text())
        for scope, key in (("runtime", "runtime_wheels"), ("build", "build_tools")):
            with self.subTest(scope=scope):
                lines = [line for line in (EVIDENCE / f"CODEN_R3_{scope}_REVIEW_ONLY.requirements.txt").read_text().splitlines()
                         if line and not line.startswith("#")]
                self.assertEqual(lines[:3], ["--no-index", "--only-binary :all:", "--require-hashes"])
                self.assertEqual(lines[3:], [f'{r["name"]}=={r["version"]} --hash=sha256:{r["sha256"]}'
                                             for r in lock[key]])

    def test_root_outputs_remain_unbuilt_and_unapproved(self):
        lock = json.loads((EVIDENCE / LOCK).read_text())
        root = json.loads((EVIDENCE / "r2-original-metadata/root-wheel-build-manifest-UNAPPROVED.json").read_text())
        self.assertEqual(len(lock["workspace_roots"]), 4)
        for row in lock["workspace_roots"]:
            with self.subTest(root=row["name"]):
                original = root["roots"][row["name"]]
                self.assertEqual(row["pyproject_blob"], original["pyproject_blob"])
                self.assertIsNone(row["wheel_sha256"])
                self.assertIsNone(original["patched_root_wheel_sha256"])
                self.assertIs(original["build_authorized"], False)

    def test_review_projection_cannot_claim_admission(self):
        lock = json.loads((EVIDENCE / LOCK).read_text())
        for key in ("original_uv_lock_available", "equivalent_to_original_uv_lock",
                    "installation_authorized", "build_authorized", "import_authorized", "release_authorized"):
            with self.subTest(key=key):
                self.assertIs(lock[key], False)


if __name__ == "__main__":
    unittest.main()
