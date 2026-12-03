"""Guard archived exact-source evidence; never admit the runtime."""
import hashlib
import json
from pathlib import Path
import unittest


EVIDENCE = Path(__file__).resolve().parents[1] / "docs" / "evidence"
R2 = EVIDENCE / "r2-original-metadata"
RECOVERY = "CODEN_R2_Exact_Source_Recovery_20261203_REVIEW_ONLY.json"
LOCK_SHA = "93447ba7c43d7c8bffe1bb66d99abad1eaffcbd0d11fe1ef5bb776c7155998a3"


class R2RecoveryIntegrityTest(unittest.TestCase):
    def test_recovered_patch_bytes_match_historical_identity(self):
        pins = {
            "coding-profile-source.patch": (6522, "0609700a143b3fc8b0439f7ff2c74b75aa41c220fa9ba4294db35bac54b8f70f"),
            "optional-tom-manifest.patch": (1737, "03975e58f3606f67a9458eae3a28a4076d58296805ab20a537986f03fbe8cf50"),
            "CODEN_R2_Notice_Amendment_PROPOSED.patch": (6469, "9cc84596a0c04e261aaf30b0b59c3a5ae3c2e26854ac158fbdee512cddb7a655"),
        }
        for name, (size, digest) in pins.items():
            with self.subTest(name=name):
                raw = (R2 / name).read_bytes()
                self.assertEqual(len(raw), size)
                self.assertEqual(hashlib.sha256(raw).hexdigest(), digest)

    def test_exact_recovery_receipt_matches_archived_patch_files(self):
        receipt = json.loads((R2 / RECOVERY).read_text(encoding="utf-8"))
        for key, filename in (
            ("profile_patch", "coding-profile-source.patch"),
            ("optional_manifest_patch", "optional-tom-manifest.patch"),
        ):
            with self.subTest(key=key):
                raw = (R2 / filename).read_bytes()
                self.assertEqual(receipt[key]["bytes"], len(raw))
                self.assertEqual(receipt[key]["sha256"], hashlib.sha256(raw).hexdigest())
                git_object = f"blob {len(raw)}\0".encode("ascii") + raw
                self.assertEqual(receipt[key]["git_blob"], hashlib.sha1(git_object).hexdigest())

    def test_source_recovery_does_not_authorize_build_or_release(self):
        receipt = json.loads((R2 / RECOVERY).read_text(encoding="utf-8"))
        self.assertEqual(receipt["status"], "EXACT_SOURCE_PATCH_RECOVERED_REVIEW_ONLY")
        self.assertEqual(receipt["source_input_blobs_verified"], 7)
        self.assertIs(receipt["notice"]["adopted"], False)
        self.assertIs(receipt["source_build_authorized"], False)
        self.assertIs(receipt["release_authorized"], False)

    def test_missing_original_lock_is_not_replaced_by_projection(self):
        lock = json.loads((EVIDENCE / "CODEN_R2_Runtime_Wheel_Lock_R3_REVIEW_ONLY.json").read_text(encoding="utf-8"))
        self.assertEqual(lock["original_uv_lock_sha256"], LOCK_SHA)
        self.assertEqual(lock["original_uv_lock_records"], 202)
        self.assertIs(lock["original_uv_lock_available"], False)
        self.assertIs(lock["equivalent_to_original_uv_lock"], False)


if __name__ == "__main__":
    unittest.main()
