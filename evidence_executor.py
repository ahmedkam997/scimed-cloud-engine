"""V7 bounded, read-only metadata and competition evidence executor.
Records observations and attempts, not gate decisions or download authorization.
"""
import argparse,json,re,sqlite3
from urllib.parse import quote,urlencode,urlsplit
from urllib.request import Request,build_opener,HTTPRedirectHandler
from urllib.error import HTTPError,URLError
from pathlib import Path
from datetime import datetime,timezone
from candidate_workbench import db,digest,canonical,note
from discovery_quality import doi_norm

ENDPOINTS={'zenodo.org','datadryad.org','dataverse.harvard.edu','www.ebi.ac.uk'}
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

def fetch(url):
    p=urlsplit(url)
    if p.scheme!='https' or p.hostname not in ENDPOINTS or p.username or p.password or p.port not in (None,443):raise ValueError('unapproved endpoint')
    with build_opener(NoRedirect()).open(Request(url,headers={'Accept':'application/json','User-Agent':'SciMedOriginalScout/0.7'}),timeout=12) as r:
        b=r.read(8*1024*1024+1)
        if len(b)>8*1024*1024:raise ValueError('response limit')
        return json.loads(b)

def timestamp():return datetime.now(timezone.utc).isoformat()
def nonempty(x):return isinstance(x,str) and bool(x.strip())
def err(e):
    if isinstance(e,HTTPError):return {'kind':'HTTP_ERROR','code':e.code}
    if isinstance(e,URLError):return {'kind':'NETWORK_ERROR','detail':str(e.reason)[:200]}
    return {'kind':type(e).__name__,'detail':str(e)[:200]}

def repository(doi,get=fetch):
    d=doi_norm(doi)
    if not d:raise ValueError('invalid DOI')
    base={'doi':d,'checked_at':timestamp(),'scientific_readiness':'NOT_ASSESSED','reuse_permission':'UNKNOWN','download_authorized':False}
    try:
        if re.fullmatch(r'10\.5281/zenodo\.\d+',d):
            rid=d.split('.')[-1];url='https://zenodo.org/api/records/'+rid
            p=get(url);m=p['metadata']
            if doi_norm(p.get('doi') or m.get('doi'))!=d or str(p['id'])!=rid or m['resource_type']['type']!='dataset':raise ValueError('record identity or type mismatch')
            files=p.get('files',[])
            if not isinstance(files,list) or len(files)>1000:raise ValueError('invalid file list')
            out=[]
            for f in files:
                if not nonempty(f.get('key')) or type(f.get('size'))!=int or f['size']<0:raise ValueError('invalid file metadata')
                out.append({'name':f['key'],'bytes':f['size'],'checksum_metadata':f.get('checksum'),'link_metadata':f.get('links',{}).get('self')})
            if len({f['name'] for f in out})!=len(out):raise ValueError('duplicate file name')
            return dict(base,source_url=url,status='METADATA_OBSERVED',release_identity=d,concept_doi=p.get('conceptdoi'),version_metadata=m.get('version'),title=m.get('title'),rights_metadata=m.get('license'),access_metadata=m.get('access_right'),files=out,manifest_complete='UNVERIFIED',limitations='Repository claims only; confirm exact version, all required files, legal and ethical reuse, and actual bytes.')
        if d.startswith('10.5061/dryad.'):
            url='https://datadryad.org/api/v2/datasets/'+quote('doi:'+d,safe='')
            p=get(url)
            ident=p.get('identifier','');ident=ident[4:] if isinstance(ident,str) and ident.lower().startswith('doi:') else ident
            if doi_norm(ident)!=d:raise ValueError('dataset identity mismatch')
            return dict(base,source_url=url,status='METADATA_OBSERVED',title=p.get('title'),rights_metadata=p.get('license'),version_metadata=p.get('versionNumber'),files=[],manifest_complete='UNVERIFIED',versions_endpoint=url+'/versions',limitations='Dataset DOI may resolve to latest version; exact version manifest and rights still need verification.')
        if d.startswith('10.7910/dvn/'):
            url='https://dataverse.harvard.edu/api/datasets/:persistentId/versions/:latest-published?'+urlencode({'persistentId':'doi:'+d})
            p=get(url);v=p['data']
            ident=v.get('datasetPersistentId','');ident=ident[4:] if isinstance(ident,str) and ident.lower().startswith('doi:') else ident
            if p.get('status')!='OK' or doi_norm(ident)!=d or v.get('versionState')!='RELEASED':raise ValueError('identity or release state mismatch')
            fs=v['files'];out=[]
            if not isinstance(fs,list) or len(fs)>1000:raise ValueError('file budget')
            for f in fs:
                q=f['dataFile'];name=f['label'];size=q['filesize']
                if not nonempty(name) or type(size)!=int or size<0:raise ValueError('invalid file metadata')
                out.append(dict(name=name,bytes=size,id=q['id'],restricted=f.get('restricted'),checksum_metadata=q.get('checksum')))
            return dict(base,source_url=url,status='METADATA_OBSERVED',version_metadata=[v['versionNumber'],v['versionMinorNumber']],rights_metadata=v.get('license'),files=out,manifest_complete='UNVERIFIED',limitations='Latest published version observed, file restrictions and terms must be assessed individually.')
        return dict(base,status='UNSUPPORTED_REPOSITORY',limitations='No reviewed adapter; require official repository evidence.')
    except Exception as e:return dict(base,status='ACCESS_OR_PARSE_FAILED',source_url=url,error=err(e))

