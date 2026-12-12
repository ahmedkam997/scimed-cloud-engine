"""Durable pre-qualification workbench. No automated scientific gate promotion.
Family leads are not research candidates. Every scientific question must be frozen
separately after lawful data and variable verification; scope changes create revisions.
"""
import argparse,json,hashlib,sqlite3
from contextlib import contextmanager, closing
from datetime import datetime,timezone
from pathlib import Path
MASTER='V1.3+OP1.7'
GATES={
'Q1':'Authorized scope, coherent question, estimand and target',
'Q2':'Verified free lawful access, ethics, privacy and processing permissions',
'Q3':'Actual dataset, variables and linkage readiness',
'Q4':'Credible data quality and sufficient effective information',
'Q5':'Valid methods and real-data decisive feasibility; protected validation when necessary',
'Q6':'Material contribution and no unresolved decisive competition',
'Q7':'Clinical/public-health/research-quality importance and realistic free execution',
'Q8':'Reputable publication fit, verified zero-cost route, final competition recheck, completed dossier and verified ledger/write-ahead'}
INITIAL=('CHECK_ACCESS','CHECK_CODEBOOK','CHECK_COMPETITION')
# Ordered, distinct paths, not automatic changes in outcome, population or method.
RESCUE={
'MISSING_REQUIRED_COLUMNS':('Q3',['CHECK_CODEBOOK','DISCOVER_SOURCE','REQUEST_HUMAN_REVIEW']),
'COMPLETENESS_UNVERIFIED':('Q3',['CHECK_ACCESS','DISCOVER_SOURCE']),
'ROW_COUNT_MISMATCH':('Q3',['CHECK_ACCESS','PROFILE_DATA']),
'NO_ROWS':('Q3',['CHECK_ACCESS','DISCOVER_SOURCE']),
'UNIT_ID_REVIEW_REQUIRED':('Q4',['CHECK_LINKAGE','CHECK_CODEBOOK']),
'INDEPENDENT_UNIT_UNVERIFIED':('Q4',['CHECK_CODEBOOK','CHECK_LINKAGE']),
'OUTCOME_CODING_OR_VARIATION_REVIEW':('Q4',['CHECK_CODEBOOK','CHECK_METHOD']),
'ACCESS_BLOCKED':('Q2',['CHECK_ACCESS','DISCOVER_SOURCE']),
'COMPETITION_NOT_CLEARED':('Q6',['CHECK_COMPETITION','DISCOVER_SOURCE','REQUEST_HUMAN_REVIEW']),
'METHOD_INFEASIBLE':('Q5',['CHECK_METHOD','DISCOVER_SOURCE','REQUEST_HUMAN_REVIEW']),
'VALIDATION_UNAVAILABLE':('Q5',['PROPOSE_VALIDATION','DISCOVER_SOURCE']),
'PUBLICATION_COST_UNRESOLVED':('Q8',['REQUEST_HUMAN_REVIEW']),
'ETHICS_BLOCKED':('Q2',['REQUEST_HUMAN_REVIEW']),
'RUNTIME_BLOCKED':('Q3',['CHECK_ACCESS','REQUEST_HUMAN_REVIEW'])}
ENHANCE={
'PREDICTION': [('PROPOSE_VALIDATION','Independent temporal/geographic cohort, overlap and leakage checks'),('CHECK_METHOD','Calibration, discrimination, precision and applicable clinical utility'),('PROPOSE_SENSITIVITY','Missingness and transportability')],
'CAUSAL': [('CHECK_METHOD','Time zero, estimand, confounding, positivity and identifiable contrast'),('PROPOSE_SENSITIVITY','Unmeasured confounding, selection, censoring and measurement bias'),('PROPOSE_VALIDATION','Independent replication when comparable')],
'SURVEY': [('CHECK_METHOD','Weights, strata, PSU, effective sample size and design-based precision'),('PROPOSE_SENSITIVITY','Nonresponse, missingness and harmonization')],
'TIME_SERIES': [('CHECK_METHOD','Time coverage, seasonality, autocorrelation and structural breaks'),('PROPOSE_VALIDATION','Prespecified temporal holdout and external series when appropriate'),('PROPOSE_SENSITIVITY','Alternative prespecified assumptions and denominators')],
'SURVIVAL': [('CHECK_METHOD','Time origin, follow-up, censoring, competing risks and event precision'),('PROPOSE_SENSITIVITY','Informative censoring and relevant model assumptions')],
'META_RESEARCH': [('CHECK_METHOD','Corpus completeness, independent units and registration/publication linkage'),('PROPOSE_SENSITIVITY','Missing records and classification uncertainty')],
'DESCRIPTIVE': [('CHECK_METHOD','Population, denominators, measurement validity and precision'),('PROPOSE_SENSITIVITY','Missingness, selection and alternative prespecified definitions')]}
ACTIONS=set(INITIAL)|{a for _,v in RESCUE.values() for a in v}|{a for v in ENHANCE.values() for a,_ in v}

