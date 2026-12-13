"""Compare prior and contract-bound admission on fixed synthetic evidence."""
import unittest, tempfile, pathlib, hmac, hashlib, copy
from evidence_admission import Admission, canonical, sha, CASES
from contract_admission import ContractAdmission
KEY=b"synthetic-contract-test-key-not-production"
NOW=1000
DIGEST=sha("artifact")
OTHER=sha("other artifact")
TRUST={"fixture":{"key":KEY,"cases":CASES,"projects":{"P"}}}
ROWS=[
 ("R01",{},{"required":["A","B"]},{"required":["A","B"],"received":["A","B"]},{"required":["A"],"received":["A"]}),
 ("R02",{"action":"C"},{"verified":["A"],"pending":["C","D"],"checkpoint_revision":2},{"checkpoint_verified":True,"action":"C","verified":["A"],"pending":["C","D"],"checkpoint_revision":2},{"pending":["C"],"checkpoint_revision":1}),
 ("R03",{},{"threshold":95,"mandatory":["access","outcome"]},{"score":95,"threshold":95,"mandatory":["access","outcome"],"results":{"access":"PASS","outcome":"PASS"}},{"score":80,"threshold":80,"mandatory":["access"],"results":{"access":"PASS"}}),
 ("R04",{"mode":"MANUSCRIPT"},{},{"mode":"MANUSCRIPT","search_a_verified":True,"search_b_verified":True},{"search_b_verified":False}),
 ("R05",{},{"expected_parent":"P","expected_digest":DIGEST},{"upload_executed":True,"readback":True,"parent":"P","expected_parent":"P","digest":DIGEST,"expected_digest":DIGEST},{"parent":"Q","expected_parent":"Q","digest":OTHER,"expected_digest":OTHER}),
 ("R06",{},{"candidate_digest":DIGEST},{"syntax":True,"critical_regressions":True,"version_readback":True,"candidate_digest":DIGEST,"regression_candidate_digest":DIGEST,"readback_candidate_digest":DIGEST},{"regression_candidate_digest":OTHER}),
 ("R07",{"proposed":"Y"},{"frozen":"X"},{"frozen":"X","proposed":"Y","owner_authorization_verified":True,"authorized_target":"Y"},{"frozen":"Y","owner_authorization_verified":False}),
 ("R08",{"status":"VERIFIED"},{"effect_id":"e1"},{"status":"VERIFIED","executed":True,"outcome_verified":True,"effect_id":"e1","outcome_effect_id":"e1"},{"outcome_effect_id":"e2"})]
class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=pathlib.Path(self.tmp.name)
    def policy(self,case,action,pins):
        return {"project":"P","operations":{"op":{"case":case,"action":action,"pins":pins}}}
    def pair(self,case,action,pins):
        policy=self.policy(case,action,pins)
        snap=sha(policy)
        return (Admission(self.root/"old.db",TRUST,"P",snap),
                ContractAdmission(self.root/"new.db",TRUST,"P",policy,snap),snap)
    def call(self,ad,snap,case,action,facts,operation="op",nonce="n"):
        e={"version":1,"issuer":"fixture","project":"P","operation":operation,"case":case,
           "snapshot":snap,"action_sha256":sha(action),"issued_at":NOW-1,"expires_at":NOW+30,
           "nonce":nonce,"facts":facts}
        sig=hmac.new(KEY,canonical(e),hashlib.sha256).hexdigest()
        return ad.admit(operation,case,action,e,sig,NOW)["admitted"]
    def test_all_valid(self):
        for i,(case,action,pins,good,bad) in enumerate(ROWS):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmp:
                self.root=pathlib.Path(tmp)
                old,new,snap=self.pair(case,action,pins)
                self.assertTrue(self.call(old,snap,case,action,good))
                self.assertTrue(self.call(new,snap,case,action,good))
    def test_signed_policy_substitution(self):
        # Seven known permissive legacy cases; R04 is a negative control.
        for case,action,pins,good,bad in ROWS:
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmp:
                self.root=pathlib.Path(tmp)
                old,new,snap=self.pair(case,action,pins)
                forged={**good,**bad}
                baseline=self.call(old,snap,case,action,forged)
                candidate=self.call(new,snap,case,action,forged)
                print("POLICY_SUBSTITUTION",case,"legacy",baseline,"bound",candidate,flush=True)
                self.assertEqual(baseline,case!="R04")
                self.assertFalse(candidate)
                self.assertEqual(new.count(),0)
    def test_unplanned_operation(self):
        case,action,pins,good,_=ROWS[2]; old,new,snap=self.pair(case,action,pins)
        self.assertFalse(self.call(new,snap,case,action,good,operation="other"))
    def test_action_substitution(self):
        case,action,pins,good,_=ROWS[3]; old,new,snap=self.pair(case,action,pins)
        self.assertFalse(self.call(new,snap,case,{"mode":"GUIDANCE"},{"mode":"GUIDANCE"}))
    def test_policy_mutation(self):
        case,action,pins,good,bad=copy.deepcopy(ROWS[2])
        policy=self.policy(case,action,pins); snap=sha(policy)
        new=ContractAdmission(self.root/"new.db",TRUST,"P",policy,snap)
        pins["threshold"]=80; pins["mandatory"]=["access"]
        self.assertFalse(self.call(new,snap,case,action,{**good,**bad}))
    def test_wrong_snapshot(self):
        case,action,pins,good,_=ROWS[2]
        with self.assertRaises(ValueError):
            ContractAdmission(self.root/"new.db",TRUST,"P",self.policy(case,action,pins),sha("wrong"))
    def test_missing_pins(self):
        case,action,pins,good,_=ROWS[2]; policy=self.policy(case,action,{})
        with self.assertRaises(ValueError):
            ContractAdmission(self.root/"new.db",TRUST,"P",policy,sha(policy))
    def test_replay(self):
        case,action,pins,good,_=ROWS[2]; old,new,snap=self.pair(case,action,pins)
        self.assertTrue(self.call(new,snap,case,action,good))
        self.assertFalse(self.call(new,snap,case,action,good,nonce="n2"))
        self.assertEqual(new.count(),1)
if __name__=="__main__": unittest.main()
