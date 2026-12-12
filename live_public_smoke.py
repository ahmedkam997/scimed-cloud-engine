"""Live, fixed public bibliographic smoke test. Never prints records or private data."""
import hashlib
import json
import pathlib
import tempfile
import time
import sys
from unittest.mock import patch
import scimed_literature as lit

def check_case(PMID, expected_abstract):
    calls = []
    original = lit.request
    def guarded(url, params=None, post=False):
        if url not in (lit.NCBI+'esearch.fcgi', lit.NCBI+'efetch.fcgi', lit.EPMC+'search'):
            raise ValueError('unexpected endpoint')
        calls.append(url)
        params = dict(params or {})
        if not params.get('email', '').strip():
            params.pop('email', None)
        return original(url, params, post)
    ok = {}
    observed = {}
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cfg = root/'config.json'
        cfg.write_text(json.dumps({'project_id':'PUBLIC_SMOKE','drive_folder_id':'synthetic_id','queries':[{'tag':'public_reference','pubmed':PMID+'[uid]','europe_pmc':'EXT_ID:'+PMID+' AND SRC:MED'}]}))
        start=time.monotonic()
        try:
            with patch.object(lit,'request',guarded), patch.object(sys,'argv',['scimed_literature.py','--config',str(cfg),'--email',' ','--no-upload','--output',str(root/'out')]):
                rc=lit.main()
            out=next((root/'out'/'PUBLIC_SMOKE').iterdir())
            s=json.loads((out/'run_summary.json').read_text())
            import csv
            for source in ('PubMed','EuropePMC'):
                with (out/(source+'_records.csv')).open(encoding='utf-8-sig',newline='') as f:
                    rows=list(csv.DictReader(f))
                if source=='EuropePMC':
                    raw=json.loads((out/'raw'/'000_EuropePMC'/'page_0.json').read_text())['resultList']['result']
                    raw_abstract=bool(raw and isinstance(raw[0].get('abstractText'),str) and raw[0]['abstractText'].strip())
                else:
                    import xml.etree.ElementTree as ET
                    xml=ET.parse(out/'raw'/'000_PubMed'/'efetch_0.xml')
                    raw_abstract=any(''.join(el.itertext()).strip() for el in xml.findall('.//Abstract/AbstractText'))
                title_ok=len(rows)==1 and bool(rows[0]['title'].strip())
                identity_ok=len(rows)==1 and rows[0]['pmid']==PMID
                saved_abstract=len(rows)==1 and bool(rows[0]['abstract'].strip())
                observed[source]={'identity_ok':identity_ok,'title_ok':title_ok,'raw_abstract_available':raw_abstract,'saved_abstract_available':saved_abstract}
                ok[source]=identity_ok and title_ok and saved_abstract==raw_abstract and (source!='PubMed' or saved_abstract==expected_abstract)
            hashes=json.loads((out/'SHA256SUMS.json').read_text())
            integrity=all(hashlib.sha256((out/p).read_bytes()).hexdigest()==h for p,h in hashes.items())
            passed=rc==0 and all(ok.values()) and s['merged_records']==1 and s['raw_records']==2 and s['abstracts_available']==int(any(x['saved_abstract_available'] for x in observed.values())) and s['fulltext_attempted']==0 and not (out/'open_access_xml').exists() and integrity
            print(json.dumps({'case': 'abstract_present' if expected_abstract else 'abstract_missing', 'public_smoke': 'PASS' if passed else 'FAIL','source_checks':ok,'observed':observed,'raw_records':s['raw_records'],'unique_records':s['merged_records'],'abstracts_available':s['abstracts_available'],'fulltext_attempted':s['fulltext_attempted'],'hashes_verified':integrity,'requests':len(calls),'elapsed_seconds':round(time.monotonic()-start,2)}),flush=True)
            return (passed, observed.get('EuropePMC',{}).get('saved_abstract_available',False))
        except Exception as exc:
            print('PUBLIC_SMOKE_FAILED:',type(exc).__name__,flush=True)
            return (False,False)
def main():
    outcomes=[check_case('19621072', False), check_case('33782057', True), check_case('32678530', True)]
    epmc_positive=any(x[1] for x in outcomes)
    print(json.dumps({'all_case_checks':all(x[0] for x in outcomes),'europe_pmc_positive_abstract_verified':epmc_positive}),flush=True)
    return int(not (all(x[0] for x in outcomes) and epmc_positive))
if __name__=='__main__':sys.exit(main())
