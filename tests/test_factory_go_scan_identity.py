import unittest
from ai_factory.factory_go_scan_identity import scan_identity

class IdentityTests(unittest.TestCase):
    def test_observed_case_normalization(self):
        n='github.com/cli/shurcooL-graphql'
        p={'Name':n,'Version':'v0.0.4','Identifier':{'PURL':'pkg:golang/github.com/cli/shurcool-graphql@v0.0.4','BOMRef':'pkg:golang/'+n+'@v0.0.4'}}
        self.assertEqual(scan_identity(p),(n,'0.0.4'))
        for bad in [dict(p,Version='v0.0.5'),dict(p,Name=n.lower()),dict(p,Identifier=dict(p['Identifier'],BOMRef='pkg:golang/other@v0.0.4'))]:
            with self.assertRaises(ValueError): scan_identity(bad)
    def test_normal_and_unrelated_case(self):
        p={'Name':'example.org/One','Version':'v1.2.3','Identifier':{'PURL':'pkg:golang/example.org/One@v1.2.3','BOMRef':'pkg:golang/example.org/One@v1.2.3'}}
        self.assertEqual(scan_identity(p),('example.org/One','1.2.3'))
        with self.assertRaises(ValueError): scan_identity(dict(p,Identifier=dict(p['Identifier'],PURL='pkg:golang/example.org/one@v1.2.3')))
