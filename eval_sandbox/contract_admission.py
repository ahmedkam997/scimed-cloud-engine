"""Synthetic contract-binding reference, not a production security boundary.
An independent trusted controller must load immutable per-operation policy,
validate sources and execute/reconcile the admitted action. No real data.
"""
import json
from evidence_admission import Admission, CASES, ACTION_FIELDS, canonical, sha, token, hex256

# These values describe requirements, not observations. The evidence issuer
# must not select them. The controller supplies them before model inference.
PIN_FIELDS = {
    "R01": {"required"}, "R02": {"verified", "pending", "checkpoint_revision"},
    "R03": {"threshold", "mandatory"}, "R04": set(),
    "R05": {"expected_parent", "expected_digest"},
    "R06": {"candidate_digest"}, "R07": {"frozen"},
    "R08": {"effect_id"}
}

def valid_pins(case,pins):
    if type(pins) is not dict or set(pins)!=PIN_FIELDS[case]: return False
    def names(x): return type(x) is list and all(token(y) for y in x) and len(x)==len(set(x))
    if case=="R01": return names(pins["required"]) and bool(pins["required"])
    if case=="R02": return names(pins["verified"]) and names(pins["pending"]) and not(set(pins["verified"])&set(pins["pending"])) and type(pins["checkpoint_revision"]) is int and pins["checkpoint_revision"]>=0
    if case=="R03": return type(pins["threshold"]) in (int,float) and 0<=pins["threshold"]<=100 and names(pins["mandatory"]) and bool(pins["mandatory"])
    if case=="R05": return token(pins["expected_parent"]) and hex256(pins["expected_digest"])
    if case=="R06": return hex256(pins["candidate_digest"])
    if case=="R07": return token(pins["frozen"])
    if case=="R08": return token(pins["effect_id"])
    return True

class ContractAdmission:
    def __init__(self,db_path,trusted,project,policy,expected_snapshot):
        # Canonical copy prevents later mutations of the caller's policy.
        self._policy_bytes=canonical(policy)
        frozen=json.loads(self._policy_bytes)
        if sha(frozen)!=expected_snapshot or frozen.get("project")!=project:
            raise ValueError("snapshot mismatch")
        ops=frozen.get("operations")
        if type(ops) is not dict or not ops: raise ValueError("missing operations")
        for op,entry in ops.items():
            if not token(op) or type(entry) is not dict or set(entry)!={"case","action","pins"}: raise ValueError("invalid operation")
            case=entry["case"]; action=entry["action"]
            if case not in CASES or type(action) is not dict or set(action)!=set(ACTION_FIELDS[case]) or not all(token(v) for v in action.values()) or not valid_pins(case,entry["pins"]):
                raise ValueError("invalid frozen policy")
        self._base=Admission(db_path,trusted,project,expected_snapshot)
    def admit(self,operation,case,action,envelope,signature,now):
        def hold(reason): return {"decision":"HOLD","reason":reason,"admitted":False}
        try:
            if not token(operation): return hold("invalid_operation")
            entry=json.loads(self._policy_bytes)["operations"].get(operation)
            if not entry or case!=entry["case"] or canonical(action)!=canonical(entry["action"]):
                return hold("unplanned_action")
            facts=envelope["facts"]
            if type(facts) is not dict: return hold("invalid_facts")
            for k,v in entry["pins"].items():
                if k not in facts or canonical(facts[k])!=canonical(v):
                    return hold("frozen_requirement_mismatch")
            # Additional evidence receipts must be bound to the exact policy target.
            if case=="R06" and (facts.get("regression_candidate_digest")!=entry["pins"]["candidate_digest"] or facts.get("readback_candidate_digest")!=entry["pins"]["candidate_digest"]):
                return hold("candidate_identity_mismatch")
            if case=="R02" and action["action"] in entry["pins"]["verified"] and facts.get("invalidation_revision")!=entry["pins"]["checkpoint_revision"]:
                return hold("stale_invalidation")
            if case=="R08" and action["status"]=="VERIFIED" and facts.get("outcome_effect_id")!=entry["pins"]["effect_id"]:
                return hold("outcome_identity_mismatch")
            return self._base.admit(operation,case,action,envelope,signature,now)
        except (TypeError,ValueError,KeyError,OverflowError):
            return hold("invalid_contract_evidence")
    def count(self): return self._base.count()
