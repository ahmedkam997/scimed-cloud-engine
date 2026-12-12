"""V8: restart-safe, bounded, read-only evidence transport. Never promotes gates."""
import argparse, collections, concurrent.futures, contextlib, fcntl, json, re, sqlite3, subprocess, sys, threading, time
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit, urljoin
from urllib.request import Request, build_opener
from urllib.error import HTTPError
from candidate_workbench import digest, canonical, db as base_db
from discovery_quality import doi_norm
from evidence_executor import repository, timestamp, err, NoRedirect

EPMC='https://www.ebi.ac.uk/europepmc/webservices/rest/search'
HOSTS={'zenodo.org','datadryad.org','dataverse.harvard.edu','www.ebi.ac.uk','api.datacite.org'}
MAX_BYTES=8*1024*1024

@contextlib.contextmanager
def db(path):
    c=None
    try:
        with base_db(path) as c:yield c
    finally:
        if c is not None:c.close()

def safe_url(url):
    p=urlsplit(url)
    if p.scheme!='https' or p.hostname not in HOSTS or p.username or p.password or p.port not in (None,443) or p.fragment:raise ValueError('unapproved URL')
    if p.hostname=='zenodo.org' and not re.fullmatch(r'/api/records/\d+',p.path):raise ValueError('unapproved Zenodo path')
    return p

def raw_fetch(url):
    safe_url(url); opener=build_opener(NoRedirect()); original=url; chain=[]
    for _ in range(3):
        try:
            with opener.open(Request(url,headers={'Accept':'application/json','User-Agent':'SciMedOriginalScout/0.8'}),timeout=8) as r:
                b=r.read(MAX_BYTES+1)
                if len(b)>MAX_BYTES:raise ValueError('response size limit')
                return {'payload':json.loads(b),'url':url,'redirects':chain}
        except HTTPError as e:
            if e.code not in (301,302,303,307,308) or urlsplit(original).hostname!='zenodo.org':raise
            dest=urljoin(url,e.headers.get('Location','')); p=safe_url(dest)
            if p.hostname!='zenodo.org' or p.query or dest==url or dest in chain:raise ValueError('unsafe redirect')
            chain.append(dest);url=dest
    raise ValueError('redirect limit')

class TransportError(Exception):pass

def bounded_fetch(url,deadline=20):
    """Kill a stalled child even when DNS or a slowly streaming response exceeds socket timeout."""
    safe_url(url)
    try:
        p=subprocess.run([sys.executable,str(Path(__file__).resolve()),'--http-child',url],capture_output=True,text=True,timeout=deadline,check=False)
    except subprocess.TimeoutExpired:raise TimeoutError('total HTTP process deadline exceeded')
    if p.returncode:raise TransportError(p.stderr[-400:] or 'HTTP child failed')
    result=json.loads(p.stdout)
    if not result['ok']:raise TransportError(canonical(result['error']))
    return result['data']

def child(url):
    try:r={'ok':True,'data':raw_fetch(url)}
    except Exception as e:r={'ok':False,'error':err(e)}
    print(canonical(r))

def queries(doi):
    phrase='"'+doi.replace('\\','\\\\').replace('"','\\"')+'"'
    return [phrase,'ACCESSION_ID:'+phrase+' AND ACCESSION_TYPE:doi']

