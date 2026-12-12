"""V9 bounded supplementary competition discovery from a saved V8 snapshot.
Does not replace failed coverage, verify reuse, or promote scientific gates.
"""
import argparse, collections, concurrent.futures, contextlib, datetime, fcntl, hashlib, json, re, sqlite3, subprocess, sys, time
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError

ROUTES=('PMC_TEXT','CROSSREF_RELATIONS','DATACITE_OUTGOING')
MAX_BYTES=4*1024*1024

def canonical(x):return json.dumps(x,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False)
def digest(x):return hashlib.sha256(canonical(x).encode()).hexdigest()
def stamp():return datetime.datetime.now(datetime.timezone.utc).isoformat()
def doi_norm(s):
    if not isinstance(s,str):return None
    s=re.sub(r'^https?://(?:dx\.)?doi\.org/','',s.strip(),flags=re.I).lower()
    return s if re.fullmatch(r'10\.\d{4,9}/[a-z0-9._;()/:+\-]{1,400}',s) else None

def plan(report):
    if report.get('qualification')!='NOT_ASSESSED' or report.get('competition_clearance')!='NOT_CLEARED':raise ValueError('unexpected qualification')
    rows=report['results']; campaign=report['campaign']
    if not isinstance(campaign,str) or not campaign or not isinstance(rows,list) or len(rows)>2000 or len(rows)!=report['planned_units']:raise ValueError('invalid report')
    seen=set(); failed=collections.defaultdict(list); unresolved=[]; new_aliases=[]; complete=0
    for row in rows:
        u,r=row['unit'],row['result']; uid=u['id'];d=doi_norm(u['doi'])
        if not d or not isinstance(uid,str) or not re.fullmatch(r'[a-f0-9]{64}',uid) or uid in seen:raise ValueError('invalid or duplicate unit identity')
        if uid!=digest([campaign,d,u['query'],'V8']):raise ValueError('V8 unit fingerprint mismatch')
        seen.add(uid)
        if u['action']=='CHECK_COMPETITION':
            if r['status'] in ('COMPLETE_WITHIN_QUERY','REUSE_PRIOR_QUERY'):complete+=1
            elif r['status'] in ('ACCESS_OR_PARSE_FAILED','PARTIAL','DEFERRED'):failed[d].append(uid)
            else:unresolved.append({'id':uid,'status':r['status']})
        elif u['action']=='CHECK_ACCESS' and r.get('concept_resolution'):
            actual=doi_norm(r.get('release_identity'))
            if actual and actual!=d:new_aliases.append({'concept':d,'release':actual,'source_unit':uid})
    snap=digest(report)
    jobs=[dict(id=digest([snap,d,route]),doi=d,route=route,original_units=sorted(ids)) for d,ids in sorted(failed.items()) for route in ROUTES]
    return dict(campaign=campaign,snapshot=snap,failed_original_units=sum(map(len,failed.values())),failed_dois=len(failed),complete_original_queries=complete,other_unresolved=unresolved,newly_resolved_aliases=new_aliases,manual_review=report.get('manual_review',[]),jobs=jobs)

def endpoint(job):
    d=doi_norm(job['doi']);route=job['route']
    if not d:raise ValueError('invalid DOI')
    if route=='PMC_TEXT':return 'https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?'+urlencode({'db':'pmc','term':'"'+d+'"','retmode':'json','retmax':20,'tool':'SciMedOriginalScout'})
    if route=='CROSSREF_RELATIONS':return 'https://api.crossref.org/works?'+urlencode({'filter':'relation.object:'+d,'rows':20})
    if route=='DATACITE_OUTGOING':return 'https://api.datacite.org/dois/'+quote(d,safe='/')
    raise ValueError('unknown route')

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

def raw(job):
    url=endpoint(job)
    with build_opener(NoRedirect()).open(Request(url,headers={'Accept':'application/json','User-Agent':'SciMedOriginalScout/0.9'}),timeout=8) as f:
        b=f.read(MAX_BYTES+1)
        if len(b)>MAX_BYTES:raise ValueError('response size limit')
        return json.loads(b)