def competition(doi,get=fetch,pages=2,size=25):
    d=doi_norm(doi)
    if not d or not 1<=pages<=3 or not 1<=size<=50:raise ValueError('invalid search')
    # The DOI is used as literal text and as a data accession, not as article DOI.
    phrase='"'+d.replace('\\','\\\\').replace('"','\\"')+'"'
    queries=[phrase, 'ACCESSION_ID:'+phrase+' AND ACCESSION_TYPE:doi']
    routes=[]; hits={}
    for query in queries:
        cursor='*';seen=set();status='PARTIAL';logs=[];total=None;observed=0;route_ids=set()
        for i in range(pages):
            url='https://www.ebi.ac.uk/europepmc/webservices/rest/search?'+urlencode(dict(query=query,format='json',resultType='core',pageSize=size,cursorMark=cursor))
            try:
                p=get(url);records=p['resultList']['result'];n=p['hitCount']
                if type(n)!=int or n<0 or not isinstance(records,list) or len(records)>size or (total is not None and total!=n):raise ValueError('inconsistent result')
                total=n;observed+=len(records)
                if observed>total or (not records and observed<total):raise ValueError('count mismatch')
                for r in records:
                    src=r['source'];rid=r['id'];title=r['title']
                    if not all(nonempty(x) for x in (src,rid,title)):raise ValueError('missing article identity')
                    key=src+'/'+rid
                    if key in route_ids:raise ValueError('duplicate article across route pages')
                    route_ids.add(key)
                    h=hits.setdefault(key,dict(id=rid,source=src,title=title,doi=r.get('doi'),pmcid=r.get('pmcid'),matched_queries=[]))
                    if query not in h['matched_queries']:h['matched_queries'].append(query)
                logs.append(dict(url=url,records=len(records),status='OK'))
                if observed==total:status='COMPLETE_WITHIN_QUERY';break
                nxt=p.get('nextCursorMark')
                if not nonempty(nxt) or nxt==cursor or nxt in seen:raise ValueError('cursor stalled')
                seen.add(cursor);cursor=nxt
            except Exception as e:
                logs.append(dict(url=url,status='FAILED',error=err(e)));status='PARTIAL' if observed else 'ACCESS_OR_PARSE_FAILED';break
        routes.append(dict(query=query,status=status,reported_total=total,observed=observed,logs=logs))
    return dict(doi=d,checked_at=timestamp(),status='SEARCH_EXECUTED' if all(r['status']=='COMPLETE_WITHIN_QUERY' for r in routes) else 'PARTIAL_OR_BLOCKED',routes=routes,hits=list(hits.values()),qualification='UNASSESSED',competition_clearance='NOT_CLEARED',limitations='Indexed leads only; verify full text and actual reuse, family aliases, closest question-specific competitors and other sources.')

