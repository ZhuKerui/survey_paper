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

    def test_discovery_reports_stages_and_persisted_supplement_yield(self):
        self.imported()
        self.http.related_overrides[(A,'citations',C)] = {'abstract':None}
        task = self.task('discover')
        self.assertEqual(task['status'],'completed')
        self.assertEqual(task['progress']['phase'],'补齐元数据')
        self.assertEqual(task['stats']['metadata']['improved'],1)
        status,saved = self.request('/api/tasks/'+task['id'])
        self.assertEqual(status,200)
        self.assertEqual(saved['stats'],task['stats'])
        self.assertNotIn('results',saved,'Polling stays small')
        comparisons = self.request('/api/history/'+task['id'])[1]['results']
        self.assertEqual(comparisons[0]['filledFields'],['abstract'])
        tasks = self.request('/api/tasks?workspaceId='+self.id)[1]
        self.assertEqual(next(t for t in tasks if t['id']==task['id'])['stats'],task['stats'])

    def test_serves_v2_assets_and_hides_data_and_source_files(self):
        status,page=self.request('/',raw=True)
        self.assertEqual(status,200)
        self.assertIn('Paper Atlas v2'.encode(),page)
        self.assertNotIn(b'export-scope',page)
        self.assertIn('只判断引用发现的新论文'.encode(),page)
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
            self.assertEqual(archive.namelist(),['papers.csv','citations.csv'])
            self.assertIn(A.encode(),archive.read('papers.csv'))
            self.assertIn(b'100%',archive.read('papers.csv'))
        self.assertFalse(self.http.judgments)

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

    def test_full_pipeline_manual_review_and_download(self):
        self.imported();self.assertEqual(self.task('discover')['status'],'completed')
        filtered=self.task('filter',{'query':'Q','model':'gpt-6-luna','judgmentsPerPaper':3,'concurrency':2,'effort':'high'})
        self.assertEqual(filtered['status'],'completed')
        history=self.request('/api/history/'+filtered['id'])[1]
        self.assertEqual(len(history['results']),2)
        self.assertEqual(self.request(f'/api/workspaces/{self.id}/review',{'paperId':C,'accepted':True})[0],200)
        exported=self.task('export')
        self.assertEqual(exported['stats']['papers'],3)
        self.assertEqual(self.request('/api/exports/'+exported['id'],raw=True)[0],200)

    def test_export_before_any_resolved_import_and_download_before_completion_fail(self):
        self.assertEqual(self.request(f'/api/workspaces/{self.id}/export',{})[0],400)
        task=self.imported()
        self.assertEqual(self.request('/api/exports/'+task['id'])[0],400)
        self.assertEqual(self.request('/api/exports/'+'0'*32)[0],400)
        self.assertEqual(self.request('/api/exports/../../app_v2.py')[0],404)

    def test_imported_papers_cannot_be_rejected_or_forced_into_ai(self):
        self.imported()
        self.assertEqual(self.request(f'/api/workspaces/{self.id}/review',{'paperId':A,'accepted':False})[0],400)
        self.assertEqual(self.request(f'/api/workspaces/{self.id}/filter',{'query':'Q','model':'M','paperIds':[A]})[0],400)
        self.assertFalse(self.http.judgments)

    def test_metadata_edit_persists_but_cannot_change_identity(self):
        self.imported()
        status,paper=self.request(f'/api/workspaces/{self.id}/metadata',{'paperId':A,'values':{'title':'Corrected','abstract':'Manual abstract','paperId':B}})
        self.assertEqual(status,200)
        self.assertEqual(paper['paperId'],A)
        self.assertEqual(paper['title'],'Corrected')
        self.assertEqual(self.request('/api/workspaces/'+self.id)[1]['papers'][A]['abstract'],'Manual abstract')

    def test_interval_persists_and_clear_cache_preserves_workspace_and_history(self):
        self.imported()
        self.assertEqual(self.request('/api/config')[1]['semanticScholarInterval'],1.1)
        self.assertEqual(self.request('/api/settings',{'semanticScholarInterval':2.5})[1]['semanticScholarInterval'],2.5)
        before=self.request('/api/workspaces/'+self.id)[1]
        self.assertGreater(self.request('/api/cache/clear',{})[1]['cleared'],0)
        self.assertEqual(self.request('/api/workspaces/'+self.id)[1],before)
        self.assertEqual(self.request('/api/config')[1]['semanticScholarInterval'],2.5)

    def test_cross_origin_and_invalid_host_requests_never_mutate_or_call_api(self):
        path=f'/api/workspaces/{self.id}/import'
        body={'papers':[{'title':'Paper A'}]}
        self.assertEqual(self.request(path,body,{'Origin':'https://example.org'})[0],400)
        self.assertEqual(self.request(path,body,{'Host':'evil.example'})[0],400)
        self.assertEqual(self.request('/api/workspaces/'+self.id,headers={'Host':'evil.example'})[0],400)
        self.assertEqual(self.http.calls,[])

    def test_filter_input_and_settings_validation(self):
        self.imported();self.task('discover')
        base={'query':'Q','model':'M'}
        for key,value in [('concurrency',0),('judgmentsPerPaper',17),('concurrency',True),('effort','ultra'),('query','')]:
            with self.subTest(key=key,value=value):
                self.assertEqual(self.request(f'/api/workspaces/{self.id}/filter',{**base,key:value})[0],400)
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
        task=self.task('filter',{'query':'Q','model':'M'})
        self.assertEqual(self.request('/api/tasks?workspaceId='+self.id+'&kind=filter')[1][0]['id'],task['id'])
        self.assertEqual(self.request('/api/tasks/'+task['id']+'/restore',{})[0],200)
        self.assertEqual(self.request('/api/tasks/'+task['id']+'/delete',{})[0],200)
        self.assertEqual(self.request('/api/history/'+task['id'])[0],400)

