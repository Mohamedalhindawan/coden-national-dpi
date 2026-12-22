import unittest
from ai_factory.factory_cargo_purl import cargo_purl


class CargoPurlTests(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(cargo_purl('serde','1.0.228'),'pkg:cargo/serde@1.0.228')

    def test_build_metadata(self):
        self.assertEqual(cargo_purl('wasi','0.11.1+wasi-snapshot-preview1'),'pkg:cargo/wasi@0.11.1%2Bwasi-snapshot-preview1')

    def test_invalid(self):
        for name,version in [('a/b','1'),('a','1%2B2'),('a','1/2'),('a','')]:
            with self.subTest(name=name,version=version), self.assertRaises(ValueError):
                cargo_purl(name,version)