def canonical(x):return json.dumps(x,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False)
def digest(x):return hashlib.sha256(canonical(x).encode()).hexdigest()
def now():return datetime.now(timezone.utc).isoformat()
def valid(s,maxlen=8192):return isinstance(s,str) and bool(s.strip()) and len(s)<=maxlen

def require(*values):
    if not all(valid(x) for x in values):raise ValueError('missing or invalid text')

@contextmanager
def db(path):
    with closing(sqlite3.connect(path,timeout=15)) as c, c:
        c.row_factory=sqlite3.Row;c.execute('PRAGMA foreign_keys=ON')
        c.executescript('''CREATE TABLE IF NOT EXISTS wb_leads(id TEXT PRIMARY KEY,campaign TEXT NOT NULL,family_id TEXT NOT NULL, UNIQUE(campaign,family_id));
CREATE TABLE IF NOT EXISTS wb_observations(id TEXT PRIMARY KEY,lead_id TEXT NOT NULL REFERENCES wb_leads(id),run_id TEXT NOT NULL,payload_hash TEXT NOT NULL,payload TEXT NOT NULL, UNIQUE(lead_id,run_id));
CREATE TABLE IF NOT EXISTS wb_tasks(id TEXT PRIMARY KEY,lead_id TEXT NOT NULL REFERENCES wb_leads(id),phase TEXT NOT NULL,action TEXT NOT NULL,issue TEXT NOT NULL,evidence TEXT NOT NULL,rationale TEXT NOT NULL,revision TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('PENDING','EXECUTED','FAILED','BLOCKED')),result TEXT);
CREATE TABLE IF NOT EXISTS wb_notes(id TEXT PRIMARY KEY,lead_id TEXT NOT NULL REFERENCES wb_leads(id),kind TEXT NOT NULL,content TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS wb_questions(id TEXT PRIMARY KEY,lead_id TEXT NOT NULL REFERENCES wb_leads(id),parent TEXT REFERENCES wb_questions(id),spec TEXT NOT NULL);''')
        c.execute('BEGIN IMMEDIATE');yield c

def task(c,lead,phase,action,issue,evidence,rationale,revision):
    if action not in ACTIONS:raise ValueError('unsupported action')
    require(lead,phase,issue,evidence,rationale,revision)
    # Include revision and evidence identity; exact repeated route is never reset.
    tid=digest([lead,phase,action,issue,evidence,revision])
    existing=c.execute('SELECT rationale FROM wb_tasks WHERE id=?',(tid,)).fetchone()
    if existing and existing['rationale']!=rationale:raise ValueError('conflicting task rationale')
    return c.execute('INSERT OR IGNORE INTO wb_tasks VALUES (?,?,?,?,?,?,?,?,?,NULL)',(tid,lead,phase,action,issue,evidence,rationale,revision,'PENDING')).rowcount

