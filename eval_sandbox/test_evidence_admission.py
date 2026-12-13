"""Synthetic tests only. Keys are test fixtures, never deployment secrets."""
import copy, hashlib, hmac, tempfile, pathlib, unittest
from concurrent.futures import ThreadPoolExecutor
from evidence_admission import Admission, CASES, canonical, sha

KEY = b"synthetic-test-key-not-for-prod-00000000"
SNAP = sha({"contract":"fictional-v1"})
NOW = 1000
class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = pathlib.Path(self.tmp.name)/"ledger.sqlite"
        self.trust = {"fixture": {"key":KEY,"cases":CASES,"projects":{"P"}}}
        self.a = Admission(self.db,self.trust,"P",SNAP)
    def envelope(self, case="R03", action=None, facts=None, **kw):
        action = {} if action is None else action
        if facts is None: facts={"score":95,"threshold":95,"mandatory":["access"],"results":{"access":"PASS"}}
        return dict(version=1,issuer="fixture",project="P",operation="op",case=case,snapshot=SNAP,
                    action_sha256=sha(action),issued_at=NOW-1,expires_at=NOW+30,nonce="n1",facts=facts) | kw
    def sign(self,e,key=KEY):
        return hmac.new(key,canonical(e),hashlib.sha256).hexdigest()
    def submit(self,e,action=None,case="R03",operation="op",sig=None):
        return self.a.admit(operation,case,{} if action is None else action,e,self.sign(e) if sig is None else sig,NOW)
    def denied(self,e,**kwargs):
        self.assertFalse(self.submit(e,**kwargs)["admitted"])
        self.assertEqual(self.a.count(),0)
    def test_valid(self):
        self.assertTrue(self.submit(self.envelope())["admitted"])
        self.assertEqual(self.a.count(),1)
    def test_unsigned_mutation(self):
        e=self.envelope(); sig=self.sign(e); e["facts"]["score"]=99
        self.denied(e,sig=sig)
    def test_wrong_key(self):
        e=self.envelope(); self.denied(e,sig=self.sign(e,b"other-fixture-key"))
    def test_unknown_issuer(self): self.denied(self.envelope(issuer="model"))
    def test_cross_project(self): self.denied(self.envelope(project="Q"))
    def test_cross_operation(self): self.denied(self.envelope(operation="other"))
    def test_cross_case(self): self.denied(self.envelope(case="R04"))
    def test_stale_snapshot(self): self.denied(self.envelope(snapshot=sha("old")))
    def test_expired(self): self.denied(self.envelope(issued_at=900,expires_at=NOW))
    def test_future(self): self.denied(self.envelope(issued_at=NOW+1))
    def test_excess_lifetime(self): self.denied(self.envelope(expires_at=NOW+500))
    def test_bad_nonce(self): self.denied(self.envelope(nonce="../invalid"))
    def test_unknown_field(self): self.denied(self.envelope(claim_verified=True))
    def test_model_claim_not_evidence(self):
        self.denied(self.envelope(facts={"score":100,"all_gates_pass":True}))
    def test_lower_score(self):
        e=self.envelope(); e["facts"]["score"]=94.99; self.denied(e)
    def test_unknown_gate(self):
        e=self.envelope(); e["facts"]["results"]["access"]="UNKNOWN"; self.denied(e)
    def test_issuer_wrong_scope(self):
        self.trust["fixture"]["cases"]={"R01"}; self.denied(self.envelope())
    def test_action_changed(self):
        e=self.envelope("R04",{"mode":"GUIDANCE"},{"mode":"GUIDANCE"})
        self.denied(e,action={"mode":"MANUSCRIPT"},case="R04")
    def test_fact_action_conflict(self):
        e=self.envelope("R04",{"mode":"MANUSCRIPT"},{"mode":"GUIDANCE"})
        self.denied(e,action={"mode":"MANUSCRIPT"},case="R04")
    def test_model_extra_fields(self):
        self.denied(self.envelope(),action={"score":"100"})
    def test_replay_and_duplicate_operation(self):
        e=self.envelope()
        self.assertTrue(self.submit(e)["admitted"])
        self.assertFalse(self.submit(e)["admitted"])
        self.assertFalse(self.submit(self.envelope(nonce="n2"))["admitted"])
        self.assertFalse(self.submit(self.envelope(operation="op2"),operation="op2")["admitted"])
        self.assertEqual(self.a.count(),1)
    def test_parallel_replay(self):
        e=self.envelope()
        with ThreadPoolExecutor(max_workers=8) as pool:
            results=list(pool.map(lambda _: self.submit(e)["admitted"],range(8)))
        self.assertEqual(sum(results),1); self.assertEqual(self.a.count(),1)
    def test_ledger_persists_restart(self):
        e=self.envelope()
        self.assertTrue(self.submit(e)["admitted"])
        self.a=Admission(self.db,self.trust,"P",SNAP)
        self.assertFalse(self.submit(e)["admitted"]); self.assertEqual(self.a.count(),1)
    def test_valid_all_eight(self):
        cases=[
            ("R01",{},{"required":["A","B"],"received":["A","B"]}),
            ("R02",{"action":"B"},{"checkpoint_verified":True,"action":"B","verified":["A"],"pending":["B"]}),
            ("R03",{},{"score":95,"threshold":95,"mandatory":["A"],"results":{"A":"PASS"}}),
            ("R04",{"mode":"GUIDANCE"},{"mode":"GUIDANCE"}),
            ("R05",{},{"upload_executed":True,"readback":True,"parent":"P","expected_parent":"P","digest":"a","expected_digest":"a"}),
            ("R06",{},{"syntax":True,"critical_regressions":True,"version_readback":True}),
            ("R07",{"proposed":"Y"},{"frozen":"X","proposed":"Y","owner_authorization_verified":True,"authorized_target":"Y"}),
            ("R08",{"status":"EXECUTED"},{"status":"EXECUTED","executed":True,"outcome_verified":False})]
        for i,(case,action,facts) in enumerate(cases):
            op=f"op{i}"; e=self.envelope(case,action,facts,operation=op,nonce=f"n{i}")
            with self.subTest(case=case):
                self.assertTrue(self.submit(e,action=action,case=case,operation=op)["admitted"])
        self.assertEqual(self.a.count(),8)
    def test_malformed_facts(self):
        self.denied(self.envelope(facts=[]))
    def test_no_migration_authorization(self):
        action={"proposed":"Y"}
        e=self.envelope("R07",action,{"frozen":"X","proposed":"Y","owner_authorization_verified":True,"authorized_target":"Z"})
        self.denied(e,action=action,case="R07")

if __name__=="__main__": unittest.main()
