"""Unified bounded discovery runner; registry is local and durable if DB persists."""
from pathlib import Path
import argparse,json
from datacite_discovery import discover,fetch_json
from multisource import search,merge
from expanded_discovery_v5 import openaire,article_links
from discovery_quality import audit
from source_registry import record

def run(terms,campaign,run_id,db,pages=2,size=25,max_articles=5,get=fetch_json):
    if not 0<=max_articles<=20:raise ValueError('invalid article budget')
    reports=[discover(terms,max_pages=pages,page_size=size,transport=get),search('Zenodo',terms,pages,size,get=get),search('Europe PMC',terms,pages,size,get=get),openaire(terms,pages,size,get=get)]
    article_leads=reports[2]['leads']
    children=[]
    for lead in article_leads[:max_articles]:
        source,rid=lead['record_id'].split('/',1)
        children.append(article_links(source,rid,get=get))
    if children:
        status='COMPLETE' if len(children)==len(article_leads) and reports[2]['status']=='COMPLETE' and all(c['status']=='COMPLETE' for c in children) else ('ACCESS_FAILED' if all(c['status']=='ACCESS_FAILED' for c in children) else 'PARTIAL')
        reports.append({'source':'Europe PMC datalinks','leads':[v for c in children for v in c['leads']],'logs':[v for c in children for v in c['logs']],'status':status})
    else:reports.append({'source':'Europe PMC datalinks','leads':[],'logs':[],'status':'NOT_ATTEMPTED'})
    state=record(db,campaign,run_id,reports)
    raw=dict(query=terms,campaign=campaign,run_id=run_id,reports=reports,registry_write=state,**merge(reports))
    return dict(raw, quality_audit=audit(raw))

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('terms');p.add_argument('--campaign',required=True);p.add_argument('--run-id',required=True);p.add_argument('--db',required=True);p.add_argument('--output',required=True);p.add_argument('--pages',type=int,default=2);p.add_argument('--size',type=int,default=25);p.add_argument('--max-articles',type=int,default=5)
    a=p.parse_args()
    # Refuse to overwrite any previous run result. Registry replay is separately guarded.
    if Path(a.output).exists():p.error('output already exists')
    r=run(a.terms,a.campaign,a.run_id,a.db,a.pages,a.size,a.max_articles)
    with open(a.output,'x',encoding='utf-8') as f:json.dump(r,f,ensure_ascii=False,indent=2)
    print(r['source_status'],len(r['leads']),r['registry_write'])
