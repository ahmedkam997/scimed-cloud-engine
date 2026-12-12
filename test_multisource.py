import unittest
from multisource import search, merge

def zen(i=1,doi='10.5281/zenodo.1'):
    return {'id':i,'doi':doi,'conceptdoi':'10.5281/zenodo.0','metadata':{'title':'dataset','resource_type':{'type':'dataset'},'license':{'id':'cc-by-4.0'},'access_right':'open'}}
def zp(items,total=None):
    return {'hits':{'hits':items,'total':len(items) if total is None else total}}
def ep(items,total=None,cursor='next'):
    return {'resultList':{'result':items},'hitCount':len(items) if total is None else total,'nextCursorMark':cursor}
def article(i='123',doi='10.1000/article'):
    return {'id':i,'source':'MED','title':'Article','doi':doi,'hasSuppl':'Y','pmcid':'PMC123'}
class Test(unittest.TestCase):
    def test_zenodo(self):
        r=search('Zenodo','a',get=lambda _:zp([zen()]));self.assertEqual(r['status'],'COMPLETE');self.assertEqual(r['leads'][0]['reuse_permission'],'UNKNOWN')
    def test_epmc(self):
        r=search('Europe PMC','a',get=lambda _:ep([article()]));self.assertEqual(r['leads'][0]['kind'],'article_with_data');self.assertIn('/MED/123/datalinks',r['leads'][0]['datalinks_endpoint'])
    def test_access_failure(self):
        def bad(_):raise TimeoutError()
        for s in ('Zenodo','Europe PMC'):self.assertEqual(search(s,'a',get=bad)['status'],'ACCESS_FAILED')
    def test_budget(self):self.assertEqual(search('Zenodo','a',pages=1,size=1,get=lambda _:zp([zen()],2))['status'],'PARTIAL')
    def test_empty_inconsistent(self):self.assertEqual(search('Zenodo','a',get=lambda _:zp([],2))['status'],'ACCESS_FAILED')
    def test_malformed(self):self.assertEqual(search('Zenodo','a',get=lambda _:zp([{}]))['status'],'PARTIAL')
    def test_cursor_cycle(self):self.assertEqual(search('Europe PMC','a',size=1,get=lambda _:ep([article()],3,'*'))['status'],'PARTIAL')
    def test_dedup(self):
        z=search('Zenodo','a',get=lambda _:zp([zen()]));d={'source':'DataCite','status':'COMPLETE','leads':[{'doi':'10.5281/ZENODO.1','landing_page':'https://example.org/data'}]};m=merge([z,d]);self.assertEqual(len(m['leads']),1);self.assertEqual(len(m['leads'][0]['records']),2);self.assertEqual(len(m['source_registry']),2)
    def test_versions(self):
        z=search('Zenodo','a',get=lambda _:zp([zen(),zen(2,'10.5281/zenodo.2')]));self.assertEqual(len(merge([z])['leads']),2)
    def test_article_not_dataset(self):
        z=search('Zenodo','a',get=lambda _:zp([zen()]));e=search('Europe PMC','a',get=lambda _:ep([article(doi='10.5281/zenodo.1')]));self.assertEqual(len(merge([z,e])['leads']),2)
    def test_no_automatic_fetch(self):
        d={'source':'DataCite','status':'COMPLETE','leads':[{'doi':'10.1000/a','landing_page':'https://new.example/data'},{'doi':'10.1000/b','landing_page':'file:///etc/passwd'},{'doi':'10.1000/c','landing_page':'https://user@evil.example/data'}]};m=merge([d]);self.assertEqual(len(m['source_registry']),1);self.assertFalse(m['source_registry'][0]['automatic_fetch'])
    def test_unknown_source(self):
        with self.assertRaises(ValueError):search('arbitrary','a')
if __name__=='__main__':unittest.main()
