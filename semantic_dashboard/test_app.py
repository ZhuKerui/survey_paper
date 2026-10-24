import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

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
            self.assertEqual(result['status'], 'completed')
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


if __name__ == '__main__':
    unittest.main()
