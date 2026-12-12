"""Bounded DataCite discovery. Metadata leads are never verified data access."""
import json
import urllib.parse as u
import urllib.request as http
from datetime import datetime, timezone

HOST = 'https://api.datacite.org/dois'

def discover(terms, max_pages=2, page_size=25, transport=None):
    if not isinstance(terms, str) or not terms.strip() or len(terms)>300:
        raise ValueError('invalid terms')
    if not 1 <= max_pages <= 10 or not 1 <= page_size <= 100:
        raise ValueError('invalid search budget')
    # Treat input as a literal phrase, not an arbitrary query expression.
    phrase = terms.strip().replace('\\','\\\\').replace('"','\\"')
    query = f'"{phrase}" AND types.resourceTypeGeneral:Dataset'
    get = transport or fetch_json
    seen, leads, logs = set(), [], []
    status='PARTIAL'; total=None
    for page in range(1,max_pages+1):
        url=HOST+'?'+u.urlencode({'query':query,'page[size]':page_size,'page[number]':page})
        try:
            payload=get(url)
            records=payload['data']
            if not isinstance(records,list): raise ValueError('invalid data list')
            links=payload['links']
            if not isinstance(links,dict): raise ValueError('invalid pagination')
            total=payload.get('meta',{}).get('total')
            skipped=0
            for record in records:
                if not isinstance(record,dict) or not isinstance(record.get('attributes'),dict):
                    skipped+=1; continue
                a=record['attributes']; doi=a.get('doi')
                if not isinstance(doi,str) or not doi.lower().startswith('10.') or '/' not in doi:
                    skipped+=1; continue
                doi=doi.lower().strip()
                if (a.get('types') or {}).get('resourceTypeGeneral') != 'Dataset':
                    skipped+=1; continue
                if doi in seen: continue
                seen.add(doi)
                leads.append({'doi':doi,'source':'DataCite','landing_page':a.get('url'),
                              'titles':a.get('titles',[]),'repository':a.get('publisher'),
                              'publication_year':a.get('publicationYear'),
                              'rights_metadata':a.get('rightsList',[]),
                              'related_identifiers':a.get('relatedIdentifiers',[]),
                              'readiness':'R0_METADATA_LEAD','access':'UNKNOWN',
                              'reuse_permission':'UNKNOWN','qualification':'UNASSESSED'})
            logs.append({'page':page,'url':url,'status':'OK' if not skipped else 'PARTIAL','records':len(records),'skipped':skipped})
            if not links.get('next'):
                # A truncated/invalid record must not be interpreted as a complete search.
                status='COMPLETE' if all(x['status']=='OK' for x in logs) else 'PARTIAL'
                break
        except Exception as exc:
            logs.append({'page':page,'url':url,'status':'ACCESS_FAILED','error':type(exc).__name__})
            status='PARTIAL' if any(x['status'] in ('OK','PARTIAL') for x in logs) else 'ACCESS_FAILED'
            break
    return {'source':'DataCite','query':query,'checked_at':datetime.now(timezone.utc).isoformat(),
            'status':status,'reported_total':total,'leads':leads,'logs':logs,
            'scientific_qualification':'NOT_ASSESSED'}

def fetch_json(url):
    # URLs are constructed only from the fixed HTTPS endpoint above.
    request=http.Request(url,headers={'Accept':'application/json','User-Agent':'SciMedOriginalScout/0.1'})
    with http.urlopen(request,timeout=20) as response:
        body=response.read(8*1024*1024+1)
        if len(body)>8*1024*1024: raise ValueError('response too large')
        return json.loads(body)

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('terms'); p.add_argument('--pages',type=int,default=2)
    p.add_argument('--output',required=True)
    args=p.parse_args()
    result=discover(args.terms,args.pages)
    with open(args.output,'x',encoding='utf-8') as f: json.dump(result,f,ensure_ascii=False,indent=2)
    print(result['status'],len(result['leads']))
