"""Bounded discovery of dataset and article leads. Never grants scientific gates."""
import json
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urlencode, urlsplit
from datacite_discovery import discover as datacite, fetch_json

ZENODO = 'https://zenodo.org/api/records'
EPMC = 'https://www.ebi.ac.uk/europepmc/webservices/rest/search'


class _Plain(HTMLParser):
    def __init__(self):
        super().__init__(); self.parts=[]
    def handle_data(self, text): self.parts.append(text)

def _abstract(value):
    if not isinstance(value,str) or not value.strip(): return None
    p=_Plain();p.feed(value);p.close()
    return ' '.join(' '.join(p.parts).split()) or None

def search(source, terms, pages=2, size=25, get=fetch_json):
    if source not in ('Zenodo', 'Europe PMC') or not isinstance(terms, str) or not terms.strip() or len(terms)>300 or not 1<=pages<=5 or not 1<=size<=50:
        raise ValueError('invalid search configuration')
    phrase='"'+terms.strip().replace('\\','\\\\').replace('"','\\"')+'"'
    cursor='*'; seen_cursors=set(); leads=[]; logs=[]; seen=set(); status='PARTIAL'
    for page in range(1,pages+1):
        if source=='Zenodo':
            url=ZENODO+'?'+urlencode({'q':phrase+' AND resource_type.type:dataset','size':size,'page':page})
        else:
            url=EPMC+'?'+urlencode({'query':phrase+' AND HAS_DATA:Y','format':'json','resultType':'core','pageSize':size,'cursorMark':cursor})
        try:
            data=get(url)
            if source=='Zenodo':
                records=data['hits']['hits']; total=data['hits']['total']
                if isinstance(total,dict): total=total['value']
                more=page*size<total
            else:
                records=data['resultList']['result']; total=data['hitCount']; nxt=data.get('nextCursorMark')
                more=len(records)>0 and page*size<total
            if not isinstance(records,list) or not isinstance(total,int) or total<0 or len(records)>size:
                raise ValueError('invalid page shape')
            if len(records) != min(size,max(0,total-(page-1)*size)): raise ValueError('inconsistent page count')
            malformed=0
            for record in records:
                try:
                    if source=='Zenodo':
                        m=record['metadata']
                        if m['resource_type']['type']!='dataset': raise ValueError('not a dataset')
                        rid=str(record['id'])
                        if not re.fullmatch(r'[0-9]+',rid): raise ValueError('invalid record id')
                        lead={'kind':'dataset','doi':record.get('doi') or m.get('doi'),'record_id':rid,'title':m['title'],'landing_page':'https://zenodo.org/records/'+rid,'repository':'Zenodo','rights_metadata':m.get('license'),'access_metadata':m.get('access_right'),'related_identifiers':m.get('related_identifiers',[]),'conceptdoi':record.get('conceptdoi')}
                    else:
                        rid=record['id']; db=record['source']
                        if not re.fullmatch(r'[A-Za-z0-9._-]+',rid) or not re.fullmatch(r'[A-Z]+',db): raise ValueError('invalid article id')
                        lead={'kind':'article_with_data','doi':record.get('doi'),'record_id':db+'/'+rid,'title':record['title'],'landing_page':'https://europepmc.org/article/'+db+'/'+rid,'pmcid':record.get('pmcid'),'datalinks_endpoint':'https://www.ebi.ac.uk/europepmc/webservices/rest/'+db+'/'+rid+'/datalinks?format=json','supplement_flag':record.get('hasSuppl'),'pmid':record.get('pmid') or (rid if db=='MED' else None),'abstract':_abstract(record.get('abstractText')),'authors':record.get('authorString'),'year':record.get('pubYear')}
                    if source=='Europe PMC': lead['abstract_status']='AVAILABLE' if lead['abstract'] else 'NOT_AVAILABLE'
                    if not isinstance(lead['title'],str) or not lead['title'].strip(): raise ValueError('title missing')
                except (KeyError,TypeError,ValueError):
                    malformed+=1; continue
                key=lead['record_id']
                if key in seen: continue
                seen.add(key); leads.append(dict(lead,source=source,access='UNKNOWN',reuse_permission='UNKNOWN',qualification='UNASSESSED'))
            # A cursor cycle or missing cursor cannot establish completeness.
            if source=='Europe PMC' and more and (not isinstance(nxt,str) or not nxt or nxt==cursor or nxt in seen_cursors): malformed+=1; more=False
            logs.append({'url':url,'status':'PARTIAL' if malformed else 'OK','records':len(records),'skipped':malformed})
            if not more:
                status='COMPLETE' if all(x['status']=='OK' for x in logs) else 'PARTIAL'; break
            if source=='Europe PMC': seen_cursors.add(cursor); cursor=nxt
        except Exception as exc:
            logs.append({'url':url,'status':'ACCESS_FAILED','error':type(exc).__name__}); status='PARTIAL' if leads or len(logs)>1 else 'ACCESS_FAILED'; break
    return {'source':source,'status':status,'leads':leads,'logs':logs,'checked_at':datetime.now(timezone.utc).isoformat()}


def merge(reports):
    """Keep version DOIs separate; preserve each original record and query provenance."""
    grouped={}; registry={}
    for report in reports:
        for original in report['leads']:
            lead=dict(original); kind=lead.get('kind','dataset'); doi=lead.get('doi')
            norm=doi.strip().lower() if isinstance(doi,str) else ''
            norm=re.sub(r'^https?://(?:dx\.)?doi\.org/','',norm)
            if re.fullmatch(r'10\.\d{4,9}/\S+',norm): key=kind+':doi:'+norm
            elif lead.get('record_id'): key=kind+':'+report['source']+':'+str(lead['record_id'])
            else: continue
            grouped.setdefault(key,{'id':key,'kind':kind,'access':'UNKNOWN','reuse_permission':'UNKNOWN','qualification':'UNASSESSED','records':[]})['records'].append(lead)
            try:
                p=urlsplit(lead.get('landing_page') or '')
                host=p.hostname
                if p.scheme!='https' or not host or p.username or p.password or p.port not in (None,443): continue
                if not re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?',host) or '.' not in host: continue
                # A discovered host is a lead, not a trusted adapter or URL to fetch.
                entry=registry.setdefault(host,{'host':host,'status':'UNVERIFIED_SOURCE_LEAD','automatic_fetch':False,'evidence_ids':[]})
                if key not in entry['evidence_ids']: entry['evidence_ids'].append(key)
            except (ValueError,TypeError): pass
    return {'source_status':{r['source']:r['status'] for r in reports},'leads':list(grouped.values()),'source_registry':list(registry.values()),'scientific_qualification':'NOT_ASSESSED'}


def run(terms,pages=2,size=25):
    reports=[datacite(terms,max_pages=pages,page_size=size),search('Zenodo',terms,pages,size),search('Europe PMC',terms,pages,size)]
    return {'query':terms,'reports':reports,**merge(reports)}

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('terms');p.add_argument('--pages',type=int,default=2);p.add_argument('--size',type=int,default=25);p.add_argument('--output',required=True)
    a=p.parse_args(); result=run(a.terms,a.pages,a.size)
    with open(a.output,'x',encoding='utf-8') as f: json.dump(result,f,ensure_ascii=False,indent=2)
    print(result['source_status'],len(result['leads']))
