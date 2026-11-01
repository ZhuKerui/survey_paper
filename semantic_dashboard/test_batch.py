"""Batch import and resumable loading checks; no external API calls."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('dashboard_batch', Path(__file__).with_name('app.py'))
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db_patch = patch.object(app, 'DB', Path(self.temp.name) / 'test.sqlite3')
        self.db_patch.start()
        self.addCleanup(self.db_patch.stop)
        app.BATCHES.clear()

    def batch(self, csv='title\nAlpha\nBeta', load_all=True):
        batch = {'id': 'batch', 'created': 1, 'filename': 'papers.csv', 'status': 'running',
                 'sources': app.parse_csv(csv), 'loadAll': load_all, 'current': None}
        app.BATCHES['batch'] = batch
        return batch

    def test_csv_bom_and_chinese_columns(self):
        sources = app.parse_csv('\ufeff"简称","论文标题","论文链接"\r\n"Instruction Agent","Instruction Agent: Enhancing Agent with Expert Demonstration","https://arxiv.org/pdf/2509.07098"\r\n')
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0]['label'], 'Instruction Agent')
        self.assertEqual(sources[0]['url'], 'https://arxiv.org/pdf/2509.07098')
        self.assertEqual(sources[0]['row'], 2)

    def test_quoted_multiline_titles_separators_and_duplicate_rows(self):
        sources = app.parse_csv('\ufefftitle,label,url\r\n"A, B\nC",a,https://example.org\r\n"A, B\nC",b,\r\n\r\n')
        self.assertEqual(len(sources), 2)
        self.assertEqual(sources[0]['title'], 'A, B\nC')
        self.assertNotEqual(sources[0]['id'], sources[1]['id'])
        for delimiter in ('\t', ';'):
            self.assertEqual(app.parse_csv(f'title{delimiter}url\nA{delimiter}https://example.org')[0]['title'], 'A')

    def test_invalid_csv_and_size_limits(self):
        for text in ('', 'name\nA', 'title\n', 'title,label\n,x', 'title\n"unterminated', 'title\n' + 'x\n' * 1001):
            with self.subTest(text=text[:40]), self.assertRaises(ValueError):
                app.parse_csv(text)

    def test_identifier_matching_and_safe_title_fallback(self):
        self.assertEqual(app.paper_identifier('https://arxiv.org/pdf/1706.03762v2.pdf'), 'ARXIV:1706.03762')
        self.assertEqual(app.paper_identifier('https://arxiv.org/abs/cs/0310051v1'), 'ARXIV:cs/0310051')
        self.assertEqual(app.paper_identifier('https://doi.org/10.1234/test'), 'DOI:10.1234/test')
        self.assertIsNone(app.paper_identifier('https://arxiv.org.evil.example/pdf/1234'))
        source = app.parse_csv('title,url\nAlpha,https://arxiv.org/abs/1706.03762')[0]
        paper = {'paperId': 'a', 'title': 'Alpha'}
        with patch.object(app, 's2', return_value=paper) as upstream:
            self.assertEqual(app.resolve_source(source), (paper, [], 'matched'))
            self.assertIn('ARXIV%3A1706.03762', upstream.call_args.args[0])
        with patch.object(app, 's2', side_effect=[ValueError('上游 API HTTP 404'), {'data': [paper]}]):
            self.assertEqual(app.resolve_source(source)[0], paper)
        with patch.object(app, 's2', side_effect=ValueError('上游 API HTTP 429')) as upstream:
            with self.assertRaises(ValueError):
                app.resolve_source(source)
            self.assertEqual(upstream.call_count, 1)

    def test_no_silent_fuzzy_match_or_ambiguous_exact_match(self):
        source = app.parse_csv('title\nAttention: Is All You Need!')[0]
        exact = {'paperId': 'a', 'title': 'attention is all you need'}
        other = {'paperId': 'b', 'title': 'Different Attention Paper'}
        for candidates, expected in [([other], 'review'), ([exact, other], 'matched'),
                                     ([exact, {**exact, 'paperId': 'b'}], 'review'), ([], 'not_found')]:
            with self.subTest(expected=expected), patch.object(app, 's2', return_value={'data': candidates}):
                self.assertEqual(app.resolve_source(source)[2], expected)

    def test_all_pages_deduplicate_and_keep_per_source_directions(self):
        batch = self.batch()
        def upstream(path, params):
            if path == '/paper/search':
                return {'data': [{'paperId': params['query'].lower(), 'title': params['query']}]}
            field = 'citedPaper' if path.endswith('references') else 'citingPaper'
            return {'data': [{field: {'paperId': 'shared', 'title': 'Shared'}}, {field: None}, {field: {'paperId': None}}],
                    'next': 100 if params['offset'] == 0 else None}
        with patch.object(app, 's2', side_effect=upstream) as upstream_mock:
            app.run_batch('batch')
        self.assertEqual(batch['status'], 'completed')
        self.assertEqual(upstream_mock.call_count, 10)
        for source in batch['sources']:
            self.assertEqual([p['paperId'] for p in source['references']], ['shared'])
            self.assertEqual([p['paperId'] for p in source['citations']], ['shared'])
        app.BATCHES.clear()
        self.assertEqual(app.get_batch('batch'), batch)

    def test_partial_failure_does_not_block_other_sources_or_directions(self):
        batch = self.batch()
        def resolve(source):
            if source['title'] == 'Alpha':
                raise ValueError('matching failed')
            return {'paperId': 'b', 'title': 'Beta'}, [], 'matched'
        with patch.object(app, 'resolve_source', side_effect=resolve), patch.object(app, 'relations', side_effect=[
                ValueError('HTTP 429'), {'data': [{'paperId': 'c', 'title': 'C'}]}]):
            app.run_batch('batch')
        self.assertEqual(batch['status'], 'partial')
        self.assertEqual(batch['sources'][0]['match'], 'error')
        self.assertIn('references', batch['sources'][1]['errors'])
        self.assertEqual(batch['sources'][1]['citations'][0]['paperId'], 'c')

    def test_publisher_unavailable_direction_is_preserved_for_graph_exports(self):
        batch = self.batch('title\nAlpha')
        with patch.object(app, 's2', side_effect=[
            {'data': [{'paperId': 'a', 'title': 'Alpha'}]},
            {'data': None, 'citingPaperInfo': {'openAccessPdf': {'disclaimer': 'References elided by the publisher'}}},
            {'data': [{'citingPaper': {'paperId': 'b', 'title': 'Beta'}}]},
        ]):
            app.run_batch('batch')
        source = batch['sources'][0]
        self.assertEqual(batch['status'], 'partial')
        self.assertIn('出版方限制', source['unavailable']['references'])
        self.assertIn('references', source['errors'])
        self.assertIsNone(source['next']['references'])
        self.assertEqual(source['citations'][0]['paperId'], 'b')

    def test_cancellation_keeps_page_then_restart_resumes_cursor(self):
        batch = self.batch('title\nAlpha')
        def first_page(*_):
            batch['cancel'] = True
            return {'data': [{'paperId': 'x', 'title': 'X'}], 'next': 100}
        with patch.object(app, 'resolve_source', return_value=({'paperId': 'a', 'title': 'Alpha'}, [], 'matched')), patch.object(app, 'relations', side_effect=first_page) as fetch:
            app.run_batch('batch')
            self.assertEqual(fetch.call_count, 1)
        self.assertEqual(batch['status'], 'cancelled')
        self.assertEqual(batch['sources'][0]['next']['references'], 100)
        app.BATCHES.clear()
        restored = app.get_batch('batch')
        restored.update(cancel=False, status='running')
        app.BATCHES['batch'] = restored
        with patch.object(app, 'resolve_source') as resolve, patch.object(app, 'relations', return_value={'data': []}) as fetch:
            app.run_batch('batch')
            resolve.assert_not_called()
            self.assertEqual(fetch.call_args_list[0].args, ('a', 'references', 100))
            self.assertEqual(fetch.call_args_list[1].args, ('a', 'citations', 0))
        self.assertEqual(restored['status'], 'completed')
        self.assertEqual(restored['sources'][0]['references'][0]['paperId'], 'x')

    def test_limited_loading_restart_status_and_nonadvancing_cursor(self):
        batch = self.batch('title\nAlpha', load_all=False)
        with patch.object(app, 'resolve_source', return_value=({'paperId': 'a', 'title': 'Alpha'}, [], 'matched')), patch.object(app, 'relations', return_value={'data': [], 'next': 100}) as fetch:
            app.run_batch('batch')
            self.assertEqual(fetch.call_count, 2)
        self.assertEqual(batch['status'], 'paged')
        batch['status'] = 'running'
        app.save_batch('batch')
        app.BATCHES.clear()
        batch = app.get_batch('batch')
        self.assertEqual(batch['status'], 'interrupted')
        batch['status'] = 'running'
        app.BATCHES['batch'] = batch
        with patch.object(app, 'relations', return_value={'data': [], 'next': 100}):
            app.run_batch('batch')
        self.assertEqual(batch['status'], 'partial')
        self.assertIn('分页游标无效', batch['sources'][0]['errors']['references'])


if __name__ == '__main__':
    unittest.main()
