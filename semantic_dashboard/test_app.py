import importlib.util
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

spec = importlib.util.spec_from_file_location('dashboard', Path(__file__).with_name('app.py'))
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)


class DashboardTests(unittest.TestCase):
    def test_structured_verdict_and_missing_abstract(self):
        response = {'status': 'completed', 'output': [{'content': [{'type': 'output_text', 'text': '{"relevant":false,"reason":"缺少摘要，标题不足以支持匹配"}'}]}]}
        with patch.object(app, 'openai', return_value=response) as request:
            answer = app.judge({'title': 'Memory', 'abstract': None}, 'GUI agent memory', 'gpt-6-luna')
        self.assertIs(answer['relevant'], False)
        payload = request.call_args.args[1]
        self.assertEqual(payload['model'], 'gpt-6-luna')
        self.assertIsNone(json.loads(payload['input'])['abstract'])
        self.assertFalse(payload['store'])
        self.assertNotIn('reasoning', payload)

    def test_explicit_effort_and_unsupported_setting(self):
        response = {'status': 'completed', 'output': [{'content': [{'type': 'output_text', 'text': '{"relevant":true,"reason":"matches"}'}]}]}
        with patch.object(app, 'openai', return_value=response) as request:
            app.judge({'title': 'T'}, 'Q', 'M', 'high')
        self.assertEqual(request.call_args.args[1]['reasoning'], {'effort': 'high'})
        with patch.object(app, 'openai', side_effect=ValueError('上游 API HTTP 400')) as request:
            with self.assertRaisesRegex(ValueError, 'thinking effort'):
                app.judge({'title': 'T'}, 'Q', 'M', 'max')
            self.assertEqual(request.call_count, 1)

    def test_incomplete_not_a_negative_verdict(self):
        with patch.object(app, 'openai', return_value={'status': 'incomplete'}):
            with self.assertRaises(ValueError):
                app.judge({'title': 'T'}, 'Q', 'gpt-6-luna')

    def test_partial_failures_and_persistence(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(app, 'DB', Path(directory)/'test.sqlite3'):
            app.JOBS['test'] = {'id': 'test', 'created': 1, 'status': 'running', 'results': [], 'total': 2}
            with patch.object(app, 'judge', side_effect=[ValueError('temporary failure'), {'relevant': True, 'reason': 'matches'}]):
                app.run_filter('test', [{'paperId': 'a'}, {'paperId': 'b'}], 'Q', 'gpt-6-luna')
            result = app.JOBS.pop('test')
            self.assertEqual(result['status'], 'partial')
            self.assertIsNone(result['results'][0]['relevant'])
            self.assertTrue(result['results'][1]['relevant'])
            with app.db() as conn:
                saved = json.loads(conn.execute('SELECT value FROM runs').fetchone()[0])
            self.assertEqual(saved, result)

    def test_cancel_before_next_paper(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(app, 'DB', Path(directory)/'test.sqlite3'):
            app.JOBS['cancel'] = {'id': 'cancel', 'created': 1, 'status': 'running', 'results': [], 'cancel': True}
            with patch.object(app, 'judge') as judge:
                app.run_filter('cancel', [{'paperId': 'a'}], 'Q', 'M')
                judge.assert_not_called()
            self.assertEqual(app.JOBS.pop('cancel')['status'], 'cancelled')

    def test_s2_cache_avoids_second_request(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(app, 'DB', Path(directory)/'test.sqlite3'):
            with patch.object(app, 'remote', return_value={'data': []}) as request:
                app.s2('/paper/search', {'query': 'test'})
                app.s2('/paper/search', {'query': 'test'})
                self.assertEqual(request.call_count, 1)

    def test_legacy_all_failed_history_is_not_a_negative_result(self):
        job = {'status': 'completed', 'total': 2, 'results': [
            {'paper': {'paperId': 'a'}, 'relevant': None, 'reason': 'HTTP 429', 'error': True},
            {'paper': {'paperId': 'b'}, 'relevant': None, 'reason': 'HTTP 429', 'error': True},
        ]}
        snapshot = app.filter_snapshot(job)
        self.assertEqual(snapshot['status'], 'failed')
        self.assertEqual(snapshot['stats'], {'matched': 0, 'unmatched': 0, 'judged': 0, 'failed': 2, 'pending': 0})
        self.assertEqual(job['status'], 'completed', 'Original historical evidence must stay unchanged')

    def test_all_temporary_failures_mark_run_failed(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(app, 'DB', Path(directory)/'test.sqlite3'):
            app.JOBS['all-failed'] = {'id': 'all-failed', 'created': 1, 'status': 'running', 'results': [], 'total': 2}
            with patch.object(app, 'judge', side_effect=ValueError('temporary failure')):
                app.run_filter('all-failed', [{'paperId': 'a'}, {'paperId': 'b'}], 'Q', 'M')
            job = app.JOBS.pop('all-failed')
        self.assertEqual(job['status'], 'failed')
        self.assertEqual(job['stats']['judged'], 0)
        self.assertEqual(job['stats']['failed'], 2)

    def test_publisher_withheld_relations_are_unavailable_not_zero(self):
        for kind, field in [('references', 'citingPaperInfo'), ('citations', 'citedPaperInfo')]:
            response = {'data': None, field: {'openAccessPdf': {'disclaimer': "Fields elided by the publisher: {'references'}"}}}
            page = app.relation_page(response, kind)
            self.assertEqual(page['data'], [])
            self.assertIsNone(page['next'])
            self.assertTrue(page['unavailable'])
            self.assertIn('出版方限制', page['warning'])
            self.assertIsNone(response['data'], 'Keep original upstream response evidence intact')

    def test_null_without_metadata_is_also_explicitly_unavailable(self):
        page = app.relation_page({'data': None}, 'references')
        self.assertTrue(page['unavailable'])
        self.assertIn('不能视为没有引用关系', page['warning'])
        self.assertNotIn('unavailable', app.relation_page({'data': []}, 'references'))

    def test_malformed_relation_payload_is_not_silently_empty(self):
        for response in (None, {}, {'data': 'invalid'}):
            with self.subTest(response=response), self.assertRaisesRegex(ValueError, '响应格式无效'):
                app.relation_page(response, 'references')
        page = app.relation_page({'data': [None, {}, {'citedPaper': 'invalid'}, {'citedPaper': {'paperId': 'a'}}]}, 'references')
        self.assertEqual(page['data'], [{'paperId': 'a'}])


class RemoteErrorTests(unittest.TestCase):
    def http_error(self, code='rate_limit_exceeded', headers=None, body=None):
        payload = body if body is not None else {'error': {'code': code, 'type': 'insufficient_quota', 'message': 'SECRET_CREDENTIAL_MUST_NOT_LEAK'}}
        return HTTPError('https://example.invalid', 429, 'Too many requests', headers or {}, io.BytesIO(json.dumps(payload).encode()))

    def test_quota_errors_never_retry_and_do_not_expose_raw_messages(self):
        for code in app.QUOTA_ERRORS:
            with self.subTest(code=code), patch.object(app, 'urlopen', side_effect=self.http_error(code)) as request, patch.object(app.time, 'sleep') as sleep:
                with self.assertRaises(app.UpstreamAPIError) as caught:
                    app.remote('https://example.invalid')
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(request.call_count, 1)
                sleep.assert_not_called()
                self.assertNotIn('SECRET', str(caught.exception))

    def test_unknown_billing_code_falls_back_to_safe_quota_type(self):
        with patch.object(app, 'urlopen', side_effect=self.http_error('unknown_billing_detail')) as request, patch.object(app.time, 'sleep'):
            with self.assertRaises(app.UpstreamAPIError) as caught:
                app.remote('https://example.invalid')
        self.assertEqual(caught.exception.code, 'insufficient_quota')
        self.assertEqual(request.call_count, 1)

    def test_temporary_rate_limit_retries_with_bounded_backoff(self):
        errors = [self.http_error(body={'error': {'code': 'rate_limit_exceeded', 'type': 'rate_limit_error'}}) for _ in range(4)]
        with patch.object(app, 'urlopen', side_effect=errors) as request, patch.object(app.time, 'sleep') as sleep:
            with self.assertRaises(app.UpstreamAPIError) as caught:
                app.remote('https://example.invalid')
        self.assertEqual(caught.exception.code, 'rate_limit_exceeded')
        self.assertEqual(request.call_count, 4)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [2, 4, 8])

    def test_long_retry_after_does_not_trigger_an_early_retry(self):
        error = self.http_error(headers={'Retry-After': '120'}, body={'error': {'code': 'slow_down'}})
        with patch.object(app, 'urlopen', side_effect=error) as request, patch.object(app.time, 'sleep') as sleep:
            with self.assertRaises(app.UpstreamAPIError) as caught:
                app.remote('https://example.invalid')
        self.assertEqual(request.call_count, 1)
        sleep.assert_not_called()
        self.assertIn('120 秒', str(caught.exception))


class ParallelFilterTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        db_patch = patch.object(app, 'DB', Path(directory.name) / 'test.sqlite3')
        db_patch.start()
        self.addCleanup(db_patch.stop)
        app.JOBS.clear()
        self.papers = [{'paperId': str(i), 'title': str(i)} for i in range(9)]
        app.JOBS['parallel'] = {'id': 'parallel', 'created': 1, 'status': 'running', 'results': [],
                                'total': 9, 'effort': 'high', 'concurrency': 3}

    def test_parallel_bound_full_coverage_and_persisted_settings(self):
        barrier = threading.Barrier(3)
        lock = threading.Lock()
        active, peak = 0, 0
        def judge(paper, query, model, effort):
            nonlocal active, peak
            self.assertEqual(effort, 'high')
            with lock:
                active += 1
                peak = max(peak, active)
            try:
                barrier.wait(timeout=3)
                return {'relevant': True, 'reason': paper['title']}
            finally:
                with lock:
                    active -= 1
        with patch.object(app, 'judge', side_effect=judge) as request:
            app.run_filter('parallel', self.papers, 'Q', 'M')
        job = app.JOBS['parallel']
        self.assertEqual(peak, 3)
        self.assertEqual(request.call_count, 9)
        self.assertEqual(len({r['paper']['paperId'] for r in job['results']}), 9)
        self.assertTrue(all(r['relevant'] for r in job['results']))
        self.assertEqual(job['status'], 'completed')
        with app.db() as conn:
            saved = json.loads(conn.execute('SELECT value FROM runs').fetchone()[0])
        self.assertEqual(saved, job)
        self.assertEqual(saved['effort'], 'high')
        self.assertEqual(saved['concurrency'], 3)

    def test_cancel_or_delete_stops_new_work_and_never_recreates_history(self):
        for delete in (False, True):
            with self.subTest(delete=delete):
                job = {'id': 'parallel', 'created': 1, 'status': 'running', 'results': [], 'total': 9, 'concurrency': 3}
                app.JOBS['parallel'] = job
                app.save_filter('parallel')
                entered, release = threading.Event(), threading.Event()
                count = 0
                def judge(*_):
                    nonlocal count
                    with app.LOCK:
                        count += 1
                        if count == 3:
                            entered.set()
                    self.assertTrue(release.wait(3))
                    return {'relevant': True, 'reason': 'match'}
                with patch.object(app, 'judge', side_effect=judge):
                    thread = threading.Thread(target=app.run_filter, args=('parallel', self.papers, 'Q', 'M'))
                    thread.start()
                    try:
                        self.assertTrue(entered.wait(2))
                        if delete:
                            self.assertTrue(app.delete_filter('parallel')['cancelling'])
                            app.save_filter('parallel')
                        else:
                            with app.LOCK:
                                job['cancel'] = True
                    finally:
                        release.set()
                        thread.join(5)
                self.assertFalse(thread.is_alive())
                self.assertEqual(count, 3)
                with app.db() as conn:
                    rows = conn.execute('SELECT value FROM runs WHERE id=?', ('parallel',)).fetchall()
                if delete:
                    self.assertNotIn('parallel', app.JOBS)
                    self.assertEqual(rows, [])
                else:
                    self.assertEqual(job['status'], 'cancelled')
                    self.assertEqual(len(job['results']), 3)

    def test_invalid_model_setting_stops_all_workers(self):
        barrier = threading.Barrier(3)
        def judge(*_):
            barrier.wait(timeout=3)
            raise ValueError('上游 API HTTP 400')
        with patch.object(app, 'judge', side_effect=judge) as request:
            app.run_filter('parallel', self.papers, 'Q', 'M')
        self.assertEqual(request.call_count, 3)
        job = app.JOBS['parallel']
        self.assertEqual(job['status'], 'failed')
        self.assertEqual(len(job['results']), 3)
        self.assertTrue(all(r['error'] and r['relevant'] is None for r in job['results']))

    def test_quota_exhaustion_stops_claiming_more_papers(self):
        barrier = threading.Barrier(3)
        def judge(*_):
            barrier.wait(timeout=3)
            raise app.UpstreamAPIError(429, 'credit_balance_exhausted')
        with patch.object(app, 'judge', side_effect=judge) as request:
            app.run_filter('parallel', self.papers, 'Q', 'M')
        job = app.JOBS['parallel']
        self.assertEqual(request.call_count, 3)
        self.assertEqual(job['status'], 'failed')
        self.assertEqual(job['stats']['pending'], 6)
        self.assertEqual(job['stats']['judged'], 0)
        self.assertEqual(job['stats']['failed'], 3)
        self.assertIn('预付额度已耗尽', job['error'])
        self.assertTrue(all(r['errorCode'] == 'credit_balance_exhausted' for r in job['results']))


if __name__ == '__main__':
    unittest.main()
