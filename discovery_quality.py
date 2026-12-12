"""V5: evidence-preserving family grouping and fail-closed link classification."""
import argparse, json, re, hashlib
from urllib.parse import urlsplit, quote
from collections import Counter
from datacite_discovery import fetch_json


def doi_norm(v):
    if not isinstance(v,str): return None
    v=re.sub(r'^https?://(?:dx\.)?doi\.org/','',v.strip(),flags=re.I).lower()
    return v if re.fullmatch(r'10\.\d{4,9}/[^\s?#]{1,500}',v) else None


def classify_doi(doi,get=fetch_json):
    doi=doi_norm(doi)
    if not doi:return {'status':'UNRESOLVED','reason':'INVALID_DOI'}
    # No arbitrary user-supplied URLs. Crossref agency identifies the authoritative service.
    escaped=quote(doi,safe='/')
    try:
        agency=get('https://api.crossref.org/works/'+escaped+'/agency')['message']
        if doi_norm(agency.get('DOI'))!=doi:raise ValueError('agency identity mismatch')
        a=agency['agency']['id']
        if a=='crossref':
            record=get('https://api.crossref.org/works/'+escaped)['message']
            if doi_norm(record.get('DOI'))!=doi:raise ValueError('identity mismatch')
            typ=record['type']
            return {'status':'DATASET_METADATA' if typ=='dataset' else 'NON_DATASET_METADATA','authority':a,'type':typ}
        if a=='datacite':
            record=get('https://api.datacite.org/dois/'+escaped)['data']['attributes']
            if doi_norm(record.get('doi'))!=doi:raise ValueError('identity mismatch')
            typ=record['types']['resourceTypeGeneral']
            return {'status':'DATASET_METADATA' if typ=='Dataset' else 'NON_DATASET_METADATA','authority':a,'type':typ}
        return {'status':'UNRESOLVED','reason':'UNSUPPORTED_AGENCY'}
    except Exception as e:return {'status':'UNRESOLVED','reason':type(e).__name__}


def audit(report, lookup_budget=0, get=fetch_json):
    if not 0<=lookup_budget<=30:raise ValueError('invalid lookup budget')
    groups={}; quarantine=[]; article=[]; memo={}; observed=[]; parent={}; edges=[]
    def root(x):
        parent.setdefault(x,x)
        while parent[x]!=x:
            parent[x]=parent[parent[x]];x=parent[x]
        return x
    def union(a,b):
        a,b=root(a),root(b)
        if a!=b:parent[max(a,b)]=min(a,b)
    for item in report['leads']:
        records=item['records']; ident=item['id']
        if item['kind']=='article_with_data':article.append(item);continue
        independent=[r for r in records if r.get('source')!='Europe PMC datalinks']
        if not independent:
            d=doi_norm(records[0].get('doi'))
            if not d:
                host=urlsplit(records[0].get('landing_page') or '').hostname
                reason='METRICS_PAGE' if host in ('altmetric.com','www.altmetric.com') else 'NON_DOI_LINK_UNVERIFIED'
                quarantine.append({'id':ident,'reason':reason,'records':records});continue
            if d not in memo and len(memo)<lookup_budget:memo[d]=classify_doi(d,get)
            result=memo.get(d,{'status':'UNRESOLVED','reason':'LOOKUP_NOT_RUN'})
            if result['status']!='DATASET_METADATA':quarantine.append({'id':ident,'reason':result['status'],'verification':result,'records':records});continue
        observed.append(item)
        node='doi:'+doi_norm(records[0].get('doi')) if doi_norm(records[0].get('doi')) else ident
        root(node)
        for r in independent:
            d=doi_norm(r.get('doi'))
            if not d:continue
            rel=[]
            if doi_norm(r.get('conceptdoi')):rel.append(('IsVersionOf',r['conceptdoi']))
            for k in r.get('related_identifiers',[]):
                if isinstance(k,dict) and k.get('relationType',k.get('relation','')).lower() in ('isversionof','hasversion'):
                    rel.append((k.get('relationType',k.get('relation')),k.get('relatedIdentifier',k.get('identifier'))))
            for typ,value in rel:
                other=doi_norm(value)
                if other and other!=d:
                    union('doi:'+d,'doi:'+other);edges.append({'doi':d,'related_doi':other,'relation':typ,'source':r.get('source')})
    for item in observed:
        d=doi_norm(item['records'][0].get('doi'));node='doi:'+d if d else item['id'];key=root(node)
        groups.setdefault(key,{'family_id':key,'members':[],'status':'UNVERIFIED_METADATA_FAMILY','qualification':'UNASSESSED'})['members'].append(item)
    return {'campaign':report['campaign'],'run_id':report['run_id'],'raw_merged_count':len(report['leads']),'dataset_metadata_leads':len(observed),'family_count':len(groups),'article_leads':len(article),'quarantined_count':len(quarantine),'families':list(groups.values()),'articles':article,'quarantined':quarantine,'version_relationships':edges,'doi_checks':memo,'scientific_qualification':'NOT_ASSESSED'}

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('report');p.add_argument('--output',required=True);p.add_argument('--lookup-budget',type=int,default=0);a=p.parse_args()
    with open(a.report,encoding='utf-8') as f:r=json.load(f)
    result=audit(r,a.lookup_budget)
    with open(a.output,'x',encoding='utf-8') as f:json.dump(result,f,indent=2,ensure_ascii=False)
    print({k:result[k] for k in ('raw_merged_count','dataset_metadata_leads','family_count','article_leads','quarantined_count')})
