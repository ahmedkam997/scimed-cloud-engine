"""OpenAIRE Graph v3 and Europe PMC Scholix links: unverified metadata only."""
import re
from urllib.parse import urlencode, quote
from datetime import datetime, timezone
from datacite_discovery import fetch_json

GRAPH = 'https://api.openaire.eu/graph/v3/research-products'
EPMC = 'https://www.ebi.ac.uk/europepmc/webservices/rest/'

def now():
    return datetime.now(timezone.utc).isoformat()

def nonempty(x):
    return isinstance(x,str) and bool(x.strip())

def report(source, leads, logs, status):
    return dict(source=source, leads=leads, logs=logs, status=status, checked_at=now(), scientific_qualification='NOT_ASSESSED')

def openaire(terms,pages=2,size=25,get=fetch_json):
    if not nonempty(terms) or len(terms)>300 or not 1<=pages<=5 or not 1<=size<=50:
        raise ValueError('invalid query budget')
    leads=[]; logs=[]; seen=set(); status='PARTIAL'
    for page in range(1,pages+1):
        url=GRAPH+'?'+urlencode({'search':terms,'type':'dataset','page':page,'pageSize':size})
        try:
            p=get(url); header=p['header']; records=p['results']; total=header['numFound']
            if not isinstance(total,int) or total<0 or not isinstance(records,list) or len(records)!=min(size,max(0,total-(page-1)*size)):
                raise ValueError('inconsistent response')
            skipped=0; rejected=[]
            for r in records:
                try:
                    rid=r['id']; title=r['mainTitle']
                    if not nonempty(rid) or not nonempty(title) or r['type'] not in ('data','dataset'): raise ValueError('not dataset')
                    pids=r.get('pids',[])
                    if not isinstance(pids,list): raise ValueError('invalid pids')
                    dois=sorted({x['value'].strip().lower() for x in pids if isinstance(x,dict) and x.get('scheme','').lower()=='doi' and nonempty(x.get('value')) and re.fullmatch(r'10\.\d{4,9}/\S+',x['value'].strip(),re.I)})
                    # Do not collapse multiple version identifiers onto an arbitrary DOI.
                    if rid in seen: continue
                    seen.add(rid)
                    instances=r.get('instances',[])
                    urls=[]
                    if isinstance(instances,list):
                        for obj in instances:
                            if isinstance(obj,dict) and isinstance(obj.get('urls'),list): urls.extend(x for x in obj['urls'] if nonempty(x))
                    leads.append(dict(kind='dataset',source='OpenAIRE',record_id=rid,title=title,doi=dois[0] if len(dois)==1 else None,all_dois=dois,landing_page='https://doi.org/'+quote(dois[0],safe='/') if len(dois)==1 else None,instance_url_leads=urls,access_metadata=r.get('bestAccessRight'),access='UNKNOWN',reuse_permission='UNKNOWN',qualification='UNASSESSED'))
                except (KeyError,TypeError,ValueError,AttributeError) as exc:
                    skipped+=1
                    rejected.append(dict(record_id=str(r.get("id", "UNKNOWN"))[:200] if isinstance(r,dict) else "UNKNOWN", error_type=type(exc).__name__, reason=str(exc)[:200]))
            logs.append(dict(url=url,status='PARTIAL' if skipped else 'OK',records=len(records),skipped=skipped,rejected=rejected))
            if page*size>=total:
                status='COMPLETE' if all(x['status']=='OK' for x in logs) else 'PARTIAL';break
        except Exception as exc:
            logs.append(dict(url=url,status='ACCESS_FAILED',error=type(exc).__name__));status='PARTIAL' if len(logs)>1 else 'ACCESS_FAILED';break
    return report('OpenAIRE',leads,logs,status)

def article_links(source,rid,get=fetch_json,max_links=1000):
    if not isinstance(source,str) or not re.fullmatch(r'[A-Z]{2,12}',source) or not isinstance(rid,str) or not re.fullmatch(r'[A-Za-z0-9._-]{1,100}',rid) or rid in ('.','..') or not 1<=max_links<=5000:
        raise ValueError('invalid article identity/budget')
    url=EPMC+source+'/'+rid+'/datalinks?format=json';leads=[];seen=set();count=0;skipped=0;truncated=False
    try:
        p=get(url)
        if p['request']['source']!=source or str(p['request']['id'])!=rid: raise ValueError('article identity mismatch')
        total=p['hitCount'];cats=p.get('dataLinkList',{}).get('Category',[])
        if not isinstance(total,int) or total<0 or not isinstance(cats,list): raise ValueError('bad response')
        for cat in cats:
            for sec in cat['Section']:
                for link in sec['Linklist']['Link']:
                    if count>=max_links: truncated=True;break
                    count+=1
                    try:
                        t=link['Target'];typ=t['Type']['Name'];ident=t['Identifier'];scheme=ident['IDScheme'];tid=ident['ID']
                        if not nonempty(typ) or not nonempty(scheme) or not nonempty(tid): raise ValueError('invalid target')
                        if typ.lower()!='dataset':continue
                        key=(scheme.lower(),tid.lower() if scheme.lower()=='doi' else tid)
                        if key in seen:continue
                        seen.add(key)
                        doi=tid.strip().lower() if scheme.lower()=='doi' and re.fullmatch(r'10\.\d{4,9}/\S+',tid.strip(),re.I) else None
                        leads.append(dict(kind='dataset',source='Europe PMC datalinks',record_id=scheme+':'+tid,doi=doi,title=t.get('Title') or tid,landing_page=ident.get('IDURL'),article_id=source+'/'+rid,category=cat.get('Name'),relationship=link.get('RelationshipType'),tags=sec.get('Tags'),access='UNKNOWN',reuse_permission='UNKNOWN',qualification='UNASSESSED'))
                    except (KeyError,TypeError,ValueError,AttributeError):skipped+=1
                if truncated:break
            if truncated:break
        status='COMPLETE' if count==total and not truncated and not skipped else 'PARTIAL'
        return report('Europe PMC datalinks',leads,[dict(url=url,status=status,observed_links=count,reported_links=total,skipped=skipped)],status)
    except Exception as exc:
        status='PARTIAL' if leads else 'ACCESS_FAILED'
        return report('Europe PMC datalinks',leads,[dict(url=url,status='ACCESS_FAILED',error=type(exc).__name__)],status)
