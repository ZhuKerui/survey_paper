import csv
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import zipfile
import io

from tests_v2.support import A, B, C, APIClient, FakeHTTP, Clock, SemanticScholarLimiter
import app_v2


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory()
        self.root=Path(self.directory.name)
        self.http,self.clock=FakeHTTP(),Clock()
        self.environment=patch.dict(os.environ, {'OPENAI_API_KEY':'test-only','OPENAI_BASE_URL':'https://api.openai.com/v1'})
        self.environment.start()
        def client(store):
            limiter=SemanticScholarLimiter(self.root/'rate.sqlite3',clock=self.clock.time,sleep=self.clock.sleep)
            return APIClient(store,limiter,self.http,self.clock.sleep)
        self.server=app_v2.create_server(0,self.root/'v2.sqlite3',client)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.base=f'http://127.0.0.1:{self.server.server_port}'
        self.workspace=self.request('/api/workspaces',{'name':'HTTP workspace'})[1]
        self.id=self.workspace['id']

    def tearDown(self):
        for runtime in list(self.server.service.active.values()):
            runtime['cancel'].set()
            if runtime.get('thread'):runtime['thread'].join(5)
        self.server.shutdown();self.server.server_close();self.thread.join()
        self.environment.stop();self.directory.cleanup()

    def request(self,path,body=None,headers=None,raw=False):
        request=Request(self.base+path,data=None if body is None else json.dumps(body).encode(),headers={'Content-Type':'application/json',**(headers or {})})
        try:
            with urlopen(request,timeout=5) as response:
                return response.status,response.read() if raw else json.load(response)
        except HTTPError as exc:
            with exc:return exc.code,json.load(exc)

    def task(self,kind,body=None):
        status,value=self.request(f'/api/workspaces/{self.id}/{kind}',body or {})
        self.assertEqual(status,200,value)
        for _ in range(200):
            task=self.request('/api/tasks/'+value['id'])[1]
            if task['status'] not in ('running','cancelling'):return task
            time.sleep(.01)
        self.fail('Task did not finish')

    def imported(self):
        return self.task('import',{'papers':[{'title':'Paper A','paperId':A}]})

    def test_inspection_graph_and_zip_are_separate_and_share_the_frozen_result(self):
        self.http.records[A]['externalIds'] = {'ArXiv':'2501.12345'}
        bibtex = '@article{author2025,\n title = {论文 A}\n}\n'
        self.http.records[A]['citationStyles'] = {'bibtex':bibtex}
        imported = self.task('import', {'papers':[{'title':'Paper A'}]})
        self.assertEqual(imported['status'], 'completed', imported['error'])
        search = self.http.calls[0]
        self.assertEqual(search['path'], '/paper/search')
        self.assertIn('citationStyles', search['params']['fields'].split(','))
        self.assertEqual(self.request('/api/workspaces/'+self.id)[1]['papers'][A]['bibtex'], bibtex)
        # An incomplete upstream response must preserve the imported entry in the snapshot.
        self.http.records[A]['citationStyles'] = {'bibtex':None}
        prepared = self.task('inspect')
        self.assertEqual(prepared['status'], 'completed', prepared['error'])
        self.assertEqual(self.http.pdf_calls, [])
        self.assertEqual(self.request('/api/exports/'+prepared['id'], raw=True)[0], 400)
        before = len(self.http.calls)
        status, graph = self.request('/api/inspections/'+prepared['id'])
        self.assertEqual(status, 200)
        self.assertEqual([p['paperId'] for p in graph['papers']], [A])
        self.assertEqual(graph['papers'][0]['pdfCandidates'][0]['source'], 'arxiv')
        self.assertNotIn('inputPapers', graph)
        self.assertEqual(len(self.http.calls), before)
        store = self.server.service.store
        live = store.get_paper(self.id, A)
        store.save_papers(self.id, [live.with_metadata({'citationStyles':{'bibtex':'@misc{new, title={New}}'}})])
        exported = self.task('export', {'inspectionId':prepared['id'], 'paperIds':[B], 'relevanceThreshold':1})
        self.assertEqual(exported['status'], 'completed', exported['error'])
        self.assertEqual(len(self.http.calls), before)
        self.assertEqual(len(self.http.pdf_calls), 1)
        status, content = self.request('/api/exports/'+exported['id'], raw=True)
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            self.assertTrue(archive.read('papers/Paper A.pdf').startswith(b'%PDF-'))
            self.assertEqual(archive.read('papers.bib').decode('utf-8'), bibtex)
        self.assertEqual(self.request('/api/inspections/'+exported['id'])[0], 400)
        self.assertEqual(self.request('/graph.js', raw=True)[0], 200)

    def test_pdf_links_round_trip_and_pdf_prefilter_limits_ai_and_export(self):
        self.http.records[A]['openAccessPdf'] = {'url':'https://example.org/a.pdf'}
        self.http.records[B]['openAccessPdf'] = {'url':'https://example.org/b.pdf'}
        self.http.records[C]['openAccessPdf'] = None
        self.imported()
        self.assertEqual(self.task('discover')['status'], 'completed')
        workspace = self.request('/api/workspaces/'+self.id)[1]
        for pid in (A, B):
            self.assertEqual(workspace['papers'][pid]['openAccessPdf']['url'], self.http.records[pid]['openAccessPdf']['url'])
        route = f'/api/workspaces/{self.id}/prefilter'
        status, workspace = self.request(route, {'screeningScope':'expanded','groups':[{'requirePdf':True}]})
        self.assertEqual(status, 200)
        self.assertTrue(workspace['prefilter']['groups'][0]['requirePdf'])
        self.assertEqual(self.request(route, {'groups':[{'requirePdf':'true'}]})[0], 400)
        self.assertEqual(self.request('/api/workspaces/'+self.id)[1]['prefilter'], workspace['prefilter'])
        task = self.task('filter', {'researchQuestion':{'title':'Test label','summary':'Test query'}, 'model':'gpt-6-luna'})
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertCountEqual(task['params']['paperIds'], [A,B])
        exported = self.task('export')
        self.assertEqual(exported['status'], 'completed', exported['error'])
        frozen = self.request('/api/exports/'+exported['id']+'/snapshot')[1]
        self.assertTrue(frozen['params']['groups'][0]['requirePdf'])
        self.assertEqual({paper['paperId'] for paper in frozen['papers']}, {A, B})
        self.assertEqual(exported['stats']['pdf'], {'available':2, 'downloaded':2, 'failed':0})
        with patch.object(Path, 'read_bytes', side_effect=AssertionError('ZIP download must stream')):
            status, content = self.request('/api/exports/'+exported['id'], raw=True)
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            self.assertTrue(archive.read('papers/Paper A.pdf').startswith(b'%PDF-'))
            self.assertTrue(archive.read('papers/Paper B.pdf').startswith(b'%PDF-'))

    def test_pdf_candidates_are_computed_for_api_responses_without_persisting_or_querying(self):
        self.http.records[B].update(openAccessPdf=None, externalIds={'ArXiv':'2501.12345'})
        self.http.records[C].update(openAccessPdf=None, externalIds={'ACL':'W04-1013'})
        self.http.judgment_votes['Paper C'] = [True]
        self.imported()
        self.assertEqual(self.task('discover')['status'], 'completed')
        with self.server.service.store.connection() as connection:
            before = connection.execute('SELECT value FROM papers WHERE workspace_id=? AND paper_id=?', (self.id, B)).fetchone()[0]
        self.http.calls.clear()
        workspace = self.request('/api/workspaces/'+self.id)[1]
        self.assertEqual(workspace['papers'][B]['pdfCandidates'], [
            {'url':'https://arxiv.org/pdf/2501.12345', 'source':'arxiv', 'inferred':True}])
        self.assertEqual(workspace['papers'][C]['pdfCandidates'][0]['source'], 'acl')
        self.assertIsNone(workspace['papers'][B]['openAccessPdf'])
        self.assertEqual(self.http.calls, [])
        with self.server.service.store.connection() as connection:
            after = connection.execute('SELECT value FROM papers WHERE workspace_id=? AND paper_id=?', (self.id, B)).fetchone()[0]
        self.assertEqual(after, before)
        self.assertNotIn('pdfCandidates', json.loads(after))
        self.assertEqual(self.request(f'/api/workspaces/{self.id}/prefilter', {'screeningScope':'expanded','groups':[{'requirePdf':True}]})[0], 200)
        filtered = self.task('filter', {'researchQuestion':{'title':'Test label','summary':'Test query'}, 'model':'gpt-6-luna'})
        self.assertEqual(filtered['status'], 'completed', filtered['error'])
        self.assertEqual(set(filtered['params']['paperIds']), {B, C})
        exported = self.task('export')
        self.assertEqual(exported['status'], 'completed', exported['error'])
        snapshot = self.request('/api/exports/'+exported['id']+'/snapshot')[1]
        self.assertEqual({paper['paperId'] for paper in snapshot['papers']}, {A, B, C})
        self.assertTrue(all('pdfCandidates' not in paper for paper in snapshot['papers']))
        status, content = self.request('/api/exports/'+exported['id'], raw=True)
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            self.assertEqual({name for name in archive.namelist() if name.startswith('papers/')},
                             {'papers/Paper B.pdf', 'papers/Paper C.pdf'})
        self.assertEqual({r['source'] for r in snapshot['pdfDownloads']}, {'arxiv', 'acl'})

    def test_prefilter_endpoint_persists_conditions_and_limits_real_ai_task_scope(self):
        self.http.records[B]['citationCount']=10
        self.http.records[C]['citationCount']=1
        self.imported();self.task('discover')
        status,workspace=self.request(f'/api/workspaces/{self.id}/prefilter',{'screeningScope':'expanded','minCitations':5,'requireAbstract':True})
        self.assertEqual(status,200)
        self.assertEqual(workspace['prefilter']['minCitations'],5)
        self.assertEqual(self.request('/api/workspaces/'+self.id)[1]['prefilter'],workspace['prefilter'])
        task=self.task('filter',{'researchQuestion':{'title':'Test label','summary':'Test query'},'model':'gpt-6-luna','paperIds':[A,C],'prefilter':{}})
        self.assertEqual(task['status'],'completed',task['error'])
        self.assertEqual(task['params']['paperIds'],[B])
        self.assertEqual(len(self.http.judgments),1)
        self.assertEqual(self.request(f'/api/workspaces/{self.id}/prefilter',{'dateFrom':'invalid'})[0],400)
        self.assertEqual(self.request('/api/workspaces/'+self.id)[1]['prefilter']['minCitations'],5)

    def test_grouped_prefilter_round_trip_and_ai_export_use_the_same_union(self):
        self.http.records[B].update(citationCount=10,publicationDate='2024-06-01')
        self.http.records[C].update(citationCount=1,publicationDate='2025-06-01')
        self.imported();self.task('discover')
        criteria={'screeningScope':'expanded','groups':[{'minCitations':10},{'dateFrom':'2025-01-01','allowEmptyDate':False}]}
        status,workspace=self.request(f'/api/workspaces/{self.id}/prefilter',criteria)
        self.assertEqual(status,200)
        saved=workspace['prefilter']
        self.assertEqual(len(saved['groups']),2)
        self.assertEqual(self.request('/api/workspaces/'+self.id)[1]['prefilter'],saved)
        task=self.task('filter',{'researchQuestion':{'title':'Test label','summary':'Test query'},'model':'gpt-6-luna'})
        self.assertEqual(task['status'],'completed',task['error'])
        self.assertCountEqual(task['params']['paperIds'],[A,B,C])
        self.assertEqual(task['params']['prefilter'],saved)
        exported=self.task('export',{'relevanceThreshold':0})
        self.assertEqual(exported['status'],'completed',exported['error'])
        self.assertEqual(exported['params']['groups'],saved['groups'])
        self.assertEqual(exported['stats']['papers'],2)  # C scores zero; imported A and scored B pass.
        for invalid in ([],[{}, {'minCitations':-1}],[{'groups':[{}]}]):
            self.assertEqual(self.request(f'/api/workspaces/{self.id}/prefilter',{'groups':invalid})[0],400)
            self.assertEqual(self.request('/api/workspaces/'+self.id)[1]['prefilter'],saved)

    def test_multi_venue_filters_persist_and_scope_real_ai_and_export(self):
        self.http.records[A]['venue']='Seed Venue'
        self.http.records[B].update(venue='ICLR',citationCount=1)
        self.http.records[C].update(venue='NeurIPS',citationCount=1)
        self.http.judgment_votes['Paper C']=[True]
        self.imported();self.task('discover')
        route=f'/api/workspaces/{self.id}/prefilter'
        status,workspace=self.request(route,{'screeningScope':'expanded','groups':[{'venues':[' ICLR ','NeurIPS','ICLR'],'minCitations':1}]})
        self.assertEqual(status,200)
        self.assertEqual(workspace['prefilter']['groups'][0]['venues'],['ICLR','NeurIPS'])
        task=self.task('filter',{'researchQuestion':{'title':'Test label','summary':'Venue test'},'model':'gpt-6-luna','paperIds':[A]})
        self.assertEqual(task['status'],'completed',task['error'])
        self.assertCountEqual(task['params']['paperIds'],[B,C])
        self.assertEqual(len(self.http.judgments),2)
        for include,expected in ((False,[A,B,C]),(True,[B,C])):
            self.assertEqual(self.request(route,{'includeImported':include})[0],200)
            exported=self.task('export')
            self.assertEqual(exported['status'],'completed',exported['error'])
            self.assertEqual(exported['params']['groups'][0]['venues'],['ICLR','NeurIPS'])
            status,data=self.request('/api/exports/'+exported['id'],raw=True)
            self.assertEqual(status,200)
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                for name in ('papers.csv','papers_meta.csv'):
                    rows=list(csv.DictReader(io.StringIO(archive.read(name).decode('utf-8-sig'))))
                    self.assertCountEqual([p['paperId'] for p in rows],expected)
                self.assertCountEqual([p['paperId'] for p in json.loads(archive.read('papers_download.json'))],expected)
        before=self.request('/api/workspaces/'+self.id)[1]['prefilter']
        self.assertEqual(self.request(route,{'groups':[{'venues':['']}]})[0],400)
        self.assertEqual(self.request('/api/workspaces/'+self.id)[1]['prefilter'],before)

    def test_workspace_delete_endpoint_removes_downloads_and_isolates_other_workspaces(self):
        self.imported()
        exported = self.task('export')
        original = self.id
        other = self.request('/api/workspaces', {'name':'Keep'})[1]
        route = f'/api/workspaces/{original}/delete'
        self.assertEqual(self.request(route, {}, {'Origin':'https://foreign.example'})[0], 400)
        self.assertEqual(self.request('/api/workspaces/'+original)[0], 200)
        status, result = self.request(route, {})
        self.assertEqual(status, 200)
        self.assertTrue(result['ok'])
        for path in ('/api/workspaces/'+original, '/api/tasks/'+exported['id'],
                     '/api/exports/'+exported['id'], '/api/exports/'+exported['id']+'/snapshot'):
            self.assertEqual(self.request(path)[0], 400)
        self.assertEqual([w['id'] for w in self.request('/api/workspaces')[1]], [other['id']])
        self.assertEqual(self.request('/api/workspaces/'+other['id']+'/delete', {})[0], 200)
        self.assertEqual(self.request('/api/workspaces')[1], [])
        self.assertEqual(self.request(route, {})[0], 400)

    def test_workspace_delete_endpoint_rejects_running_tasks(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def hold(call):
            if call['path'] == '/paper/batch':
                entered.set()
                release.wait(5)
        self.http.hook = hold
        status, task = self.request(f'/api/workspaces/{self.id}/import', {'papers':[{'title':'Paper A','paperId':A}]})
        self.assertEqual(status, 200)
        self.assertTrue(entered.wait(2))
        status, result = self.request(f'/api/workspaces/{self.id}/delete', {})
        self.assertEqual(status, 400)
        self.assertIn('任务', result['error'])
        self.assertEqual(self.request('/api/workspaces/'+self.id)[0], 200)
        release.set()
        runtime = self.server.service.active.get(self.id)
        if runtime:
            runtime['thread'].join(5)

    def test_imported_venue_is_saved_exposed_and_editable(self):
        self.http.records[A]['venue'] = 'ICLR'
        task = self.imported()
        self.assertEqual(task['status'], 'completed', task['error'])
        paper = self.request('/api/workspaces/'+self.id)[1]['papers'][A]
        self.assertEqual(paper['venue'], 'ICLR')
        status, edited = self.request(f'/api/workspaces/{self.id}/metadata',
                                     {'paperId':A, 'values':{'venue':'Manually supplied venue'}})
        self.assertEqual(status, 200)
        self.assertEqual(edited['venue'], 'Manually supplied venue')
        self.assertEqual(self.request('/api/workspaces/'+self.id)[1]['papers'][A]['venue'], edited['venue'])

    def test_export_snapshot_is_visible_without_heavy_polling(self):
        self.http.records[C]['abstract'] = None
        self.imported()
        discovered = self.task('discover')
        self.assertEqual(discovered['status'], 'completed')
        workspace = self.request('/api/workspaces/'+self.id)[1]
        self.assertNotIn('fieldQueries', workspace['papers'][C])
        task = self.task('export', {'refreshMetadata':True})
        self.assertEqual(task['status'], 'completed', task['error'])
        status, snapshot = self.request('/api/exports/'+task['id']+'/snapshot')
        self.assertEqual(status, 200)
        self.assertEqual(snapshot['sha256'], task['snapshot']['sha256'])
        self.assertEqual(snapshot['params']['refreshMetadata'], True)
        self.assertEqual([p['paperId'] for p in snapshot['papers']], [A])
        self.assertIn('inputPapers', snapshot)
        self.assertNotIn('inputPapers', self.request('/api/tasks/'+task['id'])[1])
        self.request(f'/api/workspaces/{self.id}/metadata', {'paperId':A,'values':{'abstract':'Later edit'}})
        self.assertEqual(self.request('/api/exports/'+task['id']+'/snapshot')[1], snapshot)
        self.assertEqual(self.request('/api/exports/'+discovered['id']+'/snapshot')[0], 400)

    def test_new_refresh_options_reject_non_boolean_requests(self):
        self.imported()
        for kind,key in (('export','refreshMetadata'),):
            self.assertEqual(self.request(f'/api/workspaces/{self.id}/{kind}', {key:1})[0], 400)

    def test_pre_model_paper_json_is_readable_and_editable_without_schema_changes(self):
        raw = {'paperId':A,'title':'Legacy','citationCount':0,'abstract':None,'date':'',
               'references':None,'citations':[], 'imported':True,'relevance':1,
               'assessment':None,'extension':{'values':[False,None,0]}}
        self.server.service.store.save_papers(self.id, [raw])
        status, workspace = self.request('/api/workspaces/'+self.id)
        self.assertEqual(status, 200)
        self.assertEqual(workspace['papers'][A], {**raw, 'pdfCandidates':[]})
        status, edited = self.request(f'/api/workspaces/{self.id}/metadata',
                                     {'paperId':A,'values':{'title':'Edited','abstract':'Manual'}})
        self.assertEqual(status, 200)
        self.assertEqual(edited['paperId'], A)
        self.assertEqual(edited['citationCount'], 0)
        self.assertEqual(edited['extension'], raw['extension'])
        self.assertNotIn('paper_id', edited)
        self.assertNotIn('_fields', edited)
        self.assertEqual(self.http.calls, [])

    def test_discovery_has_one_pass_and_persists_missing_metadata_summary(self):
        self.imported()
        self.http.related_overrides[(A,'citations',C)] = {'abstract':None}
        self.http.calls.clear()
        task = self.task('discover')
        self.assertEqual(task['status'], 'completed')
        self.assertNotIn('phase', task['progress'])
        self.assertEqual((task['progress']['done'],task['progress']['total']), (1,1))
        self.assertEqual(task['stats']['discovery'], {'discovered':2,'missingMetadata':1})
        self.assertEqual([c['path'] for c in self.http.calls], ['/paper/'+A])
        status,saved = self.request('/api/tasks/'+task['id'])
        self.assertEqual(status,200)
        self.assertEqual(saved['stats'],task['stats'])
        self.assertNotIn('results',saved,'Polling stays small')
        self.assertEqual(self.request('/api/history/'+task['id'])[1]['results'], [])
        workspace = self.request('/api/workspaces/'+self.id)[1]
        self.assertFalse(workspace['papers'][C]['abstract'])
        tasks = self.request('/api/tasks?workspaceId='+self.id)[1]
        self.assertEqual(next(t for t in tasks if t['id']==task['id'])['stats'],task['stats'])

    def test_serves_v3_assets_and_hides_data_and_source_files(self):
        status,page=self.request('/',raw=True)
        self.assertEqual(status,200)
        self.assertEqual(self.request('/theme.js',raw=True)[0],200)
        self.assertIn('Paper Atlas v3'.encode(),page)
        self.assertNotIn(b'export-scope',page)
        self.assertNotIn(b'force-metadata',page)
        self.assertIn('AI 对通过预筛选的论文评分'.encode(),page)
        self.assertEqual(self.request('/data/dashboard.sqlite3')[0],404)
        self.assertEqual(self.request('/data/dashboard_v2.sqlite3')[0],404)
        self.assertEqual(self.request('/app_v2.py')[0],404)
        self.assertEqual(self.request('/paper_atlas_v2/api.py')[0],404)
        self.assertEqual(self.request('/static_v2/app.js')[0],404)

    def test_import_then_direct_export_without_discovery_or_ai(self):
        self.assertEqual(self.imported()['status'],'completed')
        exported=self.task('export')
        self.assertEqual(exported['status'],'completed')
        status,content=self.request('/api/exports/'+exported['id'],raw=True)
        self.assertEqual(status,200)
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            self.assertEqual(archive.namelist(),['papers.csv','papers_meta.csv','papers_download.json','citations.csv','papers.bib'])
            self.assertIn(A.encode(),archive.read('papers.csv'))
            self.assertIn(b'100%',archive.read('papers_meta.csv'))
            papers = list(csv.DictReader(io.StringIO(archive.read('papers.csv').decode('utf-8-sig'))))
            self.assertEqual(list(papers[0]),['简称','论文标题','paperId','abstract'])
            meta = list(csv.DictReader(io.StringIO(archive.read('papers_meta.csv').decode('utf-8-sig'))))
            self.assertEqual(list(meta[0]),['简称','论文标题','论文链接','paperId','citation number','date','relevance'])
            downloads = json.loads(archive.read('papers_download.json'))
            self.assertEqual(downloads,[{'简称':'Paper A','论文标题':'Paper A',
                '论文链接':'https://www.semanticscholar.org/paper/'+A,'paperId':A,'其他链接':{}}])
        self.assertFalse(self.http.judgments)

    def test_import_exposes_both_author_metrics_in_workspace_json(self):
        self.http.records[A]['authors'] = [{'authorId':'first', 'name':'First'},
                                            {'authorId':'middle', 'name':'Middle'},
                                            {'authorId':'last', 'name':'Last'}]
        self.http.authors = {'first':{'authorId':'first', 'citationCount':0},
                             'last':{'authorId':'last', 'citationCount':1000}}
        task = self.imported()
        self.assertEqual(task['status'], 'completed', task['error'])
        workspace = self.request('/api/workspaces/'+self.id)[1]
        paper = workspace['papers'][A]
        self.assertEqual(paper['firstAuthor'], {'authorId':'first', 'name':'First', 'citationCount':0})
        self.assertEqual(paper['lastAuthor'], {'authorId':'last', 'name':'Last', 'citationCount':1000})
        self.assertEqual(workspace['imports'][0]['status'], 'resolved')
        author_calls = [call for call in self.http.calls if call['path'] == '/author/batch']
        self.assertEqual(len(author_calls), 1)
        self.assertEqual(author_calls[0]['payload']['ids'], ['first', 'last'])

    def test_other_links_persist_and_are_grouped_in_downloaded_json(self):
        self.http.records[A].update(externalIds={'DOI':'10.1000/http','ArXiv':'1706.03762'},
            openAccessPdf={'url':'https://publisher.example/http.pdf'})
        self.assertEqual(self.imported()['status'],'completed')
        workspace = self.request('/api/workspaces/'+self.id)[1]
        expected = {'https://doi.org/10.1000/http','https://arxiv.org/abs/1706.03762','https://publisher.example/http.pdf'}
        self.assertEqual(set(workspace['papers'][A]['otherLinks']),expected)
        task = self.task('export')
        self.assertEqual(task['status'],'completed')
        status,content = self.request('/api/exports/'+task['id'],raw=True)
        self.assertEqual(status,200)
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            papers = json.loads(archive.read('papers_download.json'))
        self.assertEqual(papers[0]['其他链接'],{'DOI':['https://doi.org/10.1000/http'],
            'arXiv':['https://arxiv.org/abs/1706.03762'],'PDF':['https://publisher.example/http.pdf']})
        self.assertEqual(papers[0]['论文链接'],'https://www.semanticscholar.org/paper/'+A)

    def test_export_strict_option_stats_and_results_persist_over_http(self):
        from tests_v2.support import record
        self.http.records[A]=record(A,references=[B])
        self.http.records[B]=record(B)
        self.http.truncate[(A,'references')]=0
        self.task('import',{'papers':[{'title':'Paper A','paperId':A},{'title':'Paper B','paperId':B}]})
        default=self.task('export')
        self.assertFalse(default['params']['strictPagination'])
        self.assertEqual(default['stats']['graph']['requests'],0)
        strict=self.task('export',{'strictPagination':True})
        self.assertEqual(strict['status'],'completed')
        self.assertEqual(strict['stats']['graph']['newInternalEdges'],1)
        saved=self.request('/api/tasks/'+strict['id'])[1]
        self.assertEqual(saved['stats'],strict['stats'])
        self.assertNotIn('results',saved)
        self.assertEqual(self.request(f'/api/workspaces/{self.id}/export',{'strictPagination':'true'})[0],400)

    def test_full_pipeline_scores_then_threshold_export_and_download(self):
        self.imported();self.assertEqual(self.task('discover')['status'],'completed')
        self.request(f'/api/workspaces/{self.id}/prefilter',{'screeningScope':'expanded'})
        filtered=self.task('filter',{'researchQuestion':{'title':'Test label','summary':'Q'},'model':'gpt-6-luna','judgmentsPerPaper':3,'concurrency':2,'effort':'high'})
        self.assertEqual(filtered['status'],'completed')
        history=self.request('/api/history/'+filtered['id'])[1]
        self.assertEqual(len(history['results']),3)
        self.assertEqual(len(self.http.judgments),3)
        route = '/api/filter-scores/'+filtered['id']+'?workspaceId='
        self.assertEqual(self.request(route+self.id)[1]['scores'], {A:1,B:1,C:0})
        self.assertEqual(self.request(route+'another')[0], 400)
        self.assertTrue(all(p['n']==3 and p['reasoning_effort']=='high' for p in self.http.judgments))
        self.assertTrue(all(len(r['assessment']['candidates'])==3 for r in history['results']))
        self.assertTrue(all('relevant' not in r['assessment'] for r in history['results']))
        self.assertEqual(self.request(f'/api/workspaces/{self.id}/review',{'paperId':C,'accepted':True})[0],400)
        exported=self.task('export',{'filterLevel':'ai','includeDiscovered':True,'filterTaskId':filtered['id'],'relevanceThreshold':.5})
        self.assertEqual(exported['params']['relevanceThreshold'],.5)
        self.assertEqual(self.request('/api/tasks/'+exported['id'])[1]['params']['relevanceThreshold'],.5)
        self.assertEqual(exported['stats']['papers'],2)
        self.assertEqual(self.request('/api/exports/'+exported['id'],raw=True)[0],200)

    def test_export_metadata_filters_persist_and_control_downloaded_csv(self):
        self.http.records[B].update(publicationDate=None,abstract=None)
        self.task('import',{'papers':[{'title':'Paper A','paperId':A},{'title':'Paper B','paperId':B}]})
        self.request(f'/api/workspaces/{self.id}/prefilter',{'includeImported':True})
        self.assertEqual(self.task('filter',{'researchQuestion':{'title':'Test label','summary':'Test query'},'model':'gpt-6-luna'})['status'],'completed')
        params={'minCitations':1,'dateFrom':'2025-09-12','dateTo':'2025-09-12',
                'allowEmptyDate':True,'requireAbstract':False}
        first=self.task('export',params)
        self.assertEqual(first['stats']['papers'],2)
        second=self.task('export',{**params,'requireAbstract':True})
        self.assertEqual(second['stats']['papers'],1)
        saved=self.request('/api/tasks/'+second['id'])[1]
        for key,value in {**params,'requireAbstract':True}.items():
            self.assertEqual(saved['params'][key],value)
        status,content=self.request('/api/exports/'+second['id'],raw=True)
        self.assertEqual(status,200)
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            papers=list(csv.DictReader(io.StringIO(archive.read('papers.csv').decode('utf-8-sig'))))
        self.assertEqual([p['paperId'] for p in papers],[A])
        for invalid in ({'minCitations':-1},{'minCitations':True},{'minLastAuthorCitations':-1},
                        {'minLastAuthorCitations':True},{'minLastAuthorCitations':'100'},{'dateTo':'2025-02-30'},
                        {'dateFrom':'2026-01-01','dateTo':'2025-01-01'},
                        {'allowEmptyDate':'true'},{'requireAbstract':0}):
            with self.subTest(params=invalid):
                self.assertEqual(self.request(f'/api/workspaces/{self.id}/export',invalid)[0],400)

    def test_last_author_threshold_persists_over_http_and_filters_all_download_files(self):
        self.http.records[A]['authors'] = [{'authorId':'first'}, {'authorId':'last'}]
        self.http.records[B]['authors'] = [{'authorId':'last'}, {'authorId':'first'}]
        self.http.authors = {'last':{'authorId':'last','citationCount':1000},
                             'first':{'authorId':'first','citationCount':999}}
        self.task('import',{'papers':[{'title':'Paper A','paperId':A},{'title':'Paper B','paperId':B}]})
        self.request(f'/api/workspaces/{self.id}/prefilter',{'includeImported':True})
        self.assertEqual(self.task('filter',{'researchQuestion':{'title':'Test label','summary':'Test query'},'model':'gpt-6-luna'})['status'],'completed')
        task = self.task('export', {'minLastAuthorCitations':1000})
        self.assertEqual(task['status'], 'completed', task['error'])
        saved = self.request('/api/tasks/'+task['id'])[1]
        self.assertEqual(saved['params']['minLastAuthorCitations'], 1000)
        self.assertEqual(saved['stats']['authors']['passedPapers'], 1)
        paper = self.request('/api/workspaces/'+self.id)[1]['papers'][A]
        self.assertEqual(paper['lastAuthor'], {'authorId':'last','name':None,'citationCount':1000})
        status, content = self.request('/api/exports/'+task['id'], raw=True)
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            for name in ('papers.csv','papers_meta.csv'):
                papers = list(csv.DictReader(io.StringIO(archive.read(name).decode('utf-8-sig'))))
                self.assertEqual([p['paperId'] for p in papers], [A])
            self.assertEqual([p['paperId'] for p in json.loads(archive.read('papers_download.json'))], [A])
            self.assertEqual(list(csv.DictReader(io.StringIO(archive.read('citations.csv').decode('utf-8-sig')))), [])

    def test_export_before_any_resolved_import_and_download_before_completion_fail(self):
        self.assertEqual(self.request(f'/api/workspaces/{self.id}/export',{})[0],400)
        task=self.imported()
        self.assertEqual(self.request('/api/exports/'+task['id'])[0],400)
        self.assertEqual(self.request('/api/exports/'+'0'*32)[0],400)
        self.assertEqual(self.request('/api/exports/../../app_v2.py')[0],404)

    def test_imported_papers_without_a_label_cannot_be_forced_into_ai(self):
        self.imported()
        self.assertEqual(self.request(f'/api/workspaces/{self.id}/review',{'paperId':A,'accepted':False})[0],400)
        self.assertEqual(self.request(f'/api/workspaces/{self.id}/filter',{'query':'Q','model':'M','paperIds':[A]})[0],400)
        self.assertFalse(self.http.judgments)

    def test_global_import_scope_controls_actual_ai_requests_and_all_export_files(self):
        self.http.judgment_votes['Paper A']=[False]
        self.task('import',{'papers':[{'title':'Paper A','paperId':A},{'title':'Paper B','paperId':B}]})
        route=f'/api/workspaces/{self.id}/prefilter'
        self.assertEqual(self.request(route,{'groups':[{'minCitations':1}]})[0],200)
        status,workspace=self.request(route,{'includeImported':True})
        self.assertEqual(status,200)
        self.assertTrue(workspace['prefilter']['includeImported'])
        self.assertEqual(workspace['prefilter']['groups'][0]['minCitations'],1)
        self.assertEqual(self.task('export')['stats']['papers'],0,'Unscored imports cannot use the old default score of one')
        filtered=self.task('filter',{'researchQuestion':{'title':'Test label','summary':'Scope test'},'model':'gpt-6-luna','prefilter':{'includeImported':False}})
        self.assertEqual(filtered['status'],'completed',filtered['error'])
        self.assertEqual(filtered['params']['paperIds'],[A,B])
        self.assertEqual(len(self.http.judgments),2)
        papers=self.request('/api/workspaces/'+self.id)[1]['papers']
        self.assertEqual(papers[A]['relevance'],0)
        self.assertEqual(papers[B]['relevance'],1)
        checked=self.task('export',{'includeImported':False})
        self.assertTrue(checked['params']['includeImported'])
        self.assertEqual(checked['stats']['papers'],1)
        self.assertEqual(self.request(route,{'includeImported':False})[0],200)
        unchecked=self.task('export',{'relevanceThreshold':1})
        self.assertEqual(unchecked['stats']['papers'],2)
        for task,expected in ((checked,[B]),(unchecked,[A,B])):
            status,data=self.request('/api/exports/'+task['id'],raw=True)
            self.assertEqual(status,200)
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                for name in ('papers.csv','papers_meta.csv'):
                    rows=list(csv.DictReader(io.StringIO(archive.read(name).decode('utf-8-sig'))))
                    self.assertEqual([p['paperId'] for p in rows],expected)
                self.assertEqual([p['paperId'] for p in json.loads(archive.read('papers_download.json'))],expected)
        for value in ('true',1,None):
            self.assertEqual(self.request(route,{'includeImported':value})[0],400)
        self.assertFalse(self.request('/api/workspaces/'+self.id)[1]['prefilter']['includeImported'])

    def test_metadata_edit_persists_but_cannot_change_identity(self):
        self.imported()
        status,paper=self.request(f'/api/workspaces/{self.id}/metadata',{'paperId':A,'values':{'title':'Corrected','abstract':'Manual abstract','paperId':B}})
        self.assertEqual(status,200)
        self.assertEqual(paper['paperId'],A)
        self.assertEqual(paper['title'],'Corrected')
        self.assertEqual(self.request('/api/workspaces/'+self.id)[1]['papers'][A]['abstract'],'Manual abstract')


    def test_interval_persists_and_removed_cache_route_does_not_mutate_workspace(self):
        self.imported()
        self.assertEqual(self.request('/api/config')[1]['semanticScholarInterval'], 1.1)
        self.assertEqual(self.request('/api/settings', {'semanticScholarInterval':2.5})[1]['semanticScholarInterval'], 2.5)
        before = self.request('/api/workspaces/'+self.id)[1]
        self.assertEqual(self.request('/api/cache/clear', {})[0], 404)
        self.assertEqual(self.request('/api/workspaces/'+self.id)[1], before)
        self.assertEqual(self.request('/api/config')[1]['semanticScholarInterval'], 2.5)
        self.assertTrue(all('fieldQueries' not in paper for paper in before['papers'].values()))

    def test_cross_origin_and_invalid_host_requests_never_mutate_or_call_api(self):
        path=f'/api/workspaces/{self.id}/import'
        body={'papers':[{'title':'Paper A'}]}
        self.assertEqual(self.request(path,body,{'Origin':'https://example.org'})[0],400)
        self.assertEqual(self.request(path,body,{'Host':'evil.example'})[0],400)
        self.assertEqual(self.request('/api/workspaces/'+self.id,headers={'Host':'evil.example'})[0],400)
        self.assertEqual(self.http.calls,[])

    def test_filter_input_and_settings_validation(self):
        self.imported();self.task('discover')
        base={'researchQuestion':{'title':'Test label','summary':'Q'},'model':'M'}
        for key,value in [('concurrency',0),('judgmentsPerPaper',17),('concurrency',True),('effort','ultra'),('researchQuestion',{'summary':'Q','title':' '})]:
            with self.subTest(key=key,value=value):
                self.assertEqual(self.request(f'/api/workspaces/{self.id}/filter',{**base,key:value})[0],400)
        for value in (None,True,'0.5',-.1,1.1,float('nan'),float('inf')):
            self.assertEqual(self.request(f'/api/workspaces/{self.id}/export',{'relevanceThreshold':value})[0],400)
        for value in (None,True,'2',.5,float('nan')):
            self.assertEqual(self.request('/api/settings',{'semanticScholarInterval':value})[0],400)

    def test_failed_export_has_no_download_and_reports_error(self):
        self.imported()
        from tests_v2.test_api import error
        self.http.hook=lambda call:(_ for _ in ()).throw(error(503))
        exported=self.task('export')
        self.assertEqual(exported['status'],'failed')
        self.assertIn('HTTP 503',exported['error'])
        self.assertEqual(self.request('/api/exports/'+exported['id'])[0],400)

    def test_history_restore_and_delete_endpoints(self):
        self.imported();self.task('discover')
        task=self.task('filter',{'researchQuestion':{'title':'Test label','summary':'Q'},'model':'M'})
        self.assertEqual(self.request('/api/tasks?workspaceId='+self.id+'&kind=filter')[1][0]['id'],task['id'])
        self.assertEqual(self.request('/api/tasks/'+task['id']+'/restore',{})[0],200)
        self.assertEqual(self.request('/api/tasks/'+task['id']+'/delete',{})[0],200)
        self.assertEqual(self.request('/api/history/'+task['id'])[0],400)

    def test_structured_research_question_round_trip_and_label_stays_out_of_llm_context(self):
        self.imported();self.task('discover')
        question = {'title':'HTTP_LOCAL_LABEL_ONLY', 'summary':'研究长期记忆机制',
                    'inclusionCriteria':'支持跨任务记忆', 'nonCoreCriteria':'不要求开源',
                    'boundaryPrinciples':'不纳入单次任务上下文管理'}
        task = self.task('filter', {'researchQuestion':question, 'query':'FORGED_QUERY', 'model':'M'})
        self.assertEqual(task['status'], 'completed', task['error'])
        history = self.request('/api/history/'+task['id'])[1]
        self.assertEqual(history['params']['researchQuestion'], question)
        self.assertTrue(all(r['assessment']['researchQuestion'] == question for r in history['results']))
        for payload in self.http.judgments:
            context = json.dumps(payload['messages'], ensure_ascii=False)
            self.assertNotIn(question['title'], context)
            self.assertNotIn('FORGED_QUERY', context)
            self.assertIn(question['summary'], context)
        before = self.request('/api/workspaces/'+self.id)[1]
        self.assertEqual(self.request(f'/api/workspaces/{self.id}/filter', {
            'researchQuestion':{'summary':' ', 'title':'不能替代核心问题'}, 'query':'Q', 'model':'M'})[0], 400)
        self.assertEqual(self.request('/api/workspaces/'+self.id)[1], before)

