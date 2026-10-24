"""HTTP integration tests with isolated storage and mocked external APIs."""
import importlib.util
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

    def test_filter_deduplication_progress_and_saved_history(self):
        paper = {'paperId': 'p', 'title': 'Attention', 'abstract': None}
        with patch.object(app, 'judge', return_value={'relevant': True, 'reason': 'matches'}):
            status, result = self.request('/api/filter', {'papers': [paper, paper], 'query': 'attention', 'model': 'gpt-6-luna', 'seed': paper, 'scope': 'seed'})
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
        app.JOBS['busy'] = {'status': 'running'}
        self.assertEqual(self.request('/api/filter', payload)[0], 400)

    def test_cancel_and_restart_interruption(self):
        app.JOBS['cancel'] = {'status': 'running'}
        self.assertEqual(self.request('/api/cancel/cancel', {})[0], 200)
        self.assertTrue(app.JOBS['cancel']['cancel'])
        interrupted = {'id': 'old', 'created': 1, 'status': 'running', 'results': []}
        with app.db() as conn:
            conn.execute('INSERT INTO runs VALUES (?, ?, ?)', ('old', 1, json.dumps(interrupted)))
        _, history = self.request('/api/jobs')
        self.assertEqual(history[0]['status'], 'interrupted')

    def test_upstream_failure_is_visible_not_empty_results(self):
        with patch.object(app, 's2', side_effect=ValueError('上游 API HTTP 429')):
            status, result = self.request('/api/search?query=attention')
            self.assertEqual(status, 400)
            self.assertIn('429', result['error'])
            self.assertNotIn('data', result)


if __name__ == '__main__':
    unittest.main()