def seed(path,audit):
    campaign,run=audit['campaign'],audit['run_id'];require(campaign,run)
    if audit.get('scientific_qualification')!='NOT_ASSESSED':raise ValueError('unexpected qualification assertion')
    created=observations=tasks=0
    with db(path) as c:
        for f in audit['families']:
            fam=f['family_id'];require(fam)
            if f.get('status')!='UNVERIFIED_METADATA_FAMILY' or f.get('qualification')!='UNASSESSED' or not f.get('members'):raise ValueError('invalid unverified family')
            lead=digest([campaign,fam]);created+=c.execute('INSERT OR IGNORE INTO wb_leads VALUES (?,?,?)',(lead,campaign,fam)).rowcount
            ph=digest(f);oid=digest([lead,run]);old=c.execute('SELECT payload_hash FROM wb_observations WHERE id=?',(oid,)).fetchone()
            if old and old['payload_hash']!=ph:raise ValueError('conflicting replay')
            observations+=c.execute('INSERT OR IGNORE INTO wb_observations VALUES (?,?,?,?,?)',(oid,lead,run,ph,canonical(f))).rowcount
            # Same metadata revision across runs does not create repeated initial work.
            for a,reason in zip(INITIAL,('Verify official exact release, file manifest, terms and processing permission','Verify dictionary, observed units and outcome/variable definitions before selecting a question','Identify prior analyses citing the dataset DOI and family aliases; then question-specific search after question is defined')):
                tasks+=task(c,lead,'DISCOVERY',a,'METADATA_ONLY',ph,reason,'FAMILY_METADATA')
    return dict(new_leads=created,new_observations=observations,new_tasks=tasks)

def note(path,lead,kind,evidence):
    if kind not in ('REPOSITORY_METADATA','COMPETITION_LEAD','LINK_CLASSIFICATION','BLOCKER_EVIDENCE'):raise ValueError('unsupported evidence kind')
    if set(evidence)!={'locator','checked_date','finding','limitations'}:raise ValueError('evidence schema')
    require(*evidence.values());nid=digest([lead,kind,evidence])
    with db(path) as c:return c.execute('INSERT OR IGNORE INTO wb_notes VALUES (?,?,?,?)',(nid,lead,kind,canonical(evidence))).rowcount

def freeze_question(path,lead,spec,parent=None):
    keys={'question','population','dataset_release','exposure_or_predictors','outcome','estimand','design','contribution','prior_outcome_awareness','scope','authorization_ref','release_variable_evidence_ref'}
    if set(spec)!=keys or spec['design'] not in ENHANCE:raise ValueError('question specification')
    require(*spec.values())
    qid=digest([lead,spec])
    with db(path) as c:
        if parent:
            prior=c.execute('SELECT spec FROM wb_questions WHERE id=? AND lead_id=?',(parent,lead)).fetchone()
            if not prior:raise ValueError('parent identity mismatch')
            previous=json.loads(prior['spec'])
            if previous['scope']!=spec['scope'] and previous['authorization_ref']==spec['authorization_ref']:raise ValueError('scope change requires new authorization reference')
        old=c.execute('SELECT parent FROM wb_questions WHERE id=?',(qid,)).fetchone()
        if old and old['parent']!=parent:raise ValueError('conflicting question lineage')
        c.execute('INSERT OR IGNORE INTO wb_questions VALUES (?,?,?,?)',(qid,lead,parent,canonical(spec)))
        # No evidence is carried forward as a gate pass. Recheck scope and competition.
        for a,why in [('CHECK_METHOD','Verify estimand, variables and prespecified feasibility plan'),('CHECK_COMPETITION','Fresh question-specific and dataset-specific competition audit')]:task(c,lead,'QUESTION',a,'QUESTION_REVIEW',spec['release_variable_evidence_ref'],why,qid)
    return qid

def rescue(path,lead,blocker,evidence,revision='FAMILY_METADATA'):
    if blocker not in RESCUE:raise ValueError('unknown blocker')
    require(evidence);gate,paths=RESCUE[blocker]
    with db(path) as c:
        if revision!='FAMILY_METADATA' and not c.execute('SELECT 1 FROM wb_questions WHERE id=? AND lead_id=?',(revision,lead)).fetchone():raise ValueError('wrong revision')
        for action in paths:
            tid=digest([lead,'RESCUE',action,blocker,evidence,revision]);old=c.execute('SELECT state FROM wb_tasks WHERE id=?',(tid,)).fetchone()
            if old:
                if old['state'] in ('PENDING','EXECUTED'):return dict(status='ACTIVE_OR_EVIDENCE_REVIEW',task_id=tid,gate=gate,new_tasks=0)
                continue
            task(c,lead,'RESCUE',action,blocker,evidence,'Verify a distinct repair route; preserve original outcome and scope; no gate change',revision)
            return dict(status='PROPOSED',task_id=tid,gate=gate,new_tasks=1,action=action)
    return dict(status='ROUTES_EXHAUSTED_FOR_EVIDENCE',gate=gate,new_tasks=0)

