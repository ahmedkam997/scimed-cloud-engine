"""One bounded original-research campaign: discovery -> evidence -> review.
Checkpoint each source response; no scientific gates or production writes.
"""
import argparse, json, re, subprocess, sys
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from datacite_discovery import discover
from multisource import search, merge
from expanded_discovery_v5 import openaire, article_links
from source_registry import record
from original_runner import freeze, load, workspace_lock, pipeline

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

def safe_endpoint(url):
    p=urlsplit(url)
    if p.scheme!='https' or p.username or p.password or p.port not in (None,443) or p.fragment:raise ValueError('unsafe URL')
    fixed={'api.datacite.org':'/dois','zenodo.org':'/api/records','api.openaire.eu':'/graph/v3/research-products'}
    if p.hostname in fixed and p.path==fixed[p.hostname]:return url
    if p.hostname=='www.ebi.ac.uk' and (p.path=='/europepmc/webservices/rest/search' or re.fullmatch(r'/europepmc/webservices/rest/[A-Z]+/[A-Za-z0-9._-]+/datalinks',p.path)):return url
    raise ValueError('unapproved discovery endpoint')

def child(url):
    with build_opener(NoRedirect()).open(Request(safe_endpoint(url),headers={'Accept':'application/json','User-Agent':'SciMedOriginalScout/0.12'}),timeout=8) as r:
        raw=r.read(8*1024*1024+1)
        if len(raw)>8*1024*1024:raise ValueError('response limit')
        print(json.dumps(json.loads(raw)))

def get(url):
    p=subprocess.run([sys.executable,str(Path(__file__).resolve()),'--http-child',safe_endpoint(url)],capture_output=True,timeout=20,check=True)
    return json.loads(p.stdout)

def campaign(root, terms, name, run_id, *, pages=1,size=10,max_articles=2,live_evidence=True,discovery_get=get,evidence_get=None,competition_get=None,limit_v8=30,limit_v9=24,progress=print):
    if not all(isinstance(s,str) and 0<len(s.strip())<=200 for s in (terms,name,run_id)):raise ValueError('invalid campaign identity')
    if not 1<=pages<=5 or not 1<=size<=50 or not 0<=max_articles<=20:raise ValueError('invalid search budget')
    with workspace_lock(root) as root:
        freeze(root/'campaign-config.json',dict(terms=terms,campaign=name,run_id=run_id,pages=pages,size=size,max_articles=max_articles,live_evidence=live_evidence))
        d=root/'discovery';d.mkdir(exist_ok=True)
        def stage(key,fn):
            p=d/(key+'.json')
            if p.exists():r=load(p);progress('Reused '+key);return r
            r=fn();freeze(p,r);progress(key+': '+r['status']);return r
        rs=[stage('datacite',lambda:discover(terms,max_pages=pages,page_size=size,transport=discovery_get)),stage('zenodo',lambda:search('Zenodo',terms,pages,size,get=discovery_get)),stage('europepmc',lambda:search('Europe PMC',terms,pages,size,get=discovery_get)),stage('openaire',lambda:openaire(terms,pages,size,get=discovery_get))]
        articles=rs[2]['leads'];children=[]
        for i,a in enumerate(articles[:max_articles]):
            src,rid=a['record_id'].split('/',1)
            children.append(stage('article-links-'+str(i),lambda src=src,rid=rid:article_links(src,rid,get=discovery_get)))
        status=('COMPLETE' if len(children)==len(articles) and rs[2]['status']=='COMPLETE' and all(c['status']=='COMPLETE' for c in children) else 'ACCESS_FAILED' if children and all(c['status']=='ACCESS_FAILED' for c in children) else 'PARTIAL') if children else 'NOT_ATTEMPTED'
        rs.append(dict(source='Europe PMC datalinks',status=status,leads=[l for c in children for l in c['leads']],logs=[l for c in children for l in c['logs']]))
        report=dict(query=terms,campaign=name,run_id=run_id,reports=rs,**merge(rs))
        freeze(root/'discovery-report.json',report)
        record(root/'registry.sqlite',name,run_id,rs)
        opts=dict(live=live_evidence,limit_v8=limit_v8,limit_v9=limit_v9,progress=progress)
        if evidence_get is not None:opts['get_v8']=evidence_get
        if competition_get is not None:opts['get_v9']=competition_get
        return pipeline(root/'evidence',report,**opts)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--workspace',required=True);p.add_argument('--terms',required=True);p.add_argument('--campaign',required=True);p.add_argument('--run-id',required=True);p.add_argument('--pages',type=int,default=1);p.add_argument('--size',type=int,default=10);p.add_argument('--max-articles',type=int,default=2);p.add_argument('--limit-v8',type=int,default=30);p.add_argument('--limit-v9',type=int,default=24);p.add_argument('--prepare-only',action='store_true');a=p.parse_args()
    print(json.dumps(campaign(a.workspace,a.terms,a.campaign,a.run_id,pages=a.pages,size=a.size,max_articles=a.max_articles,live_evidence=not a.prepare_only,limit_v8=a.limit_v8,limit_v9=a.limit_v9,progress=lambda s:print(s,flush=True)),indent=2))
if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--http-child':child(sys.argv[2])
    else:main()
