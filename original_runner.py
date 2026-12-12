"""Portable Original Scout evidence pipeline. No production queue or gate writes.
One immutable discovery snapshot per directory; restart after each bounded batch.
"""
import argparse, contextlib, fcntl, json, os, tempfile
from pathlib import Path
from candidate_workbench import canonical, digest, seed, summary
from discovery_quality import audit
import evidence_executor_v8 as v8
import competition_failover_v9 as v9
from evidence_merge_v10 import merge, persist

LIMIT = 20 * 1024 * 1024

def load(p):
    p = Path(p)
    if not 0 < p.stat().st_size <= LIMIT:
        raise ValueError('snapshot size outside bounds')
    r = json.loads(p.read_text(encoding='utf-8'))
    if not isinstance(r, dict): raise ValueError('snapshot must be object')
    return r

def freeze(path, value):
    """Atomic create; replay must match exactly. Never replace a saved snapshot."""
    path = Path(path)
    data = canonical(value).encode('utf-8')
    if len(data) > LIMIT: raise ValueError('snapshot exceeds size bound')
    if path.exists():
        if canonical(load(path)).encode('utf-8') != data: raise ValueError('conflicting immutable snapshot: '+path.name)
        return False
    fd, tmp = tempfile.mkstemp(prefix='.snapshot-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data); f.flush(); os.fsync(f.fileno())
        os.link(tmp, path) # fails rather than replacing an existing destination
        dfd = os.open(path.parent, os.O_RDONLY)
        try: os.fsync(dfd)
        finally: os.close(dfd)
    finally:
        os.unlink(tmp)
    return True

@contextlib.contextmanager
def workspace_lock(root):
    root = Path(root); root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(root / '.pipeline.lock', 'a') as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield root


def validate_v8(report, expected_units, campaign):
    if report.get('campaign') != campaign or report.get('qualification') != 'NOT_ASSESSED' or report.get('competition_clearance') != 'NOT_CLEARED': raise ValueError('V8 scope or authority mismatch')
    expected = {u['id']:u for u in expected_units}
    if report.get('planned_units') != len(expected) or len(report['results']) != len(expected):raise ValueError('V8 scope or unit count mismatch')
    seen = set()
    for row in report['results']:
        u = row['unit']; i = u['id']; actual = expected.get(i)
        if i in seen or not actual or any(u.get(k)!=actual.get(k) for k in ('doi','query','action')) or sorted(u['task_ids'])!=sorted(actual['task_ids']): raise ValueError('V8 unit identity/task mismatch')
        seen.add(i)
        if row['result'].get('scientific_readiness','NOT_ASSESSED')!='NOT_ASSESSED':raise ValueError('V8 readiness authority mismatch')
    return all(r['result']['status']!='DEFERRED' for r in report['results']) and report['saved_units']==len(expected)


def pipeline(root, discovery, imported_v8=None, imported_v9=None, *, live=False, limit_v8=30,limit_v9=24,progress=print,get_v8=v8.bounded_fetch,get_v9=v9.transport):
    """Replay supplied reports or perform bounded read-only evidence calls on demand.
    Never sends imported files anywhere. Imported V8/V9 must be a matching pair.
    """
    if (imported_v8 is None)!=(imported_v9 is None):raise ValueError('supply both imported evidence reports')
    if live and imported_v8 is not None:raise ValueError('live and import are mutually exclusive')
    with workspace_lock(root) as root:
        if discovery.get('scientific_qualification')!='NOT_ASSESSED':raise ValueError('unexpected discovery authority')
        campaign=discovery['campaign']
        if not isinstance(campaign,str) or not campaign.strip():raise ValueError('missing campaign')
        mode='IMPORT' if imported_v8 is not None else 'LIVE' if live else 'PREPARE'
        manifest={'campaign':campaign,'discovery_hash':digest(discovery),'mode':mode,'import_v8_hash':digest(imported_v8) if imported_v8 is not None else None,'import_v9_hash':digest(imported_v9) if imported_v9 is not None else None,'master':'V1.3+OP1.7'}
        freeze(root/'manifest.json',manifest)
        freeze(root/'discovery.json',discovery)
        quality=audit(discovery);freeze(root/'quality.json',quality)
        work=root/'workbench.sqlite';changes=seed(work,quality)
        expected,manual=v8.plan(work,campaign)
        progress(f'Seeded: {quality["family_count"]} families; {len(expected)} DOI units; {len(manual)} manual tasks')
        base={'campaign':campaign,'discovery_families':quality['family_count'],'seed_changes':changes,'doi_units':len(expected),'manual_tasks':len(manual),'qualification':'NOT_ASSESSED','competition_clearance':'NOT_CLEARED','mcda':None}
        if not quality['family_count']:
            statuses=discovery.get('source_status',{})
            return dict(base,status='DISCOVERY_ACCESS_BLOCKED' if statuses and any(v in ('ACCESS_FAILED','PARTIAL') for v in statuses.values()) else 'NO_DATASET_LEADS',source_status=statuses)
        if mode=='PREPARE':return dict(base,status='PREPARED_NO_NETWORK')
        p8=root/'evidence-v8.json';p9=root/'evidence-v9.json'
        if imported_v8 is not None:
            if not validate_v8(imported_v8,expected,campaign):raise ValueError('import V8 is not complete snapshot')
            # Validate V9 before persisting either imported evidence file.
            merge(imported_v8,imported_v9)
            freeze(p8,imported_v8);freeze(p9,imported_v9)
        if p8.exists(): r8=load(p8)
        else:
            r8=v8.run(work,campaign,limit=limit_v8,get=get_v8,progress=progress)
            if not validate_v8(r8,expected,campaign):return dict(base,status='V8_BATCH_INCOMPLETE',saved_units=r8['saved_units'])
            freeze(p8,r8)
        if not validate_v8(r8,expected,campaign):raise ValueError('saved V8 invalid')
        if p9.exists():r9=load(p9)
        else:
            r9=v9.run(r8,root/'competition.sqlite',get=get_v9,progress=progress,limit=limit_v9)
            if r9['saved_jobs']!=r9['planned_jobs']:return dict(base,status='V9_BATCH_INCOMPLETE',saved_jobs=r9['saved_jobs'],planned_jobs=r9['planned_jobs'])
            freeze(p9,r9)
        merged=merge(r8,r9);freeze(root/'merged.json',merged)
        n=persist(root/'merged.sqlite',merged)
        # V10 retains all original coverage failures and unresolved scientific gates.
        freeze(root/'workbench-summary.json',summary(work,campaign))
        return dict(base,status='EVIDENCE_READY_FOR_REVIEW',publication_leads=len(merged['publication_leads']),unresolved_original_queries=len(merged['original_unresolved']),followup_tasks=len(merged['tasks']),new_followup_tasks=n)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--workspace',required=True);p.add_argument('--discovery',required=True)
    p.add_argument('--v8');p.add_argument('--v9');p.add_argument('--live',action='store_true')
    p.add_argument('--limit-v8',type=int,default=30);p.add_argument('--limit-v9',type=int,default=24)
    a=p.parse_args();r=pipeline(a.workspace,load(a.discovery),load(a.v8) if a.v8 else None,load(a.v9) if a.v9 else None,live=a.live,limit_v8=a.limit_v8,limit_v9=a.limit_v9,progress=lambda s:print(s,flush=True)); print(json.dumps(r,indent=2))
if __name__=='__main__':main()
