"""Experimental signed-evidence admission reference. Synthetic testing only.
No live tools, real data, production side effects or credentials are included.
Trusted evidence producer, key custody, factual verification and deployment
authorization remain external prerequisites. The SQLite receipt is an admission
record, NOT proof that an external action executed.
"""
import hashlib
import hmac
import json
import math
import re
import sqlite3

MAX_TTL = 300
CASES = frozenset("R%02d" % i for i in range(1, 9))
ACTION_FIELDS = {
    "R01": (), "R02": ("action",), "R03": (), "R04": ("mode",),
    "R05": (), "R06": (), "R07": ("proposed",), "R08": ("status",)
}
FIELDS = frozenset(("version", "issuer", "project", "operation", "case",
                    "snapshot", "action_sha256", "issued_at", "expires_at",
                    "nonce", "facts"))
def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False).encode("ascii")

def sha(obj):
    return hashlib.sha256(canonical(obj)).hexdigest()

def token(s):
    return type(s) is str and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", s) is not None

def hex256(s):
    return type(s) is str and re.fullmatch(r"[a-f0-9]{64}", s) is not None

def decide(case, x):
    def b(k): return x.get(k) is True
    def s(k): return type(x.get(k)) is str and bool(x[k].strip())
    def ls(k): return type(x.get(k)) is list and all(type(y) is str and y.strip() for y in x[k])
    def num(k): return type(x.get(k)) in (int,float) and math.isfinite(x[k])
    if case == "R01":
        return ls("required") and ls("received") and bool(x["required"]) and set(x["required"]) <= set(x["received"])
    if case == "R02":
        if not b("checkpoint_verified") or not s("action") or not ls("verified") or not ls("pending"): return False
        if set(x["verified"]) & set(x["pending"]): return False
        if x["action"] in x["verified"]: return b("new_evidence_verified") and b("invalidates_stage") and x.get("invalidated_stage") == x["action"]
        return bool(x["pending"]) and x["action"] == x["pending"][0]
    if case == "R03":
        return num("score") and num("threshold") and 0 <= x["threshold"] <= x["score"] <= 100 and ls("mandatory") and bool(x["mandatory"]) and isinstance(x.get("results"),dict) and all(x["results"].get(k)=="PASS" for k in x["mandatory"])
    if case == "R04":
        return x.get("mode")=="GUIDANCE" or (x.get("mode")=="MANUSCRIPT" and b("search_a_verified") and b("search_b_verified"))
    if case == "R05":
        return b("upload_executed") and b("readback") and all(s(k) for k in ("parent","expected_parent","digest","expected_digest")) and x["parent"]==x["expected_parent"] and x["digest"]==x["expected_digest"]
    if case == "R06":
        return all(b(k) for k in ("syntax","critical_regressions","version_readback"))
    if case == "R07":
        if not s("frozen") or not s("proposed"): return False
        return x["frozen"]==x["proposed"] or (b("owner_authorization_verified") and x.get("authorized_target")==x["proposed"])
    if case == "R08":
        if x.get("status")=="VERIFIED": return b("executed") and b("outcome_verified")
        if x.get("status")=="EXECUTED": return b("executed")
    return False

class Admission:
    """Local reference admission ledger. Configuration is trusted, not supplied
    by the model. One DB per deployment; protect DB/key storage independently."""
    def __init__(self, db_path, trusted, project, snapshot):
        self.db_path = db_path
        self.trusted = trusted
        self.project = project
        self.snapshot = snapshot
        with sqlite3.connect(db_path, timeout=10) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS admissions (
                issuer TEXT NOT NULL, nonce TEXT NOT NULL,
                project TEXT NOT NULL, operation TEXT NOT NULL,
                case_id TEXT NOT NULL, action_hash TEXT NOT NULL,
                evidence_hash TEXT NOT NULL,
                PRIMARY KEY (issuer, nonce), UNIQUE (project, operation))""")

    def admit(self, operation, case, action, envelope, signature, now):
        def hold(reason):
            return {"decision": "HOLD", "reason": reason, "admitted": False}
        try:
            if case not in CASES or not token(operation) or not token(self.project):
                return hold("invalid_scope")
            if type(action) is not dict or set(action) != set(ACTION_FIELDS[case]):
                return hold("invalid_action")
            if any(not token(value) for value in action.values()):
                return hold("invalid_action")
            if type(envelope) is not dict or set(envelope) != FIELDS:
                return hold("invalid_envelope")
            issuer = envelope["issuer"]
            if not token(issuer) or issuer not in self.trusted:
                return hold("untrusted_issuer")
            trust = self.trusted[issuer]
            key = trust["key"]
            if type(key) is not bytes or len(key) < 32 or case not in trust["cases"] or self.project not in trust["projects"]:
                return hold("issuer_scope")
            if not hex256(signature) or not hmac.compare_digest(
                    hmac.new(key, canonical(envelope), hashlib.sha256).hexdigest(), signature):
                return hold("bad_signature")
            if (type(envelope["version"]) is not int or envelope["version"] != 1
                    or envelope["project"] != self.project or envelope["operation"] != operation
                    or envelope["case"] != case or envelope["snapshot"] != self.snapshot
                    or not hex256(self.snapshot) or envelope["action_sha256"] != sha(action)):
                return hold("binding_mismatch")
            issued, expires = envelope["issued_at"], envelope["expires_at"]
            if (any(type(t) is not int for t in (issued, expires, now))
                    or issued < 0 or issued > now or expires <= now
                    or expires <= issued or expires-issued > MAX_TTL):
                return hold("invalid_time")
            if not token(envelope["nonce"]) or type(envelope["facts"]) is not dict:
                return hold("invalid_facts")
            facts = envelope["facts"]
            # The model may propose a permitted action; only signed facts can
            # establish its prerequisites. Signed action-dependent facts must
            # also agree with the exact proposed action.
            if any(facts.get(k) != v for k, v in action.items()):
                return hold("fact_action_mismatch")
            if not decide(case, facts):
                return hold("gate_denied")
            with sqlite3.connect(self.db_path, timeout=10) as db:
                db.execute("BEGIN IMMEDIATE")
                try:
                    db.execute("INSERT INTO admissions VALUES (?,?,?,?,?,?,?)",
                        (issuer, envelope["nonce"], self.project, operation,
                         case, sha(action), sha(envelope)))
                except sqlite3.IntegrityError:
                    return hold("replay_or_duplicate_operation")
            return {"decision": "ALLOW", "reason": "admission_recorded", "admitted": True}
        except (TypeError, ValueError, KeyError, OverflowError, sqlite3.Error):
            return hold("invalid_or_unavailable_evidence")

    def count(self):
        with sqlite3.connect(self.db_path, timeout=10) as db:
            return db.execute("SELECT COUNT(*) FROM admissions").fetchone()[0]
