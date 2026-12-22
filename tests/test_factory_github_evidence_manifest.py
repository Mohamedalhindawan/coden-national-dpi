"""Negative controls for the existing read-only evidence monitor CLI."""
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path


class ManifestTests(unittest.TestCase):
    def run_monitor(self, lane, artifacts, *, retained=None):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest = root / 'manifest.json'
            response = root / 'response.json'
            manifest.write_text(json.dumps({'123': lane}), encoding='utf-8')
            response.write_text(json.dumps({'artifacts': artifacts}), encoding='utf-8')
            extra = []
            if retained is not None:
                (root / '7.zip').write_bytes(retained)
                extra = ['--retained-dir', str(root)]
            return subprocess.run(
                [sys.executable, '-m', 'ai_factory.factory_github_evidence_monitor',
                 str(manifest), '123', str(response), *extra],
                capture_output=True, text=True, timeout=10)

    def test_empty_lane_is_rejected(self):
        self.assertNotEqual(self.run_monitor([], []).returncode, 0)

    def test_duplicate_expected_id_is_rejected(self):
        expected = {'id': 7, 'name': 'evidence', 'digest': 'sha256:'+'a'*64, 'size': 42}
        actual = {'id': 7, 'name': 'evidence', 'digest': expected['digest'],
                  'size_in_bytes': 42, 'expired': False, 'expires_at': '2099-01-01T00:00:00Z'}
        self.assertNotEqual(self.run_monitor([expected, expected], [actual]).returncode, 0)

    def test_coerced_string_id_is_rejected(self):
        expected = {'id': '7', 'name': 'evidence', 'digest': 'sha256:'+'a'*64, 'size': 42}
        actual = {'id': 7, 'name': 'evidence', 'digest': expected['digest'],
                  'size_in_bytes': 42, 'expired': False, 'expires_at': '2099-01-01T00:00:00Z'}
        self.assertNotEqual(self.run_monitor([expected], [actual]).returncode, 0)

    def test_malformed_digest_is_rejected(self):
        expected = {'id': 7, 'name': 'evidence', 'digest': 'not-a-digest', 'size': 42}
        actual = {'id': 7, 'name': 'evidence', 'digest': expected['digest'],
                  'size_in_bytes': 42, 'expired': False, 'expires_at': '2099-01-01T00:00:00Z'}
        self.assertNotEqual(self.run_monitor([expected], [actual]).returncode, 0)

    def test_valid_lane_still_passes(self):
        expected = {'id': 7, 'name': 'evidence', 'digest': 'sha256:'+'a'*64, 'size': 42}
        actual = {'id': 7, 'name': 'evidence', 'digest': expected['digest'],
                  'size_in_bytes': 42, 'expired': False, 'expires_at': '2099-01-01T00:00:00Z'}
        result = self.run_monitor([expected], [actual])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(json.loads(result.stdout)['release_authorized'])

    def test_retained_bytes_do_not_override_missing_remote_artifact(self):
        expected = {'id': 7, 'name': 'evidence', 'size': 3,
                    'digest': 'sha256:' + hashlib.sha256(b'abc').hexdigest()}
        for data, status in [(b'abc', 'VERIFIED'), (b'xyz', 'MISMATCH'), (b'a', 'MISMATCH')]:
            with self.subTest(data=data):
                result = self.run_monitor([expected], [], retained=data)
                self.assertEqual(result.returncode, 1)
                report = json.loads(result.stdout)
                self.assertFalse(report['build_authorized'])
                self.assertFalse(report['release_authorized'])
                row = report['results'][0]
                self.assertEqual(row['status'], 'MISSING')
                self.assertEqual(row['retained_copy'], status)

    def test_requested_copy_check_can_fail_with_available_remote(self):
        expected = {'id': 7, 'name': 'evidence', 'size': 3,
                    'digest': 'sha256:' + hashlib.sha256(b'abc').hexdigest()}
        actual = {'id': 7, 'name': 'evidence', 'digest': expected['digest'],
                  'size_in_bytes': 3, 'expired': False, 'expires_at': '2099-01-01T00:00:00Z'}
        for data, code in [(b'abc', 0), (b'xyz', 1)]:
            with self.subTest(data=data):
                result = self.run_monitor([expected], [actual], retained=data)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual(json.loads(result.stdout)['results'][0]['status'], 'AVAILABLE')

    def test_expiry_warning_keeps_stdout_machine_readable(self):
        expected = {'id': 7, 'name': 'evidence', 'digest': 'sha256:'+'a'*64, 'size': 42}
        expiry = datetime.now(timezone.utc) + timedelta(hours=24)
        actual = {'id': 7, 'name': 'evidence', 'digest': expected['digest'],
                  'size_in_bytes': 42, 'expired': False, 'expires_at': expiry.isoformat()}
        result = self.run_monitor([expected], [actual])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['results'][0]['status'], 'EXPIRING')
        self.assertIn('::warning::Artifact 7 expires within 48 hours', result.stderr)
