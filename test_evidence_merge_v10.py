import copy,json,tempfile,unittest
from pathlib import Path
import evidence_merge_v10 as v
from competition_failover_v9 import plan,digest
D='10.1234/dataset'; A='10.1234/article'; C='test'
def fixture():
    q='"'+D+'"'; uid=digest([C,D,q,'V8']); v8=dict(campaign=C,planned_units=1,qualification='NOT_ASSESSED',competition_clearance='NOT_CLEARED',results=[dict(unit=dict(id=uid,doi=D,query=q,action='CHECK_COMPETITION'),result=dict(status='ACCESS_OR_PARSE_FAILED'))]); p=plan(v8);v9=dict(snapshot=p['snapshot'],campaign=C,planned_jobs=3,qualification='NOT_ASSESSED',competition_clearance='NOT_CLEARED',results=[])
    for j in p['jobs']:
        hits=[dict(relation='HasVersion',identifier='10.1234/version',scheme='DOI'),dict(relation='IsCitedBy',identifier=A,scheme='DOI'),dict(relation='IsDerivedFrom',identifier='https://example.org',scheme='URL')] if j['route']=='DATACITE_OUTGOING' else []
        r=dict(doi=D,route=j['route'],competition_clearance='NOT_CLEARED',reuse_verified=False,coverage_equivalent_to_epmc=False,status='METADATA_RELATIONS_OBSERVED' if j['route']=='DATACITE_OUTGOING' else 'COMPLETE_WITHIN_ROUTE',hits=hits);v9['results'].append(dict(job=j,result=r))
    return v8,v9
class Merge(unittest.TestCase):
    def test_categories(self):
        r=v.merge(*fixture());self.assertEqual([e['kind'] for e in r['relations']],['VERSION','PUBLICATION_LEAD','CONTEXT']);self.assertEqual(len(r['publication_leads']),1);self.assertEqual(len(r['tasks']),1)
    def test_original_failure(self):
        r=v.merge(*fixture());self.assertEqual(len(r['original_unresolved']),1);self.assertEqual(r['competition_clearance'],'NOT_CLEARED')
    def test_snapshot(self):
        a,b=fixture();b['snapshot']='bad'
        with self.assertRaises(ValueError):v.merge(a,b)
    def test_duplicates(self):
        a,b=fixture();b['results'][1]=copy.deepcopy(b['results'][0])
        with self.assertRaises(ValueError):v.merge(a,b)
    def test_authority(self):
        a,b=fixture();b['results'][0]['result']['reuse_verified']=True
        with self.assertRaises(ValueError):v.merge(a,b)
    def test_wrong_doi(self):
        a,b=fixture();b['results'][0]['result']['doi']='10.1234/different'
        with self.assertRaises(ValueError):v.merge(a,b)
    def test_missing(self):
        a,b=fixture();b['results'].pop()
        with self.assertRaises(ValueError):v.merge(a,b)
    def test_replay(self):
        r=v.merge(*fixture())
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'db';self.assertEqual(v.persist(p,r),1);self.assertEqual(v.persist(p,r),0)
            r['tasks'][0]['status']='EXECUTED'
            with self.assertRaises(ValueError):v.persist(p,r)
    def test_dataset_not_publication(self):
        a,b=fixture();b['results'][-1]['result']['hits'][1]['resource_type']='Dataset';self.assertEqual(v.merge(a,b)['publication_leads'],[])
    def test_deferred(self):
        a,b=fixture();b['results'][0]['result']={'status':'DEFERRED'};self.assertEqual(len(v.merge(a,b)['original_unresolved']),1)
if __name__=='__main__':unittest.main()
