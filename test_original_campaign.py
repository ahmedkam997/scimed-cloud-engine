import tempfile,unittest
from pathlib import Path
import original_campaign as c
class Tests(unittest.TestCase):
    def test_safe_endpoints(self):
        for x in ('https://api.datacite.org/dois?query=x','https://zenodo.org/api/records','https://api.openaire.eu/graph/v3/research-products','https://www.ebi.ac.uk/europepmc/webservices/rest/MED/123/datalinks'):self.assertEqual(c.safe_endpoint(x),x)
        for x in ('https://evil.com/','http://zenodo.org/api/records','https://zenodo.org/api/records/1/files','https://u@zenodo.org/api/records','https://www.ebi.ac.uk/other'):
            with self.assertRaises(ValueError):c.safe_endpoint(x)
    def test_reuse_and_scope(self):
        calls=[]
        def get(url):
            calls.append(url)
            if 'datacite' in url:return {'data':[],'links':{'next':None},'meta':{'total':0}}
            if 'zenodo' in url:return {'hits':{'hits':[],'total':0}}
            if 'openaire' in url:return {'header':{'numFound':0},'results':[]}
            return {'resultList':{'result':[]},'hitCount':0}
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'campaign';kw=dict(discovery_get=get,progress=lambda _:None)
            a=c.campaign(p,'test','C','R',**kw);self.assertEqual(a['status'],'NO_DATASET_LEADS');self.assertEqual(a['qualification'],'NOT_ASSESSED');self.assertEqual(len(calls),4)
            b=c.campaign(p,'test','C','R',**kw);self.assertEqual(b['seed_changes']['new_tasks'],0);self.assertEqual(len(calls),4)
            with self.assertRaises(ValueError):c.campaign(p,'changed','C','R',**kw)
    def test_failures_remain(self):
        def fail(_):raise TimeoutError('synthetic')
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'campaign';result=c.campaign(p,'test','C','R',discovery_get=fail,progress=lambda _:None);self.assertEqual(result['status'],'DISCOVERY_ACCESS_BLOCKED')
            r=c.load(p/'discovery-report.json');self.assertTrue(all(x=='ACCESS_FAILED' for s,x in r['source_status'].items() if s!='Europe PMC datalinks'));self.assertEqual(r['scientific_qualification'],'NOT_ASSESSED')
if __name__=='__main__':unittest.main()
