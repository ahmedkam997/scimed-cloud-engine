import unittest,tempfile,copy,threading,time,collections
from pathlib import Path
import competition_failover_v9 as v
D='10.1234/example'
def report():
    c='TEST';rows=[]
    for q,s in [('"'+D+'"','ACCESS_OR_PARSE_FAILED'),('ACCESSION_ID:"'+D+'" AND ACCESSION_TYPE:doi','ACCESS_OR_PARSE_FAILED')]:
        rows.append({'unit':{'id':v.digest([c,D,q,'V8']),'doi':D,'query':q,'action':'CHECK_COMPETITION'},'result':{'status':s}})
    return dict(campaign=c,planned_units=2,results=rows,qualification='NOT_ASSESSED',competition_clearance='NOT_CLEARED')
def mock(j):
    d=j['doi'];route=j['route']
    p={'esearchresult':{'count':'1','idlist':['123'],'querytranslation':'test'}} if route=='PMC_TEXT' else {'status':'ok','message':{'total-results':1,'items':[{'DOI':'10.1234/article','relation':{'references':[{'id-type':'doi','id':d}]}}]}} if route=='CROSSREF_RELATIONS' else {'data':{'attributes':{'doi':d,'relatedIdentifiers':[{'relationType':'IsSupplementTo','relatedIdentifier':'10.1234/article','relatedIdentifierType':'DOI'}]}}}
    return {'ok':True,'payload':p}
class Test(unittest.TestCase):
    def test_group(self):self.assertEqual(len(v.plan(report())['jobs']),3)
    def test_skip_complete(self):
        r=report();r['results'][0]['result']['status']='REUSE_PRIOR_QUERY';self.assertEqual(v.plan(r)['failed_original_units'],1)
        r['results'][1]['result']['status']='COMPLETE_WITHIN_QUERY';self.assertEqual(v.plan(r)['jobs'],[])
    def test_invalid_identity(self):
        r=report();r['results'][0]['unit']['doi']='10.1234/other'
        with self.assertRaises(ValueError):v.plan(r)
    def test_routes(self):
        for j in v.plan(report())['jobs']:
            r=v.evaluate(j,mock);self.assertEqual(len(r['hits']),1);self.assertFalse(r['reuse_verified']);self.assertFalse(r['coverage_equivalent_to_epmc']);self.assertEqual(r['competition_clearance'],'NOT_CLEARED')
    def test_partial(self):
        j=v.plan(report())['jobs'][0];r=v.evaluate(j,lambda _:dict(ok=True,payload={'esearchresult':{'count':'25','idlist':['1'],'querytranslation':'q'}}));self.assertEqual(r['status'],'PARTIAL_OR_QUERY_WARNING')
    def test_warning(self):
        j=v.plan(report())['jobs'][0];r=v.evaluate(j,lambda _:dict(ok=True,payload={'esearchresult':{'count':'0','idlist':[],'querytranslation':'q','warninglist':{'phrasesnotfound':['q']}}}));self.assertEqual(r['status'],'PARTIAL_OR_QUERY_WARNING')
    def test_zero(self):
        j=v.plan(report())['jobs'][0];r=v.evaluate(j,lambda _:dict(ok=True,payload={'esearchresult':{'count':'0','idlist':[],'querytranslation':'q'}}));self.assertEqual(r['status'],'COMPLETE_WITHIN_ROUTE');self.assertEqual(r['competition_clearance'],'NOT_CLEARED')
    def test_crossref_false_match(self):
        j=v.plan(report())['jobs'][1];p=mock(j);p['payload']['message']['items'][0]['relation']['references'][0]['id']='10.1234/other';r=v.evaluate(j,lambda _:p);self.assertFalse(r['hits']);self.assertEqual(r['status'],'PARTIAL_OR_UNVERIFIED_RELATIONS')
    def test_datacite_mismatch(self):
        j=v.plan(report())['jobs'][2];p=mock(j);p['payload']['data']['attributes']['doi']='10.1234/other';self.assertEqual(v.evaluate(j,lambda _:p)['status'],'ACCESS_OR_PARSE_FAILED')
    def test_safe_endpoint(self):
        with self.assertRaises(ValueError):v.endpoint({'doi':'https://evil.example/','route':'PMC_TEXT'})
        with self.assertRaises(ValueError):v.endpoint({'doi':D,'route':'SHELL'})
    def test_resume(self):
        with tempfile.TemporaryDirectory() as t:
            db=Path(t)/'v9';calls=[]
            def get(j):calls.append(j['id']);return mock(j)
            a=v.run(report(),db,get,lambda _:None,limit=1,spacing=0);self.assertEqual(a['saved_jobs'],1)
            b=v.run(report(),db,get,lambda _:None,spacing=0);self.assertEqual(b['saved_jobs'],3)
            self.assertEqual(v.run(report(),db,get,lambda _:None,spacing=0)['new_network_jobs'],0);self.assertEqual(len(calls),3)
    def test_failure_saved(self):
        with tempfile.TemporaryDirectory() as t:
            def get(j):return {'ok':False,'error':{'kind':'HTTP_ERROR','code':503}}
            db=Path(t)/'v9';a=v.run(report(),db,get,lambda _:None,spacing=0);self.assertEqual(a['saved_jobs'],3);self.assertEqual(v.run(report(),db,get,lambda _:None,spacing=0)['new_network_jobs'],0)
    def test_rate_limit(self):
        r=report();d='10.1234/second';q='"'+d+'"';r['results'].append({'unit':{'id':v.digest(['TEST',d,q,'V8']),'doi':d,'query':q,'action':'CHECK_COMPETITION'},'result':{'status':'ACCESS_OR_PARSE_FAILED'}});r['planned_units']=3
        with tempfile.TemporaryDirectory() as t:
            def get(j):return {'ok':False,'error':{'kind':'HTTP_ERROR','code':429}} if j['route']=='PMC_TEXT' else mock(j)
            a=v.run(r,Path(t)/'v9',get,lambda _:None,spacing=0);self.assertEqual(a['saved_jobs'],5);self.assertEqual(a['rate_limited_routes'],['PMC_TEXT']);self.assertEqual(a['original_failed_coverage'],'UNRESOLVED')
    def test_interrupt(self):
        with tempfile.TemporaryDirectory() as t:
            db=Path(t)/'v9'
            def progress(s):
                if s.startswith('[1/'):raise KeyboardInterrupt()
            with self.assertRaises(KeyboardInterrupt):v.run(report(),db,mock,progress,spacing=0)
            self.assertEqual(v.run(report(),db,mock,lambda _:None,spacing=0)['new_network_jobs'],2)
if __name__=='__main__':unittest.main()
