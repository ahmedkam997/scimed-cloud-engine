import contextlib, io, json, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import scimed_literature as lit
from multisource import search

class Tests(unittest.TestCase):
    def run_fixture(self, extra=(), fail=False):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);cfg=p/'config.json';cfg.write_text(json.dumps({'project_id':'SYNTHETIC','drive_folder_id':'synthetic_id','queries':[{'tag':'test','pubmed':'fixture','europe_pmc':'fixture'}]}))
            a=lit.blank();a.update(pmid='123',pmcid='PMC123',doi='10.1000/example',source_id='MED:123',title='Fixture',abstract='Example abstract',sources='PubMed',queries='test')
            b=a.copy();b.update(sources='EuropePMC',is_oa='Y')
            c=lit.blank();c.update(pmid='456',source_id='MED:456',title='No abstract',sources='EuropePMC',queries='test')
            output=io.StringIO()
            with patch.object(sys,'argv',['scimed_literature.py','--config',str(cfg),'--email','fixture@example.invalid','--output',str(p/'out'),'--no-upload',*extra]),patch.object(lit,'pubmed',return_value=([a],1)),patch.object(lit,'europe',side_effect=TimeoutError('private query') if fail else None,return_value=([b,c],2)),patch.object(lit,'request',return_value=b'<article><front><article-meta><title-group><article-title>Fixture</article-title></title-group></article-meta></front><body><p>Text</p></body></article>') as request,contextlib.redirect_stdout(output),contextlib.redirect_stderr(output):
                rc=lit.main()
            run=next((p/'out'/'SYNTHETIC').iterdir());s=json.loads((run/'run_summary.json').read_text());manifest=json.loads((run/'fulltext_manifest.json').read_text());files=[x.name for x in run.iterdir()];calls=request.call_args_list
            self.assertNotIn('private query',output.getvalue());self.assertNotIn('synthetic_id',output.getvalue());return rc,s,manifest,files,calls
    def test_default_no_fulltext(self):
        rc,s,m,files,calls=self.run_fixture();self.assertEqual(rc,0);self.assertEqual(s['retrieval_mode'],'ABSTRACT_FIRST');self.assertEqual(s['merged_records'],2);self.assertEqual(s['abstracts_available'],1);self.assertEqual(s['abstracts_missing'],1);self.assertEqual(m,[]);self.assertEqual(calls,[]);self.assertNotIn('open_access_xml',files);self.assertIn('references.ris',files);self.assertIn('merged_studies.jsonl',files)
    def test_explicit_fulltext(self):
        rc,s,m,files,calls=self.run_fixture(('--fulltext','1'));self.assertEqual(rc,0);self.assertEqual(s['fulltext_downloaded'],1);self.assertEqual(len(calls),1);self.assertTrue(calls[0].args[0].endswith('/PMC123/fullTextXML'))
    def test_partial(self):
        rc,s,m,files,calls=self.run_fixture(fail=True);self.assertEqual(rc,3);self.assertEqual(s['metadata_status'],'PARTIAL');self.assertEqual(calls,[])
    def test_epmc_keeps_abstract(self):
        r=search('Europe PMC','fixture',get=lambda _: {'hitCount':1,'resultList':{'result':[{'id':'123','source':'MED','title':'Fixture','abstractText':'<p>Objective <b>test</b>.</p>','authorString':'Example A','pubYear':'2025'}]}});a=r['leads'][0];self.assertIn('Objective test',a['abstract']);self.assertEqual(a['pmid'],'123');self.assertEqual(a['abstract_status'],'AVAILABLE');self.assertEqual(a['year'],'2025');self.assertEqual(a['qualification'],'UNASSESSED')
    def test_epmc_missing_abstract(self):
        r=search('Europe PMC','fixture',get=lambda _: {'hitCount':1,'resultList':{'result':[{'id':'123','source':'MED','title':'Fixture'}]}});self.assertIsNone(r['leads'][0]['abstract']);self.assertEqual(r['leads'][0]['abstract_status'],'NOT_AVAILABLE')
if __name__=='__main__':unittest.main()
