"""Live, fixed public bibliographic smoke test. Never prints records or private data."""
import contextlib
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
                ok[source]=len(rows)==1 and rows[0]['pmid']==PMID and bool(rows[0]['title'].strip()) and bool(rows[0]['abstract'].strip()) == expected_abstract
            hashes=json.loads((out/'SHA256SUMS.json').read_text())
            integrity=all(hashlib.sha256((out/p).read_bytes()).hexdigest()==h for p,h in hashes.items())
            passed=rc==0 and all(ok.values()) and s['merged_records']==1 and s['raw_records']==2 and s['abstracts_available']==int(expected_abstract) and s['fulltext_attempted']==0 and not (out/'open_access_xml').exists() and integrity
            print(json.dumps({'case': 'abstract_present' if expected_abstract else 'abstract_missing', 'public_smoke': 'PASS' if passed else 'FAIL','source_checks':ok,'raw_records':s['raw_records'],'unique_records':s['merged_records'],'abstracts_available':s['abstracts_available'],'fulltext_attempted':s['fulltext_attempted'],'hashes_verified':integrity,'requests':len(calls),'elapsed_seconds':round(time.monotonic()-start,2)}),flush=True)
            return 0 if passed else 1
        except Exception as exc:
            print('PUBLIC_SMOKE_FAILED:',type(exc).__name__,flush=True)
            return 1
def main():
    outcomes=[check_case('19621072', False), check_case('33782057', True)]
    return int(any(outcomes))
if __name__=='__main__':sys.exit(main())
