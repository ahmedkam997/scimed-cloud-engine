"""Consolidate exact V8/V9 snapshots without erasing failed search coverage."""
import argparse, collections, json, re, sqlite3, contextlib
from pathlib import Path
from competition_failover_v9 import plan, digest, canonical, doi_norm

VERSION={'HasVersion','IsVersionOf','IsNewVersionOf','IsPreviousVersionOf'}
CONTEXT={'IsIdenticalTo','IsDerivedFrom','IsSourceOf'}
PUBLICATION={'IsCitedBy','IsSupplementTo','IsReferencedBy','IsDocumentedBy','IsDescribedBy'}

def merge(v8,v9):
    expected=plan(v8); jobs={j['id']:j for j in expected['jobs']}
    if v9['snapshot']!=expected['snapshot'] or v9['campaign']!=expected['campaign'] or v9.get('qualification')!='NOT_ASSESSED' or v9.get('competition_clearance')!='NOT_CLEARED':raise ValueError('snapshot or authority mismatch')
    if v9['planned_jobs']!=len(jobs) or len(v9['results'])!=len(jobs):raise ValueError('job coverage mismatch')
    seen=set(); edges=[]; refs={}; work={}; aliases=[]; coverage=[]
    def ref(dataset,h,source):
        d=doi_norm(h.get('doi'));p=h.get('pmcid');p=p if isinstance(p,str) and re.fullmatch(r'PMC\d+',p) else None
        if not d and not p: return
        key=d or p
        refs.setdefault((dataset,key),[]).append(dict(doi=d,pmcid=p,title=h.get('title'),source=source))
    for x in v8['results']:
        u,r=x['unit'],x['result'];d=u['doi'];s=r['status']
        if u['action']=='CHECK_ACCESS':
            z=r['prior']['report'] if s=='REUSE_PRIOR_METADATA' else r
            work[d]=dict(status=s,title=z.get('title'),release=z.get('release_identity'),concept=z.get('concept_doi'),files=z.get('files',[]),rights=z.get('rights_metadata'),access=z.get('access_metadata'),landing=z.get('landing_page'),source=u['id'])
            if z.get('release_identity') and z.get('concept_doi'): aliases.append(dict(concept=z['concept_doi'],release=z['release_identity'],source=u['id']))
        elif u['action']=='CHECK_COMPETITION':
            coverage.append(dict(source='Europe PMC',doi=d,unit=u['id'],status=s))
            hs=r['prior']['hits'] if s=='REUSE_PRIOR_QUERY' else r.get('hits',[])
            for h in hs:ref(d,h,u['id'])
    for x in v9['results']:
        j,r=x['job'],x['result'];i=j['id'];d=j['doi'];route=j['route']
        if i in seen or jobs.get(i)!=j:raise ValueError('unexpected or duplicate job')
        seen.add(i)
        s=r['status'];coverage.append(dict(source=route,doi=d,unit=i,status=s))
        if s=='DEFERRED':continue
        if r.get('doi')!=d or r.get('route')!=route or r.get('competition_clearance')!='NOT_CLEARED' or r.get('reuse_verified') is not False or r.get('coverage_equivalent_to_epmc') is not False:raise ValueError('result identity or authority mismatch')
        for h in r.get('hits',[]):
            if route=='DATACITE_OUTGOING':
                rel=h['relation'];target=h['identifier'];typ=h.get('resource_type');cat='VERSION' if rel in VERSION else 'CONTEXT' if rel in CONTEXT else 'PUBLICATION_LEAD' if rel in PUBLICATION and typ not in ('Dataset','Software') and h['scheme']=='DOI' and doi_norm(target) else 'UNCLASSIFIED'
                edges.append(dict(dataset=d,relation=rel,target=target,kind=cat,source=i))
                if cat=='PUBLICATION_LEAD':ref(d,{'doi':target},i)
            else:ref(d,h,i)
    # Only explicit same-record DOI/PMCID mappings. Never merge based on title similarity.
    crosswalk=collections.defaultdict(set)
    for records in refs.values():
        for r in records:
            if r['doi'] and r['pmcid']:crosswalk[r['pmcid']].add(r['doi'])
    out={}
    for (dataset,key),records in refs.items():
        k=next(iter(crosswalk[key])) if key.startswith('PMC') and len(crosswalk[key])==1 else key
        out.setdefault((dataset,k),[]).extend(records)
    publications=[dict(dataset=d,identity=k,evidence=rs,role='UNVERIFIED_PUBLICATION_LEAD') for (d,k),rs in sorted(out.items())]
    unresolved=[x for x in coverage if x['source']=='Europe PMC' and x['status'] not in ('COMPLETE_WITHIN_QUERY','REUSE_PRIOR_QUERY')]
    tasks=[]
    def task(kind,target,source):
        tasks.append(dict(id=digest([expected['snapshot'],kind,target]),kind=kind,target=target,source=source,status='PENDING'))
    for p in publications:task('REVIEW_PUBLICATION_CONTEXT',[p['dataset'],p['identity']],[r['source'] for r in p['evidence']])
    for d,m in sorted(work.items()):
        if m['status']=='KNOWN_CONCEPT_ALIAS':continue
        if m['files']:task('REVIEW_EXACT_RELEASE_MANIFEST_AND_PERMISSIONS',m['release'] or d,[m['source']])
        else:task('VERIFY_REPOSITORY_ACCESS_AND_MANIFEST',d,[m['source']])
    for m in expected['manual_review']:task('REVIEW_MULTIPLE_IDENTIFIER_TASK',m['task_id'],[])
    for a in expected['newly_resolved_aliases']:task('SEARCH_EXACT_NEW_RELEASE',a['release'],[a['source_unit']])
    return dict(campaign=v8['campaign'],snapshot=expected['snapshot'],v9_hash=digest(v9),coverage=coverage,original_unresolved=unresolved,aliases=aliases,repository_observations=work,relations=edges,publication_leads=publications,tasks=tasks,competition_clearance='NOT_CLEARED',qualification='NOT_ASSESSED',limitations='Declared relations are not verified reuse. No version expansion, downloads, authorization, or gate changes. Original coverage remains unresolved.')