def child(job):
    try:result={'ok':True,'payload':raw(job)}
    except HTTPError as e:result={'ok':False,'error':{'kind':'HTTP_ERROR','code':e.code}}
    except Exception as e:result={'ok':False,'error':{'kind':type(e).__name__,'detail':str(e)[:300]}}
    print(canonical(result))

def transport(job,deadline=20):
    endpoint(job)
    try:p=subprocess.run([sys.executable,str(Path(__file__).resolve()),'--child',canonical(job)],capture_output=True,text=True,timeout=deadline)
    except subprocess.TimeoutExpired:return {'ok':False,'error':{'kind':'TOTAL_DEADLINE'}}
    if p.returncode:return {'ok':False,'error':{'kind':'CHILD_FAILED','detail':p.stderr[-300:]}}
    return json.loads(p.stdout)

def count(v):
    if type(v)==int and v>=0:return v
    if isinstance(v,str) and re.fullmatch(r'\d+',v):return int(v)
    raise ValueError('invalid count')

def evaluate(job,get=transport):
    start=time.monotonic();d=job['doi'];route=job['route'];r=dict(checked_at=stamp(),route=route,doi=d,url=endpoint(job),competition_clearance='NOT_CLEARED',reuse_verified=False,coverage_equivalent_to_epmc=False)
    try:
        envelope=get(job)
        if not envelope['ok']:r.update(status='ACCESS_OR_PARSE_FAILED',error=envelope['error']);return r
        p=envelope['payload'];hits=[]
        if route=='PMC_TEXT':
            if p.get('error') or p.get('ERROR'):raise ValueError('NCBI error')
            q=p['esearchresult'];n=count(q['count']);ids=q['idlist'];translation=q.get('querytranslation')
            if not isinstance(ids,list) or len(ids)>20 or len(ids)>n or any(not isinstance(i,str) or not re.fullmatch(r'\d+',i) for i in ids) or len(set(ids))!=len(ids) or (n>0 and not ids):raise ValueError('invalid PMC result')
            warnings={k:q[k] for k in ('errorlist','warninglist') if q.get(k)}
            hits=[{'pmcid':'PMC'+i,'url':'https://pmc.ncbi.nlm.nih.gov/articles/PMC'+i+'/','evidence_type':'INDEXED_TEXT_LEAD'} for i in ids]
            r.update(status='PARTIAL_OR_QUERY_WARNING' if warnings or len(ids)!=n or not translation else 'COMPLETE_WITHIN_ROUTE',reported_total=n,observed=len(ids),query_translation=translation,warnings=warnings,limitations='Indexed PMC text leads; phrase mapping and full text require review, not equivalent to Europe PMC accession search.')
        elif route=='CROSSREF_RELATIONS':
            if p.get('status')!='ok':raise ValueError('Crossref status')
            m=p['message'];n=count(m['total-results']);rows=m['items']
            if not isinstance(rows,list) or len(rows)>20 or len(rows)>n or (n and not rows):raise ValueError('invalid Crossref result')
            ids=set();unmatched=0
            for x in rows:
                wd=doi_norm(x['DOI']);rel=x.get('relation',{});matches=[]
                if not wd or wd in ids or not isinstance(rel,dict):raise ValueError('invalid work identity')
                ids.add(wd)
                for typ,rr in rel.items():
                    if not isinstance(rr,list):raise ValueError('invalid relations')
                    for z in rr:
                        if str(z.get('id-type','')).lower()=='doi' and doi_norm(z.get('id'))==d:matches.append(typ)
                if not matches:unmatched+=1;continue
                hits.append(dict(doi=wd,title=x.get('title',[]),type=x.get('type'),relations=sorted(set(matches)),evidence_type='DECLARED_METADATA_RELATION'))
            r.update(status='COMPLETE_WITHIN_ROUTE' if len(rows)==n and not unmatched else 'PARTIAL_OR_UNVERIFIED_RELATIONS',reported_total=n,observed=len(rows),unmatched=unmatched,limitations='Only deposited relations; missing links do not imply novelty. Relationship type is not proof of dataset reuse.')
        else:
            a=p['data']['attributes']
            if doi_norm(a['doi'])!=d:raise ValueError('DataCite identity mismatch')
            rel=a.get('relatedIdentifiers')
            if not isinstance(rel,list) or len(rel)>5000:raise ValueError('missing/invalid related identifiers')
            for z in rel:
                typ=z.get('relationType');identifier=z.get('relatedIdentifier');scheme=z.get('relatedIdentifierType')
                if not all(isinstance(v,str) and v.strip() for v in (typ,identifier,scheme)):raise ValueError('invalid relation')
                hits.append(dict(relation=typ,identifier=identifier,scheme=scheme,resource_type=z.get('resourceTypeGeneral'),evidence_type='DEPOSITED_OUTGOING_RELATION'))
            r.update(status='METADATA_RELATIONS_OBSERVED',observed=len(rel),limitations='Outgoing relations only. May contain versions, articles, software or other data; no reuse or completeness certification.')
        r['hits']=hits
    except Exception as e:r.update(status='ACCESS_OR_PARSE_FAILED',error={'kind':type(e).__name__,'detail':str(e)[:300]})
    finally:r['elapsed_seconds']=round(time.monotonic()-start,3)
    return r

