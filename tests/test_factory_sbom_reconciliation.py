import copy
import unittest
from ai_factory.factory_sbom_reconciliation import reconcile


def fixture():
    row = {'name': 'alpha', 'version': '1.0', 'sha256': 'a' * 64, 'filename': 'alpha.whl'}
    lock = {'runtime_wheels': [row], 'build_tools': [dict(row)], 'workspace_roots': []}
    bom = {'bomFormat': 'CycloneDX', 'specVersion': '1.5', 'components': [
        {'name': 'alpha', 'version': '1.0', 'purl': 'pkg:pypi/alpha@1.0',
         'hashes': [{'alg': 'SHA-256', 'content': 'a' * 64}],
         'properties': [{'name': 'coden:wheel', 'value': 'alpha.whl'},
                        {'name': 'coden:scope', 'value': 'runtime,build'}]}]}
    return lock, bom


class ReconciliationTests(unittest.TestCase):
    def test_shared_build_runtime_identity(self):
        lock, bom = fixture()
        result = reconcile(lock, bom)
        self.assertEqual(result['matched'], 1)
        self.assertFalse(result['build_authorized'])
        self.assertFalse(result['release_authorized'])

    def test_reject_missing_or_duplicate_component(self):
        lock, bom = fixture()
        for components in ([], bom['components'] * 2):
            with self.subTest(components=components), self.assertRaises(ValueError):
                reconcile(lock, dict(bom, components=components))

    def test_reject_wrong_hash_or_filename_or_scope(self):
        lock, bom = fixture()
        for key in ('hash', 'filename', 'scope'):
            bad = copy.deepcopy(bom)
            component = bad['components'][0]
            if key == 'hash':
                component['hashes'][0]['content'] = 'b' * 64
            else:
                component['properties'][0 if key == 'filename' else 1]['value'] = 'wrong'
            with self.subTest(key=key), self.assertRaises(ValueError):
                reconcile(lock, bad)

    def test_reject_conflicting_shared_pin(self):
        lock, bom = fixture()
        lock['build_tools'][0]['sha256'] = 'b' * 64
        with self.assertRaises(ValueError):
            reconcile(lock, bom)

    def test_reject_wrong_component_identity(self):
        lock, bom = fixture()
        bom['components'][0]['name'] = 'different'
        with self.assertRaises(ValueError):
            reconcile(lock, bom)
