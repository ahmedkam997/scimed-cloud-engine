import unittest,tempfile,threading,time,sqlite3,collections,json,sys
from pathlib import Path
from unittest.mock import patch
import evidence_executor_v8 as v
from candidate_workbench import seed

def fixture():
 return {'campaign':'C','run_id':'R','scientific_qualification':'NOT_ASSESSED','families':[{'family_id':'doi:10.5281/zenodo.123','status':'UNVERIFIED_METADATA_FAMILY','qualification':'UNASSESSED','members':[{'records':[{'doi':'10.5281/zenodo.123'}]}]}]}
def zen():return {'id':123,'doi':'10.5281/zenodo.123','metadata':{'resource_type':{'type':'dataset'},'title':'x'},'files':[]}
def transport(url):return {'payload':zen() if 'zenodo.org' in url else {'hitCount':0,'resultList':{'result':[]}},'url':url,'redirects':[]}
class Tests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.p=Path(self.tmp.name)/'db';seed(self.p,fixture())
 def tearDown(self):self.tmp.cleanup()
 def test_plan(self):self.assertEqual(len(v.plan(self.p,'C')[0]),3)
 def test_resume(self):
  calls=[]
  def get(u):calls.append(u);return transport(u)
  a=v.run(self.p,'C',limit=1,get=get,progress=lambda _:None);self.assertEqual(a['saved_units'],1)
  b=v.run(self.p,'C',get=get,progress=lambda _:None);self.assertEqual(b['saved_units'],3);self.assertEqual(len(calls),3)
  self.assertEqual(v.run(self.p,'C',get=get,progress=lambda _:None)['new_network_units'],0);self.assertEqual(len(calls),3)
  with sqlite3.connect(self.p) as c:self.assertEqual(c.execute("SELECT count(*) FROM wb_tasks WHERE state='PENDING'").fetchone()[0],3)
 def test_lock(self):
  with v.lock(self.p):
   with self.assertRaisesRegex(RuntimeError,'Another'):v.run(self.p,'C',get=transport)
 def test_bad_hosts(self):
  for u in ['https://evil.com/','https://zenodo.org/api/records/abc','http://zenodo.org/api/records/1','https://user@zenodo.org/api/records/1']:
   with self.assertRaises(ValueError):v.safe_url(u)
 def test_identity(self):
  u={'doi':'10.5281/zenodo.124','query':None,'host':'zenodo.org'}
  self.assertEqual(v.execute_unit(u,transport)['status'],'ACCESS_OR_PARSE_FAILED')
 def test_concept(self):
  u={'doi':'10.5281/zenodo.124','query':None,'host':'zenodo.org'}
  p=zen();p['conceptdoi']=u['doi'];r=v.execute_unit(u,lambda _: {'payload':p,'url':'https://zenodo.org/api/records/123','redirects':['https://zenodo.org/api/records/123']})
  self.assertTrue(r['concept_resolution']);self.assertEqual(r['release_identity'],'10.5281/zenodo.123');self.assertFalse(r['download_authorized'])
 def test_partial(self):
  u={'doi':'10.5281/zenodo.123','query':'x','host':'www.ebi.ac.uk'}
  r=v.execute_unit(u,lambda url:dict(payload={'hitCount':12,'resultList':{'result':[{'source':'MED','id':'1','title':'x'}]}},url=url));self.assertEqual(r['status'],'PARTIAL');self.assertEqual(r['competition_clearance'],'NOT_CLEARED')
 def test_error_saved(self):
  def fail(u):raise TimeoutError('fixture')
  r=v.run(self.p,'C',get=fail,progress=lambda _:None);self.assertTrue(all(x['result']['status']=='ACCESS_OR_PARSE_FAILED' for x in r['results']));self.assertEqual(v.run(self.p,'C',get=fail,progress=lambda _:None)['new_network_units'],0)
 def test_parallel(self):
  active=collections.Counter();high=collections.Counter();m=threading.Lock()
  def get(u):
   h=v.urlsplit(u).hostname
   with m:active[h]+=1;high[h]=max(high[h],active[h]);high['all']=max(high['all'],sum(active.values()))
   time.sleep(.05)
   with m:active[h]-=1
   return transport(u)
  v.run(self.p,'C',get=get,progress=lambda _:None,per_host=1,workers=3);self.assertLessEqual(high['www.ebi.ac.uk'],1);self.assertGreaterEqual(high['all'],2)
 def test_deadline(self):
  with patch.object(v.subprocess,'run',side_effect=v.subprocess.TimeoutExpired('x',20)):
   with self.assertRaises(TimeoutError):v.bounded_fetch('https://zenodo.org/api/records/123')
 def test_registry(self):
  u={'doi':'10.1234/x','query':None,'host':'api.datacite.org'}
  r=v.execute_unit(u,lambda url:{'payload':{'data':{'attributes':{'doi':'10.1234/x','types':{'resourceTypeGeneral':'Dataset'}}}},'url':url});self.assertEqual(r['status'],'REGISTRY_METADATA_ONLY');self.assertFalse(r['download_authorized'])
 def test_reuse_report(self):
  p=self.p;units,_=v.plan(p,'C');u=next(x for x in units if x['query'] is not None);t=u['task_ids'][0];aid='fixture'
  with v.db(p) as c:
   c.execute('CREATE TABLE wb_evidence_attempts(id TEXT,task_id TEXT,attempt TEXT,reason TEXT,state TEXT,result TEXT)')
   c.execute('INSERT INTO wb_evidence_attempts VALUES(?,?,?,?,?,?)',(aid,t,'V7_FIRST','test','RECORDED',json.dumps({'task_id':t,'attempt_id':aid,'reports':[{'doi':u['doi'],'routes':[{'query':u['query'],'status':'COMPLETE_WITHIN_QUERY'}],'hits':[]}]})))
  self.assertEqual(sum(x['disposition']=='REUSE_PRIOR_QUERY' for x in v.plan(p,'C')[0]),1)
  r=v.run(p,'C',get=transport,progress=lambda _:None);self.assertEqual(r['new_reused_units'],1);self.assertEqual(r['new_network_units'],2)
 def test_interruption_resume(self):
  def interrupt(s):
   if s.startswith('[1/'):raise KeyboardInterrupt()
  with self.assertRaises(KeyboardInterrupt):v.run(self.p,'C',get=transport,progress=interrupt)
  with sqlite3.connect(self.p) as c:self.assertEqual(c.execute('SELECT count(*) FROM wb_v8_units').fetchone()[0],1)
  self.assertEqual(v.run(self.p,'C',get=transport,progress=lambda _:None)['new_network_units'],2)
 def test_real_child_deadline(self):
  script=Path(self.tmp.name)/'slow.py';script.write_text('import time;time.sleep(10)')
  start=time.monotonic()
  with patch.object(v,'__file__',str(script)):
   with self.assertRaises(TimeoutError):v.bounded_fetch('https://zenodo.org/api/records/123',deadline=.15)
  self.assertLess(time.monotonic()-start,3)
if __name__=='__main__':unittest.main()