def execute(path,campaign,limit=4,get=fetch,attempt='V7_FIRST',reason='Initial bounded evidence run'):
    if not 1<=limit<=20 or not nonempty(attempt) or not nonempty(reason):raise ValueError('invalid run budget')
    # One process claims a task/attempt before external reads; ambiguous interruptions remain claimed for review.
    results=[]
    for _ in range(limit):
        with db(path) as c:
            c.execute('CREATE TABLE IF NOT EXISTS wb_evidence_attempts (id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES wb_tasks(id), attempt TEXT NOT NULL, reason TEXT NOT NULL, state TEXT NOT NULL, result TEXT, UNIQUE(task_id,attempt))')
            rows=c.execute("SELECT t.*,l.campaign FROM wb_tasks t JOIN wb_leads l ON l.id=t.lead_id WHERE l.campaign=? AND t.phase='DISCOVERY' AND t.state='PENDING' AND t.action IN ('CHECK_ACCESS','CHECK_COMPETITION') AND NOT EXISTS (SELECT 1 FROM wb_evidence_attempts a WHERE a.task_id=t.id AND a.attempt=?) ORDER BY l.family_id,t.action,t.id",(campaign,attempt)).fetchall()
            selected=None
            for t in rows:
                obs=c.execute('SELECT payload FROM wb_observations WHERE lead_id=? AND payload_hash=?',(t['lead_id'],t['evidence'])).fetchone()
                if not obs:continue
                ds=sorted({d for item in json.loads(obs['payload'])['members'] for r in item.get('records',[]) if (d:=doi_norm(r.get('doi')))})
                if not ds:continue
                selected=(dict(t),ds);break
            if not selected:break
            t,ds=selected;aid=digest([t['id'],attempt]);c.execute('INSERT INTO wb_evidence_attempts VALUES (?,?,?,?,?,NULL)',(aid,t['id'],attempt,reason,'CLAIMED'))
        # bounded DOI sample; do not silently replace multiple release identifiers with one.
        reports=[(repository(d,get) if t['action']=='CHECK_ACCESS' else competition(d,get,pages=1,size=10)) for d in ds[:2]]
        result=dict(attempt_id=aid,task_id=t['id'],lead_id=t['lead_id'],action=t['action'],sampled_dois=ds[:2],unexamined_dois=ds[2:],reports=reports,scientific_status='UNASSESSED')
        with db(path) as c:
            c.execute("UPDATE wb_evidence_attempts SET state='RECORDED',result=? WHERE id=? AND state='CLAIMED'",(canonical(result),aid))
        results.append(result)
    return dict(campaign=campaign,attempt=attempt,attempts_recorded=len(results),results=results,qualification='NOT_ASSESSED',limitations='Tasks remain pending until evidence is independently reviewed; no raw data download, queue writes or gate passes.')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--db',required=True);p.add_argument('--campaign',required=True);p.add_argument('--output',required=True);p.add_argument('--limit',type=int,default=4);p.add_argument('--attempt',default='V7_FIRST');p.add_argument('--reason',default='Initial bounded evidence run');a=p.parse_args()
    if Path(a.output).exists():p.error('output exists')
    result=execute(a.db,a.campaign,a.limit,attempt=a.attempt,reason=a.reason)
    with open(a.output,'x',encoding='utf-8') as f:json.dump(result,f,indent=2,ensure_ascii=False)
    print('Evidence attempts:',result['attempts_recorded'])