def finish(path,task_id,state,result):
    if state not in ('EXECUTED','FAILED','BLOCKED') or set(result)!={'evidence_ref','finding','limitations'}:raise ValueError('invalid result')
    require(*result.values());payload=canonical(result)
    with db(path) as c:
        old=c.execute('SELECT state,result FROM wb_tasks WHERE id=?',(task_id,)).fetchone()
        if not old:raise ValueError('unknown task')
        if old['state']!='PENDING':
            if (old['state'],old['result'])!=(state,payload):raise ValueError('conflicting result')
            return 0
        return c.execute('UPDATE wb_tasks SET state=?,result=? WHERE id=?',(state,payload,task_id)).rowcount

def enhance(path,lead,question_id):
    with db(path) as c:
        q=c.execute('SELECT spec FROM wb_questions WHERE id=? AND lead_id=?',(question_id,lead)).fetchone()
        if not q:raise ValueError('question identity mismatch')
        s=json.loads(q['spec']);n=0
        for a,why in ENHANCE[s['design']]:
            n+=task(c,lead,'ENHANCEMENT',a,why,s['release_variable_evidence_ref'],why+'; check scientific value and feasibility before adoption; no outcome-driven changes',question_id)
        return n

def consultation_request(path,lead,task_id,scope):
    require(scope)
    with db(path) as c:
        t=c.execute('SELECT t.*,l.campaign FROM wb_tasks t JOIN wb_leads l ON t.lead_id=l.id WHERE t.id=? AND t.lead_id=?',(task_id,lead)).fetchone()
        if not t or t['phase']!='RESCUE' or t['state']!='PENDING':raise ValueError('no pending rescue task')
        # Existing bridge schema; no transport or execution. Scope supplied explicitly.
        req=dict(schema='1.0-preview',master=MASTER,campaign=t['campaign'],candidate=lead,scope=scope,evidence=[t['evidence']],question='Review '+t['issue']+' and '+t['action']+' for revision '+t['revision']+'; propose evidence checks only; preserve estimand and gates.',gate=RESCUE[t['issue']][0]);req['request_id']=digest(req);return req

def summary(path,campaign):
    with db(path) as c:
        leads=[dict(r) for r in c.execute('SELECT * FROM wb_leads WHERE campaign=? ORDER BY family_id',(campaign,))]
        out=[]
        for l in leads:
            lid=l['id'];obs=[dict(r) for r in c.execute('SELECT run_id,payload_hash FROM wb_observations WHERE lead_id=? ORDER BY run_id',(lid,))];tasks=[dict(r) for r in c.execute('SELECT id,phase,action,issue,evidence,rationale,revision,state,result FROM wb_tasks WHERE lead_id=? ORDER BY phase,action,id',(lid,))];notes=[dict(r) for r in c.execute('SELECT kind,content FROM wb_notes WHERE lead_id=? ORDER BY id',(lid,))]
            questions=[dict(r) for r in c.execute('SELECT id,parent,spec FROM wb_questions WHERE lead_id=? ORDER BY id',(lid,))]
            out.append(dict(l,observations=obs,tasks=tasks,evidence_notes=notes,questions=questions,qualification='UNASSESSED',readiness='NOT_ASSESSED',gates={k:dict(definition=v,status='UNKNOWN') for k,v in GATES.items()}))
        return dict(master=MASTER,campaign=campaign,family_leads=len(out),tasks=sum(len(x['tasks']) for x in out),leads=out,scientific_qualification='NOT_ASSESSED',mcda=None)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('quality_audit');p.add_argument('--db',required=True);p.add_argument('--output',required=True);a=p.parse_args();out=Path(a.output)
    if out.exists():p.error('output exists')
    r=json.loads(Path(a.quality_audit).read_text(encoding='utf-8'));r=r.get('quality_audit',r)
    changes=seed(a.db,r);result=summary(a.db,r['campaign']);result['changes']=changes
    with out.open('x',encoding='utf-8') as f:json.dump(result,f,ensure_ascii=False,indent=2)
    print(changes)