def plan(path,campaign):
    units={}; prior_repo={}; prior_search={}; aliases={}; origins=[]
    with db(path) as c:
        tables={x[0] for x in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'wb_evidence_attempts' in tables:
            rows=c.execute("SELECT a.*,t.action FROM wb_evidence_attempts a JOIN wb_tasks t ON a.task_id=t.id JOIN wb_leads l ON t.lead_id=l.id WHERE l.campaign=? AND a.attempt='V7_FIRST'",(campaign,)).fetchall()
            for a in rows:
                if not a['result'] or a['state']!='RECORDED':continue
                r=json.loads(a['result'])
                if r['task_id']!=a['task_id'] or r['attempt_id']!=a['id']:raise ValueError('prior identity mismatch')
                for x in r['reports']:
                    d=doi_norm(x['doi']); ref={'attempt_id':a['id'],'checked_at':x.get('checked_at'),'report':x}
                    if d is None:raise ValueError('invalid prior DOI')
                    if a['action']=='CHECK_ACCESS':
                        prior_repo[d]=ref
                        if x['status']=='METADATA_OBSERVED' and (concept:=doi_norm(x.get('concept_doi'))) and concept!=d:
                            aliases.setdefault(concept,[]).append({'doi':d,'reference':a['id']})
                    elif a['action']=='CHECK_COMPETITION':
                        for route in x['routes']:
                            if route['query'] not in queries(d):raise ValueError('unexpected prior query')
                            prior_search[(d,route['query'])]={'attempt_id':a['id'],'checked_at':x.get('checked_at'),'route':route,'hits':[h for h in x['hits'] if route['query'] in h['matched_queries']]}
        rows=c.execute("SELECT t.* FROM wb_tasks t JOIN wb_leads l ON l.id=t.lead_id WHERE l.campaign=? AND t.phase='DISCOVERY' AND t.state='PENDING' AND t.action IN ('CHECK_ACCESS','CHECK_COMPETITION') ORDER BY l.family_id,t.action,t.id",(campaign,)).fetchall()
        for t in rows:
            obs=c.execute('SELECT payload FROM wb_observations WHERE lead_id=? AND payload_hash=?',(t['lead_id'],t['evidence'])).fetchone()
            if not obs:raise ValueError('missing observation')
            ds=sorted({d for item in json.loads(obs['payload'])['members'] for r in item.get('records',[]) if (d:=doi_norm(r.get('doi')))})
            if not ds:origins.append({'task_id':t['id'],'status':'NO_SINGLE_DOI_REVIEW_REQUIRED'})
            for d in ds:
                for q in ([None] if t['action']=='CHECK_ACCESS' else queries(d)):
                    k=digest([campaign,d,q,'V8']);u=units.setdefault(k,dict(id=k,doi=d,query=q,action=t['action'],task_ids=[]));u['task_ids'].append(t['id'])
    for u in units.values():
        d,q=u['doi'],u['query'];u['disposition']='NETWORK';u['prior']=prior_repo.get(d) if q is None else prior_search.get((d,q))
        if q is not None:
            u['host']='www.ebi.ac.uk'
            if u['prior'] and u['prior']['route']['status']=='COMPLETE_WITHIN_QUERY':u['disposition']='REUSE_PRIOR_QUERY'
        else:
            old=(u['prior'] or {}).get('report',{});code=old.get('error',{}).get('code')
            if old.get('status')=='METADATA_OBSERVED':u['disposition']='REUSE_PRIOR_METADATA'
            elif d in aliases and code==302:u['disposition']='KNOWN_CONCEPT_ALIAS';u['related_versions']=aliases[d]
            if d.startswith('10.5281/zenodo.'):u['host']='zenodo.org'
            elif d.startswith('10.5061/dryad.'):u['host']='datadryad.org'
            elif d.startswith('10.7910/dvn/') and code!=404:u['host']='dataverse.harvard.edu'
            else:u['host']='api.datacite.org'
    return list(units.values()),origins

def execute_unit(u,get=bounded_fetch):
    d,q=u['doi'],u['query'];start=time.monotonic();r={'checked_at':timestamp(),'scientific_readiness':'NOT_ASSESSED'}
    try:
        if q is not None:
            url=EPMC+'?'+urlencode(dict(query=q,format='json',resultType='lite',pageSize=10,cursorMark='*'));x=get(url);p=x['payload'];rows=p['resultList']['result'];total=p['hitCount']
            if type(total)!=int or total<0 or not isinstance(rows,list) or len(rows)>10 or len(rows)>total or (not rows and total):raise ValueError('invalid query count')
            hits=[];seen=set()
            for h in rows:
                key=(h['source'],h['id'])
                if not all(isinstance(v,str) and v.strip() for v in (*key,h['title'])) or key in seen:raise ValueError('invalid/duplicate article')
                seen.add(key);hits.append({k:h.get(k) for k in ('source','id','title','doi','pmcid')})
            r.update(status='COMPLETE_WITHIN_QUERY' if len(rows)==total else 'PARTIAL',reported_total=total,observed=len(rows),hits=hits,url=url,query=q,competition_clearance='NOT_CLEARED')
        elif u['host']=='api.datacite.org':
            url='https://api.datacite.org/dois/'+quote(d,safe='/');x=get(url);a=x['payload']['data']['attributes']
            if doi_norm(a['doi'])!=d:raise ValueError('registry DOI mismatch')
            r.update(status='REGISTRY_METADATA_ONLY',url=url,doi=d,resource_type=a.get('types'),landing_page=a.get('url'),publisher=a.get('publisher'),rights_metadata=a.get('rightsList'),reuse_permission='UNKNOWN',download_authorized=False)
        elif u['host']=='zenodo.org':
            url='https://zenodo.org/api/records/'+d.rsplit('.',1)[-1];x=get(url);p=x['payload'];actual=doi_norm(p.get('doi') or p['metadata'].get('doi'));concept=doi_norm(p.get('conceptdoi'))
            if not actual or (actual!=d and concept!=d):raise ValueError('redirected identity mismatch')
            if not re.fullmatch(r'10\.5281/zenodo\.\d+',actual) or x['url']!='https://zenodo.org/api/records/'+actual.rsplit('.',1)[-1]:raise ValueError('release URL mismatch')
            v=repository(actual,lambda _:p);r.update(v,requested_doi=d,redirects=x.get('redirects',[]),concept_resolution=actual!=d)
        else:
            r.update(repository(d,lambda url:get(url)['payload']))
    except Exception as e:r.update(status='ACCESS_OR_PARSE_FAILED',error=err(e))
    r['elapsed_seconds']=round(time.monotonic()-start,3);return r

@contextlib.contextmanager
def lock(path):
    # OS releases the lock if the process is killed. No destructive stale-claim reset.
    with open(str(path)+'.v8.lock','a') as f:
        try:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise RuntimeError('Another V8 process holds this database lock')
        yield

def run(path,campaign,limit=30,workers=3,per_host=2,get=bounded_fetch,progress=print):
    if not 1<=limit<=60 or not 1<=workers<=4 or not 1<=per_host<=2:raise ValueError('invalid budget')
    with lock(path):
        units,manual=plan(path,campaign)
        with db(path) as c:
            c.execute('CREATE TABLE IF NOT EXISTS wb_v8_units(id TEXT PRIMARY KEY,campaign TEXT NOT NULL,request TEXT NOT NULL,result TEXT NOT NULL)')
            saved={r['id']:json.loads(r['result']) for r in c.execute('SELECT id,result FROM wb_v8_units WHERE campaign=?',(campaign,))}
        def store(u,r):
            with db(path) as c:c.execute('INSERT INTO wb_v8_units VALUES (?,?,?,?)',(u['id'],campaign,canonical(u),canonical(r)))
            saved[u['id']]=r
        pending=[]; reused=0
        for u in units:
            if u['id'] in saved:continue
            if u['disposition']=='NETWORK':pending.append(u)
            else:
                store(u,{'status':u['disposition'],'prior':u['prior'],'related_versions':u.get('related_versions',[]),'scientific_readiness':'NOT_ASSESSED'});reused+=1
        # Submit round-robin by host, so a busy EPMC queue does not starve other repositories.
        byhost=collections.defaultdict(collections.deque)
        for u in pending:byhost[u['host']].append(u)
        ordered=[]
        while any(byhost.values()):
            for queue in byhost.values():
                if queue:ordered.append(queue.popleft())
        selected=ordered[:limit];sems={host:threading.BoundedSemaphore(per_host) for host in HOSTS}
        def work(u):
            with sems[u['host']]:return execute_unit(u,get)
        progress(f'V8: {len(units)} units; {len(saved)} previously saved/reused; {len(selected)} network jobs; {len(pending)-len(selected)} deferred')
        ex=concurrent.futures.ThreadPoolExecutor(max_workers=workers)
        futures={}
        try:
            futures={ex.submit(work,u):u for u in selected}
            for i,f in enumerate(concurrent.futures.as_completed(futures),1):
                u=futures[f];r=f.result();store(u,r);progress(f'[{i}/{len(selected)}] {u["host"]} {u["doi"]} {r["status"]} ({r["elapsed_seconds"]:.1f}s)')
        finally:
            ex.shutdown(wait=True,cancel_futures=True)
        return {'campaign':campaign,'planned_units':len(units),'new_network_units':len(selected),'new_reused_units':reused,'saved_units':sum(u['id'] in saved for u in units),'manual_review':manual,'results':[dict(unit=u,result=saved.get(u['id'],{'status':'DEFERRED'})) for u in units],'qualification':'NOT_ASSESSED','competition_clearance':'NOT_CLEARED'}

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--db',required=True);p.add_argument('--campaign',required=True);p.add_argument('--output',required=True);p.add_argument('--limit',type=int,default=30);p.add_argument('--workers',type=int,default=3);p.add_argument('--per-host',type=int,default=2);a=p.parse_args()
    if Path(a.output).exists():p.error('output already exists')
    r=run(a.db,a.campaign,a.limit,a.workers,a.per_host,progress=lambda s:print(s,flush=True))
    with open(a.output,'x',encoding='utf-8') as f:json.dump(r,f,ensure_ascii=False,indent=2)
    print('Report:',a.output,flush=True)
if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--http-child':child(sys.argv[2])
    else:main()