def persist(path,report):
    with contextlib.closing(sqlite3.connect(path,timeout=15)) as c:
        with c:
            c.execute('CREATE TABLE IF NOT EXISTS snapshots(id TEXT PRIMARY KEY, payload TEXT NOT NULL)')
            c.execute('CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, payload TEXT NOT NULL)')
            sid=digest([report['snapshot'],report['v9_hash']]);p=canonical(report)
            old=c.execute('SELECT payload FROM snapshots WHERE id=?',(sid,)).fetchone()
            if old and old[0]!=p:raise ValueError('conflicting snapshot')
            c.execute('INSERT OR IGNORE INTO snapshots VALUES(?,?)',(sid,p));n=0
            for t in report['tasks']:
                q=canonical(t);old=c.execute('SELECT payload FROM tasks WHERE id=?',(t['id'],)).fetchone()
                if old and old[0]!=q:raise ValueError('conflicting task')
                n+=c.execute('INSERT OR IGNORE INTO tasks VALUES(?,?)',(t['id'],q)).rowcount
            return n

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--v8',required=True);p.add_argument('--v9',required=True);p.add_argument('--output',required=True);p.add_argument('--db',required=True);a=p.parse_args()
    out=Path(a.output)
    if out.exists():p.error('output exists')
    def load(path):
        p=Path(path)
        if p.stat().st_size>20*1024*1024:raise ValueError('file too large')
        return json.loads(p.read_text())
    r=merge(load(a.v8),load(a.v9));n=persist(a.db,r)
    with out.open('x') as f:json.dump(r,f,indent=2,ensure_ascii=False)
    print('Publication leads:',len(r['publication_leads']),'relations:',len(r['relations']),'pending tasks:',len(r['tasks']),'new tasks:',n)
if __name__=='__main__':main()
