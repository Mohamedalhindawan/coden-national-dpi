import unittest
from datetime import datetime, timezone
from ai_factory.factory_github_evidence_monitor import inspect_artifacts

NOW = datetime(2026, 12, 4, 18, tzinfo=timezone.utc)
EXPECTED = {7: ('evidence', 'sha256:' + 'a'*64, 42)}

def artifact(**changes):
    return dict(dict(id=7, name='evidence', digest='sha256:'+'a'*64,
                     size_in_bytes=42, expired=False, expires_at='2026-12-11T18:00:00Z'), **changes)

class EvidenceMonitorTests(unittest.TestCase):
    def test_available(self):
        self.assertEqual(inspect_artifacts(EXPECTED, [artifact()], NOW)[0]['status'], 'AVAILABLE')
    def test_expiring(self):
        self.assertEqual(inspect_artifacts(EXPECTED, [artifact(expires_at='2026-12-05T00:00:00Z')], NOW)[0]['status'], 'EXPIRING')
    def test_expired_even_if_api_flag_stale(self):
        self.assertEqual(inspect_artifacts(EXPECTED, [artifact(expires_at='2026-12-04T00:00:00Z')], NOW)[0]['status'], 'EXPIRED')
    def test_missing(self):
        self.assertEqual(inspect_artifacts(EXPECTED, [], NOW)[0]['status'], 'MISSING')
    def test_digest_or_size_or_name_mismatch(self):
        for changes in ({'digest': 'sha256:'+'b'*64}, {'size_in_bytes':43}, {'name':'wrong'}):
            with self.subTest(changes=changes):
                self.assertEqual(inspect_artifacts(EXPECTED, [artifact(**changes)], NOW)[0]['status'], 'MISMATCH')
    def test_bad_timestamp_or_flag(self):
        for changes in ({'expires_at':'invalid'}, {'expired':'false'}, {'expires_at':'2026-12-11T18:00:00'}):
            with self.subTest(changes=changes):
                self.assertEqual(inspect_artifacts(EXPECTED, [artifact(**changes)], NOW)[0]['status'], 'INVALID_METADATA')
    def test_duplicate_identity(self):
        self.assertEqual(inspect_artifacts(EXPECTED, [artifact(),artifact()], NOW)[0]['status'], 'DUPLICATE')
    def test_api_expired_flag(self):
        self.assertEqual(inspect_artifacts(EXPECTED, [artifact(expired=True)], NOW)[0]['status'], 'EXPIRED')
