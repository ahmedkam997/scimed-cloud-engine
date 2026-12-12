"""Durable local ingestion of Drive consultation proposals; no execution or gate changes."""
import argparse
import hashlib
import json
import sqlite3
from pathlib import Path

MASTER = 'V1.3+OP1.7'
ACTIONS = {'DISCOVER_SOURCE','CHECK_ACCESS','CHECK_CODEBOOK','CHECK_COMPETITION',
           'PROFILE_DATA','CHECK_LINKAGE','CHECK_METHOD','PROPOSE_VALIDATION',
           'PROPOSE_SENSITIVITY','REQUEST_HUMAN_REVIEW'}
IDENTITY = {'request_id','campaign','candidate','scope','master'}

def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
        ensure_ascii=False, allow_nan=False).encode('utf-8')).hexdigest()

def nonempty(x):
    return isinstance(x, str) and bool(x.strip()) and len(x) <= 8192

def validate(req, resp):
    if not isinstance(req, dict) or set(req) != IDENTITY | {'schema','evidence','question','gate'}:
        raise ValueError('request schema')
    if not all(nonempty(req[k]) for k in IDENTITY | {'question'}) or req['schema'] != '1.0-preview' or req['master'] != MASTER or req['gate'] not in {f'Q{i}' for i in range(1,9)}:
        raise ValueError('request identity or gate')
    if not isinstance(req['evidence'], list) or not req['evidence'] or not all(nonempty(x) for x in req['evidence']):
        raise ValueError('request evidence')
    if req['request_id'] != digest({k:v for k,v in req.items() if k!='request_id'}):
        raise ValueError('request fingerprint')
    if not isinstance(resp, dict) or set(resp) != IDENTITY | {'disposition','actions'}:
        raise ValueError('response schema')
    if any(resp[k] != req[k] for k in IDENTITY):
        raise ValueError('response identity')
    if resp['disposition'] not in ('PROPOSE_ACTIONS','PARK','HUMAN_REVIEW'):
        raise ValueError('disposition')
    actions=resp['actions']
    if not isinstance(actions,list) or len(actions)>8 or bool(actions)!=(resp['disposition']=='PROPOSE_ACTIONS'):
        raise ValueError('action count or disposition')
    tasks=[]
    for p in actions:
        if not isinstance(p,dict) or set(p)!={'type','rationale','evidence','target'} or not all(nonempty(x) for x in p.values()) or p['type'] not in ACTIONS:
            raise ValueError('action schema or authority')
        op=digest({'request':req['request_id'],'proposal':p})
        if any(t['operation_id']==op for t in tasks): raise ValueError('duplicate proposal')
        tasks.append(dict(p,operation_id=op,status='PENDING_INDEPENDENT_VERIFICATION'))
    return tasks

def ingest(db_path, req, resp):
    tasks=validate(req,resp); rid=req['request_id']; rhash=digest(resp)
    with sqlite3.connect(db_path,timeout=15) as db:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('CREATE TABLE IF NOT EXISTS consultations (request_id TEXT PRIMARY KEY, response_hash TEXT NOT NULL, request_json TEXT NOT NULL, response_json TEXT NOT NULL, disposition TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS proposals (operation_id TEXT PRIMARY KEY, request_id TEXT NOT NULL REFERENCES consultations(request_id), proposal_json TEXT NOT NULL, status TEXT NOT NULL)')
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT response_hash FROM consultations WHERE request_id=?',(rid,)).fetchone()
        if row:
            if row[0]!=rhash: raise ValueError('conflicting response for consumed request')
            return {'status':'ALREADY_INGESTED','new_tasks':0,'request_id':rid}
        db.execute('INSERT INTO consultations VALUES (?,?,?,?,?)',(rid,rhash,json.dumps(req),json.dumps(resp),resp['disposition']))
        for t in tasks:
            db.execute('INSERT INTO proposals VALUES (?,?,?,?)',(t['operation_id'],rid,json.dumps(t),t['status']))
    return {'status':'INGESTED','new_tasks':len(tasks),'request_id':rid}

def load(path):
    p=Path(path)
    if p.stat().st_size>65536: raise ValueError('file too large')
    return json.loads(p.read_text(encoding='utf-8'))

if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--db',required=True);cli.add_argument('--request',required=True);cli.add_argument('--response',required=True)
    args=cli.parse_args()
    print(json.dumps(ingest(args.db,load(args.request),load(args.response))))
