"""HTTP integration tests with isolated storage and mocked external APIs."""
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
import zipfile
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

spec = importlib.util.spec_from_file_location('dashboard_http', Path(__file__).with_name('app.py'))
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(app, 'DB', Path(self.temp.name) / 'test.sqlite3')
        self.db_patch.start()
        self.env = patch.dict(os.environ, {'OPENAI_API_KEY': 'test-only'})
        self.env.start()
        app.JOBS.clear()
        app.BATCHES.clear()
        self.server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.env.stop()
        self.db_patch.stop()
        self.temp.cleanup()

    def request(self, path, body=None, headers=None):
        req = Request(self.base + path, data=None if body is None else json.dumps(body).encode(), headers={'Content-Type': 'application/json', **(headers or {})})
        try:
            with urlopen(req, timeout=5) as response:
                return response.status, json.load(response)
        except HTTPError as exc:
            with exc:
                return exc.code, json.load(exc)

    def test_static_page_and_no_data_directory_exposure(self):
        with urlopen(self.base) as response:
            self.assertIn(b'Paper Atlas', response.read())
        self.assertEqual(self.request('/data/dashboard.sqlite3')[0], 404)

    def test_search_pagination_and_empty_query(self):
        with patch.object(app, 's2', return_value={'data': [], 'next': 20, 'total': 100}) as upstream:
            status, result = self.request('/api/search?query=attention&offset=10')
            self.assertEqual(status, 200)
            self.assertEqual(result['next'], 20)
            self.assertEqual(upstream.call_args.args[1]['offset'], 10)
        self.assertEqual(self.request('/api/search?query=')[0], 400)

    def test_relation_direction_null_records_and_pagination(self):
        paper = {'paperId': 'p', 'title': 'Paper', 'abstract': None, 'url': 'https://example.org'}
        for kind, field in [('references', 'citedPaper'), ('citations', 'citingPaper')]:
            with self.subTest(kind=kind), patch.object(app, 's2', return_value={'data': [{field: paper}, {field: None}, {field: {'paperId': None}}], 'next': 100}):
                status, result = self.request(f'/api/relations?id=seed&kind={kind}')
                self.assertEqual(status, 200)
                self.assertEqual(result['data'], [paper])
                self.assertEqual(result['next'], 100)
        self.assertEqual(self.request('/api/relations?id=seed&kind=invalid')[0], 400)

    def test_graph_reference_ids_pagination_and_minimal_fields(self):
        data = {'data': [{'citedPaper': {'paperId': 'b'}}, {'citedPaper': {'paperId': 'b'}},
                         {'citedPaper': None}, {'citedPaper': {'paperId': None}}], 'next': 1100}
        with patch.object(app, 's2', return_value=data) as upstream:
            status, result = self.request('/api/reference-ids?id=seed&offset=100')
        self.assertEqual(status, 200)
        self.assertEqual(result, {'data': ['b'], 'next': 1100})
        self.assertEqual(upstream.call_args.args, ('/paper/seed/references', {'fields': 'paperId', 'offset': 100, 'limit': 1000}))
        self.assertEqual(self.request('/api/reference-ids')[0], 400)
        with patch.object(app, 's2', side_effect=ValueError('HTTP 429')):
            self.assertEqual(self.request('/api/reference-ids?id=seed')[0], 400)

    def test_graph_null_data_response_reports_unavailable_instead_of_crashing(self):
        response = {'data': None, 'citingPaperInfo': {'title': 'Learning from Demonstration',
                    'openAccessPdf': {'disclaimer': "Fields elided by the publisher: {'references'}"}}}
        with patch.object(app, 's2', return_value=response):
            status, page = self.request('/api/reference-ids?id=seed')
            self.assertEqual(status, 200)
            self.assertEqual(page['data'], [])
            self.assertIsNone(page['next'])
            self.assertTrue(page['unavailable'])
            self.assertIn('出版方限制', page['warning'])
            status, page = self.request('/api/relations?id=seed&kind=references')
            self.assertEqual(status, 200)
            self.assertTrue(page['unavailable'])

    def test_export_zip_contains_both_csv_files_and_preserves_bytes(self):
        body = {'papersCsv': '\ufeff"简称","论文标题","论文链接"\r\n"A","Title, 中文","https://example.org/a"\r\n',
                'citationsCsv': '\ufeffsource,target\r\nA,B\r\nA,C\r\nB,C\r\n'}
        request = Request(self.base + '/api/export', data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'})
        with urlopen(request) as response:
            self.assertEqual(response.headers['Content-Type'], 'application/zip')
            self.assertIn('attachment', response.headers['Content-Disposition'])
            with zipfile.ZipFile(io.BytesIO(response.read())) as archive:
                self.assertEqual(archive.namelist(), ['papers.csv', 'citations.csv'])
                self.assertEqual(archive.read('papers.csv'), body['papersCsv'].encode('utf-8'))
                self.assertEqual(archive.read('citations.csv'), body['citationsCsv'].encode('utf-8'))
        self.assertEqual(self.request('/api/export', {})[0], 400)
        self.assertEqual(self.request('/api/export', body, {'Origin': 'https://example.org'})[0], 400)

    def test_export_zip_preserves_optional_missing_graph_data_report(self):
        body = {'papersCsv': '\ufeff简称,论文标题,论文链接\r\nA,Alpha,https://example.org\r\n',
                'citationsCsv': '\ufeffsource,target\r\n',
                'warningsCsv': '\ufeffpaperId,简称,论文标题,原因\r\na,A,Alpha,出版方限制\r\n'}
        request = Request(self.base + '/api/export', data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'})
        with urlopen(request) as response, zipfile.ZipFile(io.BytesIO(response.read())) as archive:
            self.assertEqual(archive.namelist(), ['papers.csv', 'citations.csv', 'citation_graph_warnings.csv'])
            self.assertEqual(archive.read('citation_graph_warnings.csv'), body['warningsCsv'].encode('utf-8'))
        self.assertEqual(self.request('/api/export', {**body, 'warningsCsv': []})[0], 400)

    def test_filter_deduplication_progress_and_saved_history(self):
        paper = {'paperId': 'p', 'title': 'Attention', 'abstract': None}
        with patch.object(app, 'judge', return_value={'relevant': True, 'reason': 'matches'}):
            status, result = self.request('/api/filter', {'papers': [paper, paper], 'query': 'attention', 'model': 'gpt-6-luna', 'seed': paper, 'scope': 'seed', 'effort': 'high', 'concurrency': 3})
            self.assertEqual(status, 200)
            job_id = result['id']
            for _ in range(100):
                _, job = self.request('/api/jobs/' + job_id)
                if job['status'] == 'completed':
                    break
                time.sleep(.01)
            self.assertEqual(job['status'], 'completed')
            self.assertEqual(job['total'], 1)
            self.assertEqual(len(job['results']), 1)
            self.assertEqual(job['seed'], paper)
            self.assertEqual(job['scope'], 'seed')
            self.assertEqual(job['effort'], 'high')
            self.assertEqual(job['concurrency'], 3)
            self.assertTrue(job['results'][0]['relevant'])
            _, history = self.request('/api/jobs')
            self.assertEqual(history[0]['id'], job_id)
            # In-memory state gone: persisted completed run remains available.
            app.JOBS.clear()
            _, history = self.request('/api/jobs')
            self.assertEqual(history[0]['status'], 'completed')

    def test_cross_origin_filter_is_rejected_without_llm_call(self):
        with patch.object(app, 'judge') as judge:
            status, result = self.request('/api/filter', {}, {'Origin': 'https://example.org'})
            self.assertEqual(status, 400)
            self.assertIn('Cross-origin', result['error'])
            judge.assert_not_called()

    def test_filter_validation_and_single_active_job(self):
        payload = {'papers': [{'paperId': 'p', 'title': 'T'}], 'query': 'Q', 'model': 'M'}
        self.assertEqual(self.request('/api/filter', {**payload, 'papers': []})[0], 400)
        self.assertEqual(self.request('/api/filter', {**payload, 'query': ''})[0], 400)
        for value in (0, 17, -1, 1.5, '2', True, None):
            self.assertEqual(self.request('/api/filter', {**payload, 'concurrency': value})[0], 400)
        for value in ('ultra', '', [], None):
            self.assertEqual(self.request('/api/filter', {**payload, 'effort': value})[0], 400)
        app.JOBS['busy'] = {'status': 'running'}
        self.assertEqual(self.request('/api/filter', payload)[0], 400)

    def test_delete_completed_and_restarted_history(self):
        for in_memory in (False, True):
            job = {'id': 'remove', 'created': 1, 'status': 'completed', 'results': []}
            with app.db() as conn:
                conn.execute('INSERT INTO runs VALUES (?, ?, ?)', ('remove', 1, json.dumps(job)))
            if in_memory:
                app.JOBS['remove'] = job
            status, result = self.request('/api/jobs/remove/delete', {})
            self.assertEqual(status, 200)
            self.assertFalse(result['cancelling'])
            self.assertEqual(self.request('/api/jobs')[1], [])
            self.assertEqual(self.request('/api/jobs/remove')[0], 400)
            self.assertNotIn('remove', app.JOBS)
            with app.db() as conn:
                self.assertEqual(conn.execute('SELECT count(*) FROM runs').fetchone()[0], 0)
        self.assertEqual(self.request('/api/jobs/remove/delete', {})[0], 400)
        self.assertEqual(self.request('/api/jobs/remove/delete', {}, {'Origin': 'https://example.org'})[0], 400)

    def test_delete_running_filter_hides_history_and_drains_requests(self):
        entered, release = threading.Event(), threading.Event()
        def judge(*_):
            entered.set()
            release.wait(3)
            return {'relevant': True, 'reason': 'match'}
        payload = {'papers': [{'paperId': str(i), 'title': str(i)} for i in range(5)], 'query': 'Q', 'model': 'M'}
        with patch.object(app, 'judge', side_effect=judge) as request:
            status, result = self.request('/api/filter', payload)
            self.assertEqual(status, 200)
            job_id = result['id']
            try:
                self.assertTrue(entered.wait(2))
                status, deleted = self.request(f'/api/jobs/{job_id}/delete', {})
                self.assertEqual(status, 200)
                self.assertTrue(deleted['cancelling'])
                self.assertEqual(self.request('/api/jobs')[1], [])
                self.assertEqual(self.request('/api/jobs/' + job_id)[0], 400)
                self.assertEqual(self.request('/api/filter', payload)[0], 400)
            finally:
                release.set()
            for _ in range(200):
                with app.LOCK:
                    done = job_id not in app.JOBS
                if done:
                    break
                time.sleep(.01)
            self.assertTrue(done)
            self.assertEqual(request.call_count, 1)
        self.assertEqual(self.request('/api/jobs')[1], [])

    def test_cancel_and_restart_interruption(self):
        app.JOBS['cancel'] = {'status': 'running'}
        self.assertEqual(self.request('/api/cancel/cancel', {})[0], 200)
        self.assertTrue(app.JOBS['cancel']['cancel'])
        interrupted = {'id': 'old', 'created': 1, 'status': 'running', 'results': []}
        with app.db() as conn:
            conn.execute('INSERT INTO runs VALUES (?, ?, ?)', ('old', 1, json.dumps(interrupted)))
        _, history = self.request('/api/jobs')
        self.assertEqual(history[0]['status'], 'interrupted')

    def test_legacy_failed_run_is_reported_accurately_without_rewriting_history(self):
        original = {'id': 'old-failure', 'created': 1, 'status': 'completed', 'total': 1,
                    'results': [{'paper': {'paperId': 'a'}, 'relevant': None, 'error': True, 'reason': 'HTTP 429'}]}
        with app.db() as conn:
            conn.execute('INSERT INTO runs VALUES (?, ?, ?)', ('old-failure', 1, json.dumps(original)))
        _, history = self.request('/api/jobs')
        self.assertEqual(history[0]['status'], 'failed')
        self.assertEqual(history[0]['stats']['judged'], 0)
        self.assertEqual(history[0]['stats']['failed'], 1)
        with app.db() as conn:
            stored = json.loads(conn.execute('SELECT value FROM runs WHERE id=?', ('old-failure',)).fetchone()[0])
        self.assertEqual(stored, original)

    def test_upstream_failure_is_visible_not_empty_results(self):
        with patch.object(app, 's2', side_effect=ValueError('上游 API HTTP 429')):
            status, result = self.request('/api/search?query=attention')
            self.assertEqual(status, 400)
            self.assertIn('429', result['error'])
            self.assertNotIn('data', result)

    def wait_batch(self, batch_id):
        for _ in range(200):
            status, batch = self.request('/api/batches/' + batch_id)
            self.assertEqual(status, 200)
            if batch['status'] != 'running':
                return batch
            time.sleep(.01)
        self.fail('Batch did not finish')

    def test_batch_import_persistence_and_filter_context(self):
        paper = {'paperId': 'a', 'title': 'Alpha'}
        shared = {'paperId': 'shared', 'title': 'Shared'}
        with patch.object(app, 'resolve_source', return_value=(paper, [], 'matched')), patch.object(app, 'relations', return_value={'data': [shared]}):
            status, result = self.request('/api/batches/import', {'filename': 'papers.csv', 'csv': '\ufeff简称,论文标题\nA,Alpha\nB,Alpha'})
            self.assertEqual(status, 200)
            batch = self.wait_batch(result['id'])
        self.assertEqual(batch['status'], 'completed')
        self.assertEqual(len(batch['sources']), 2)
        self.assertEqual(batch['sources'][0]['references'], [shared])
        self.assertEqual(batch['sources'][1]['citations'], [shared])
        context = {'batchId': batch['id'], 'filename': 'papers.csv', 'browse': 'merged', 'sourceId': '1', 'label': '合并去重'}
        with patch.object(app, 'judge', return_value={'relevant': True, 'reason': 'match'}):
            _, started = self.request('/api/filter', {'papers': [shared, shared], 'query': 'Q', 'model': 'M', 'scope': 'all', 'context': context})
            for _ in range(200):
                _, job = self.request('/api/jobs/' + started['id'])
                if job['status'] != 'running':
                    break
                time.sleep(.01)
        self.assertEqual(job['total'], 1)
        self.assertEqual(job['context'], context)
        app.JOBS.clear()
        app.BATCHES.clear()
        self.assertEqual(self.request('/api/batches/' + batch['id'])[1], batch)
        self.assertEqual(self.request('/api/batches')[1][0]['filename'], 'papers.csv')
        self.assertEqual(self.request('/api/jobs')[1][0]['context'], context)

    def test_batch_manual_candidate_match_and_validation(self):
        paper = {'paperId': 'a', 'title': 'Possible Match'}
        with patch.object(app, 'resolve_source', return_value=(None, [paper], 'review')):
            _, result = self.request('/api/batches/import', {'csv': 'title\nAlpha'})
            batch = self.wait_batch(result['id'])
        self.assertEqual(batch['status'], 'partial')
        self.assertEqual(self.request(f"/api/batches/{batch['id']}/match", {'sourceId': '1', 'paperId': 'wrong'})[0], 400)
        with patch.object(app, 'relations', return_value={'data': []}):
            status, _ = self.request(f"/api/batches/{batch['id']}/match", {'sourceId': '1', 'paperId': 'a'})
            self.assertEqual(status, 200)
            matched = self.wait_batch(batch['id'])
        self.assertEqual(matched['status'], 'completed')
        self.assertEqual(matched['sources'][0]['paper'], paper)
        for body in ({}, {'csv': 'wrong\nA'}, {'csv': 'title\n'}):
            self.assertEqual(self.request('/api/batches/import', body)[0], 400)
        self.assertEqual(self.request('/api/batches/import', {'csv': 'title\nA'}, {'Origin': 'https://example.org'})[0], 400)

    def test_batch_stop_single_worker_and_resume_after_restart(self):
        entered, release = threading.Event(), threading.Event()
        def page(*_):
            entered.set()
            release.wait(5)
            return {'data': [{'paperId': 'x', 'title': 'X'}], 'next': 100}
        with patch.object(app, 'resolve_source', return_value=({'paperId': 'a', 'title': 'Alpha'}, [], 'matched')), patch.object(app, 'relations', side_effect=page):
            _, result = self.request('/api/batches/import', {'csv': 'title\nAlpha'})
            self.assertTrue(entered.wait(2))
            try:
                self.assertEqual(self.request('/api/batches/import', {'csv': 'title\nBeta'})[0], 400)
                self.assertEqual(self.request(f"/api/batches/{result['id']}/cancel", {})[0], 200)
            finally:
                release.set()
            batch = self.wait_batch(result['id'])
        self.assertEqual(batch['status'], 'cancelled')
        app.BATCHES.clear()
        with patch.object(app, 'relations', return_value={'data': []}) as fetch:
            self.assertEqual(self.request(f"/api/batches/{result['id']}/resume", {'loadAll': True})[0], 200)
            restored = self.wait_batch(result['id'])
        self.assertEqual(restored['status'], 'completed')
        self.assertEqual(fetch.call_args_list[0].args, ('a', 'references', 100))
        self.assertEqual(restored['sources'][0]['references'][0]['paperId'], 'x')


if __name__ == '__main__':
    unittest.main()
