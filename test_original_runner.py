import copy, tempfile, unittest
from pathlib import Path
import original_runner as p

def discovery():
    return {'campaign':'TEST','run_id':'TEST-RUN','scientific_qualification':'NOT_ASSESSED','leads':[{'id':'dataset:doi:10.5281/zenodo.123','kind':'dataset','records':[{'doi':'10.5281/zenodo.123','source':'Zenodo','title':'Fixture'}]}]}

def mock_v8(url):
    if 'zenodo.org' in url:return {'payload':{'id':123,'doi':'10.5281/zenodo.123','metadata':{'resource_type':{'type':'dataset'},'title':'Fixture'},'files':[]},'url':url,'redirects':[]}
    raise TimeoutError('synthetic source failure')

def mock_v9(job):
    d=job['doi'];route=job['route']
    payload={'esearchresult':{'count':'0','idlist':[],'querytranslation':'test'}} if route=='PMC_TEXT' else {'status':'ok','message':{'total-results':0,'items':[]}} if route=='CROSSREF_RELATIONS' else {'data':{'attributes':{'doi':d,'relatedIdentifiers':[]}}}
    return {'ok':True,'payload':payload}

class Tests(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)/'work'
    def tearDown(self):self.tmp.cleanup()
    def run_fixture(self,**kwargs):return p.pipeline(self.root,discovery(),progress=lambda _:None,**kwargs)
    def test_prepare(self):
        r=self.run_fixture();self.assertEqual(r['status'],'PREPARED_NO_NETWORK');self.assertEqual(r['doi_units'],3);self.assertFalse((self.root/'evidence-v8.json').exists())
        self.assertEqual(self.run_fixture()['seed_changes']['new_tasks'],0)
    def test_live_resume(self):
        calls=[]
        def f8(url):calls.append(('8',url));return mock_v8(url)
        def f9(job):calls.append(('9',job['id']));return mock_v9(job)
        opts=dict(live=True,get_v8=f8,get_v9=f9)
        self.assertEqual(self.run_fixture(limit_v8=1,**opts)['status'],'V8_BATCH_INCOMPLETE')
        self.assertEqual(self.run_fixture(limit_v9=1,**opts)['status'],'V9_BATCH_INCOMPLETE')
        r=self.run_fixture(**opts);self.assertEqual(r['status'],'EVIDENCE_READY_FOR_REVIEW');self.assertEqual(r['unresolved_original_queries'],2);self.assertEqual(len(calls),6);self.assertEqual(r['qualification'],'NOT_ASSESSED')
        self.assertEqual(self.run_fixture(**opts)['new_followup_tasks'],0);self.assertEqual(len(calls),6)
    def test_scope_conflict(self):
        self.run_fixture();x=discovery();x['run_id']='DIFFERENT'
        with self.assertRaisesRegex(ValueError,'conflicting immutable'):p.pipeline(self.root,x,progress=lambda _:None)
    def test_mode_conflict(self):
        self.run_fixture()
        with self.assertRaisesRegex(ValueError,'conflicting immutable'):self.run_fixture(live=True,get_v8=mock_v8,get_v9=mock_v9)
    def test_qualification(self):
        d=discovery();d['scientific_qualification']='PASS'
        with self.assertRaises(ValueError):p.pipeline(self.root,d)
    def test_lock(self):
        with p.workspace_lock(self.root):
            with self.assertRaises(BlockingIOError):self.run_fixture()
    def test_freeze(self):
        self.root.mkdir();x=self.root/'a.json';self.assertTrue(p.freeze(x,{'a':1}));self.assertFalse(p.freeze(x,{'a':1}))
        with self.assertRaises(ValueError):p.freeze(x,{'a':2})
        self.assertEqual(p.load(x),{'a':1})
    def test_import_requires_pair(self):
        with self.assertRaises(ValueError):self.run_fixture(imported_v8={})
    def test_import_and_conflict(self):
        self.run_fixture(live=True,get_v8=mock_v8,get_v9=mock_v9)
        a,b=[p.load(self.root/f) for f in ('evidence-v8.json','evidence-v9.json')]
        r=p.pipeline(self.root/'import',discovery(),a,b,progress=lambda _:None);self.assertEqual(r['followup_tasks'],1)
        bad=copy.deepcopy(a);bad['results'][0]['unit']['task_ids']=['unrelated']
        with self.assertRaises(ValueError):p.pipeline(self.root/'bad',discovery(),bad,b,progress=lambda _:None)
    def test_tampered_v9(self):
        self.run_fixture(live=True,get_v8=mock_v8,get_v9=mock_v9)
        a,b=[p.load(self.root/f) for f in ('evidence-v8.json','evidence-v9.json')];b['snapshot']='wrong'
        with self.assertRaises(ValueError):p.pipeline(self.root/'bad',discovery(),a,b,progress=lambda _:None)
        self.assertFalse((self.root/'bad'/'evidence-v8.json').exists())
if __name__=='__main__':unittest.main()
