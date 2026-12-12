import unittest,tempfile,copy
from pathlib import Path
from candidate_workbench import *
from consultation_queue import validate

def fixture():return {'campaign':'C','run_id':'R','scientific_qualification':'NOT_ASSESSED','families':[{'family_id':'doi:10.1234/a','status':'UNVERIFIED_METADATA_FAMILY','qualification':'UNASSESSED','members':[{'id':'dataset:a'}]}]}
class Workbench(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'a.sqlite';self.a=fixture();self.lead=digest(['C','doi:10.1234/a']);seed(self.path,self.a)
    def tearDown(self):self.tmp.cleanup()
    def test_replay(self):self.assertEqual(seed(self.path,self.a),{'new_leads':0,'new_observations':0,'new_tasks':0})
    def test_repeated_run_same_metadata(self):
        self.a['run_id']='R2';self.assertEqual(seed(self.path,self.a),{'new_leads':0,'new_observations':1,'new_tasks':0})
    def test_conflict(self):
        self.a['families'][0]['members'].append({'id':'dataset:b'})
        with self.assertRaisesRegex(ValueError,'conflicting'):seed(self.path,self.a)
    def test_scope_isolation(self):
        self.a['campaign']='C2';seed(self.path,self.a);self.assertEqual(summary(self.path,'C2')['family_leads'],1);self.assertEqual(summary(self.path,'C')['tasks'],3)
    def test_no_promotion(self):
        self.a['families'][0]['qualification']='FIRST_CHOICE'
        with self.assertRaises(ValueError):seed(self.path,self.a)
        self.assertIsNone(summary(self.path,'C')['mcda'])
        self.assertTrue(all(x['status']=='UNKNOWN' for x in summary(self.path,'C')['leads'][0]['gates'].values()))
    def test_rescue(self):
        t=rescue(self.path,self.lead,'MISSING_REQUIRED_COLUMNS','sha256:abc');self.assertEqual(t['action'],'CHECK_CODEBOOK');self.assertEqual(rescue(self.path,self.lead,'MISSING_REQUIRED_COLUMNS','sha256:abc')['new_tasks'],0)
        result={'evidence_ref':'fixture:1','finding':'not present','limitations':'test only'}
        finish(self.path,t['task_id'],'FAILED',result);self.assertEqual(finish(self.path,t['task_id'],'FAILED',result),0)
        t2=rescue(self.path,self.lead,'MISSING_REQUIRED_COLUMNS','sha256:abc');self.assertEqual(t2['action'],'DISCOVER_SOURCE')
        with self.assertRaises(ValueError):finish(self.path,t['task_id'],'EXECUTED',result)
        finish(self.path,t2['task_id'],'FAILED',result);t3=rescue(self.path,self.lead,'MISSING_REQUIRED_COLUMNS','sha256:abc');finish(self.path,t3['task_id'],'BLOCKED',result)
        self.assertEqual(rescue(self.path,self.lead,'MISSING_REQUIRED_COLUMNS','sha256:abc')['status'],'ROUTES_EXHAUSTED_FOR_EVIDENCE')
        self.assertEqual(rescue(self.path,self.lead,'MISSING_REQUIRED_COLUMNS','sha256:changed')['action'],'CHECK_CODEBOOK')
    def test_ethics(self):self.assertEqual(rescue(self.path,self.lead,'ETHICS_BLOCKED','ref')['action'],'REQUEST_HUMAN_REVIEW')
    def test_request_compatible(self):
        t=rescue(self.path,self.lead,'MISSING_REQUIRED_COLUMNS','fixture:missing');req=consultation_request(self.path,self.lead,t['task_id'],'synthetic only');resp={k:req[k] for k in ('request_id','campaign','candidate','scope','master')};resp.update(disposition='PARK',actions=[]);self.assertEqual(validate(req,resp),[])
    def spec(self):return dict(question='test question',population='test population',dataset_release='test release',exposure_or_predictors='test x',outcome='test y',estimand='test target',design='PREDICTION',contribution='test only',prior_outcome_awareness='unknown',scope='test',authorization_ref='fixture:scope',release_variable_evidence_ref='fixture:codebook')
    def test_enhance_and_revision(self):
        s=self.spec();qid=freeze_question(self.path,self.lead,s);self.assertEqual(enhance(self.path,self.lead,qid),3);self.assertEqual(enhance(self.path,self.lead,qid),0);s['outcome']='different outcome';q2=freeze_question(self.path,self.lead,s,qid);self.assertNotEqual(q2,qid)
        with self.assertRaises(ValueError):freeze_question(self.path,self.lead,s)
    def test_scope_change(self):
        s=self.spec();qid=freeze_question(self.path,self.lead,s);s['scope']='different scope'
        with self.assertRaisesRegex(ValueError,'authorization'):freeze_question(self.path,self.lead,s,qid)
    def test_unknown_question(self):
        with self.assertRaises(ValueError):enhance(self.path,self.lead,'unknown')
    def test_notes(self):
        n=dict(locator='fixture:1',checked_date='2026-12-09',finding='test',limitations='synthetic');self.assertEqual(note(self.path,self.lead,'COMPETITION_LEAD',n),1);self.assertEqual(note(self.path,self.lead,'COMPETITION_LEAD',n),0)
if __name__=='__main__':unittest.main()