@contextlib.contextmanager
def connect(path):
    with contextlib.closing(sqlite3.connect(path,timeout=15)) as c:
        with c:yield c

def run(report,path,get=transport,progress=print,limit=24,spacing=.5):
    if not 1<=limit<=60 or spacing<0:raise ValueError('invalid budget')
    p=plan(report);jobs=p.pop('jobs');path=Path(path)
    with open(str(path)+'.lock','a') as lf:
        fcntl.flock(lf,fcntl.LOCK_EX|fcntl.LOCK_NB)
        with connect(path) as c:
            c.execute('CREATE TABLE IF NOT EXISTS v9_results(id TEXT PRIMARY KEY,snapshot TEXT NOT NULL,job TEXT NOT NULL,result TEXT NOT NULL)')
            saved={i:json.loads(v) for i,v in c.execute('SELECT id,result FROM v9_results WHERE snapshot=?',(p['snapshot'],))}
        pending=[j for j in jobs if j['id'] not in saved][:limit]
        # one worker per source, each paced; stop that source on 429 rather than repeat.
        byroute={route:collections.deque(j for j in pending if j['route']==route) for route in ROUTES}
        n=0;stopped=set();progress(f'V9: {len(jobs)} planned; {len(saved)} already saved; {len(pending)} new jobs')
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            futures={}
            def submit(route):
                if byroute[route] and route not in stopped:
                    j=byroute[route].popleft();futures[pool.submit(evaluate,j,get)]=j
            for route in ROUTES:submit(route)
            while futures:
                done,_=concurrent.futures.wait(futures,return_when=concurrent.futures.FIRST_COMPLETED)
                for f in done:
                    j=futures.pop(f);r=f.result()
                    with connect(path) as c:c.execute('INSERT INTO v9_results VALUES(?,?,?,?)',(j['id'],p['snapshot'],canonical(j),canonical(r)))
                    saved[j['id']]=r;n+=1;progress(f'[{n}/{len(pending)}] {j["route"]} {j["doi"]} {r["status"]} ({r["elapsed_seconds"]:.1f}s)')
                    if r.get('error',{}).get('code')==429:stopped.add(j['route'])
                    else:
                        if byroute[j['route']]:time.sleep(spacing)
                        submit(j['route'])
        return dict(p,planned_jobs=len(jobs),new_network_jobs=n,saved_jobs=len(saved),rate_limited_routes=sorted(stopped),results=[dict(job=j,result=saved.get(j['id'],{'status':'DEFERRED'})) for j in jobs],original_failed_coverage='UNRESOLVED',competition_clearance='NOT_CLEARED',qualification='NOT_ASSESSED')

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--report',required=True);p.add_argument('--db',required=True);p.add_argument('--output',required=True);p.add_argument('--limit',type=int,default=24);a=p.parse_args();out=Path(a.output);src=Path(a.report)
    if out.exists():p.error('output exists')
    if src.stat().st_size>20*1024*1024:p.error('report too large')
    r=run(json.loads(src.read_text(encoding='utf-8')),a.db,limit=a.limit,progress=lambda x:print(x,flush=True))
    with out.open('x',encoding='utf-8') as f:json.dump(r,f,indent=2,ensure_ascii=False)
    print('Report:',out,flush=True)

if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--child':child(json.loads(sys.argv[2]))
    else:main()
