"""Negative controls for the existing read-only evidence monitor CLI."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class ManifestTests(unittest.TestCase):
    def run_monitor(self, lane, artifacts):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest = root / 'manifest.json'
            response = root / 'response.json'
            manifest.write_text(json.dumps({'123': lane}), encoding='utf-8')
            response.write_text(json.dumps({'artifacts': artifacts}), encoding='utf-8')
            return subprocess.run(
                [sys.executable, '-m', 'ai_factory.factory_github_evidence_monitor',
                 str(manifest), '123', str(response)],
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
