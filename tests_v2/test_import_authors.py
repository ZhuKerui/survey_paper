"""Import endpoint author identities, metrics and resumable completion."""
import json
import unittest
from unittest.mock import patch

from tests_v2.support import Harness, A, B, C, D, E, record, APIClient
from tests_v2.test_api import error
from paper_atlas_v2 import Paper
from paper_atlas_v2.storage import Store
from paper_atlas_v2.workflow import Service


class ImportAuthorTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.close)

    def authors(self, pid, *ids):
        self.h.http.records[pid]['authors'] = [
            {'authorId':identifier, 'name':'Author ' + str(identifier)} for identifier in ids]
        for index, identifier in enumerate(ids):
            if identifier:
                self.h.http.authors[identifier] = {'authorId':identifier, 'citationCount':100 + index}

    def author_calls(self):
        return [call for call in self.h.http.calls if call['path'] == '/author/batch']

    def restart(self):
        self.h.store = Store(self.h.store.path)
        self.h.client = APIClient(self.h.store, self.h.limiter, self.h.http, self.h.clock.sleep,
                                  clock=self.h.clock.time)
        self.h.service = Service(self.h.store, self.h.client, self.h.root/'exports')

    def test_title_import_records_first_and_last_only_and_persists_zero(self):
        self.authors(A, 'first', 'middle', 'last')
        self.h.http.authors['first']['citationCount'] = 0
        task = self.h.run('import', {'papers':[{'title':'Paper A'}]})
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual([call['path'] for call in self.h.http.calls], ['/paper/search', '/author/batch'])
        self.assertEqual(self.author_calls()[0]['payload']['ids'], ['first', 'last'])
        self.assertEqual(task['progress']['done'], 1)
        self.assertEqual(task['progress']['total'], 1)
        self.restart()
        paper = self.h.get()['papers'][A]
        self.assertEqual(paper.first_author, {'authorId':'first', 'name':'Author first', 'citationCount':0})
        self.assertEqual(paper.last_author, {'authorId':'last', 'name':'Author last', 'citationCount':102})
        self.assertEqual(json.loads(json.dumps(paper))['firstAuthor'], paper.first_author)
        self.assertEqual(len(paper.authors), 3)
        self.assertIsNone(paper.references)
        self.assertIsNone(paper.citations)
        self.assertEqual(paper.relevance, 1)
        self.assertFalse(self.h.http.judgments)

    def test_shared_authors_duplicate_rows_and_single_author_are_queried_once(self):
        self.authors(A, 'first', 'last')
        self.authors(B, 'last', 'first')
        self.authors(C, 'last')
        task = self.h.import_ids(A, B, C, A)
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual(self.author_calls()[0]['payload']['ids'], ['first', 'last'])
        self.assertEqual(len(self.author_calls()), 1)
        workspace = self.h.get()
        self.assertEqual(len(workspace['imports']), 4)
        self.assertTrue(all(row['status'] == 'resolved' for row in workspace['imports']))
        single = workspace['papers'][C]
        self.assertEqual(single.first_author, single.last_author)
        self.assertIsNot(single.first_author, single.last_author)
        self.assertEqual(task['progress']['done'], 4)

    def test_full_csv_queries_current_authors_and_preserves_supplied_fields(self):
        self.authors(A, 'first', 'last')
        csv = f'title,paperId,abstract,citation number,date\nManual,{A},User abstract,0,2026-01-02'
        task = self.h.run('import', {'csv':csv})
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual([call['path'] for call in self.h.http.calls], ['/paper/batch', '/author/batch'])
        paper = self.h.get()['papers'][A]
        self.assertEqual(paper.first_author['citationCount'], 100)
        self.assertEqual(paper.last_author['citationCount'], 101)
        self.assertEqual(paper.title, 'Manual')
        self.assertEqual(paper.abstract, 'User abstract')
        self.assertEqual(paper.citation_count, 0)
        self.assertEqual(paper.date, '2026-01-02')

    def test_csv_progress_counts_saved_batches_and_resumes_before_author_lookup(self):
        ids = [f'{index:040x}' for index in range(51)]
        lines = ['title,paperId']
        for index, pid in enumerate(ids):
            title = f'Batch paper {index}'
            self.h.http.records[pid] = record(pid, title)
            self.authors(pid, 'shared')
            lines.append(f'{title},{pid}')
        lines.extend((lines[1], f'Missing,{"9" * 40}'))
        observed = []

        def observe(call):
            task_id = self.h.service.active[self.h.id]['task']['id']
            progress = self.h.store.get_task(task_id, include_results=False)['progress']
            saved = sum(row['status'] in ('enriching', 'resolved') for row in self.h.get()['imports'])
            observed.append((call['path'], progress['phase'], progress['saved'], progress['done'], saved))
            if len(observed) == 2:
                raise error(503)

        self.h.http.hook = observe
        task = self.h.run('import', {'csv':'\n'.join(lines)})
        self.assertEqual(task['status'], 'failed', task['error'])
        self.assertEqual(task['progress']['saved'], 51)
        self.h.http.calls.clear()
        self.restart()
        resumed = self.h.service.resume(task['id'], background=False)
        self.assertEqual(resumed['status'], 'partial', resumed['error'])
        self.assertEqual(self.h.http.calls[0]['payload']['ids'], [ids[-1], '9' * 40])
        self.assertEqual(observed, [
            ('/paper/batch', 'metadata', 0, 0, 0),
            ('/paper/batch', 'metadata', 51, 0, 51),
            ('/paper/batch', 'metadata', 51, 0, 51),
            ('/paper/search', 'metadata', 52, 0, 52),
            ('/author/batch', 'authors', 52, 1, 52),
        ])
        self.assertEqual((resumed['progress']['saved'], resumed['progress']['total']), (52, 53))

    def test_id_import_collects_current_authors(self):
        self.authors(A, 'first', 'last')
        task = self.h.import_ids(A)
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual(self.h.get()['papers'][A].first_author['authorId'], 'first')
        self.assertEqual([call['path'] for call in self.h.http.calls], ['/paper/batch', '/author/batch'])

    def test_full_csv_in_another_workspace_queries_current_authors(self):
        self.authors(A, 'first', 'last')
        self.assertEqual(self.h.import_ids(A)['status'], 'completed')
        self.h.id = self.h.store.create_workspace('Full CSV workspace')['id']
        self.h.http.calls.clear()
        csv = f'title,paperId,abstract,citation number,date\nManual,{A},Manual abstract,0,2026-01-02'
        task = self.h.run('import', {'csv':csv})
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual([c['path'] for c in self.h.http.calls], ['/paper/batch', '/author/batch'])
        self.assertEqual(self.h.get()['papers'][A].first_author['citationCount'], 100)
        self.assertEqual(self.h.get()['papers'][A].last_author['citationCount'], 101)

    def test_full_csv_retries_unavailable_author_info_immediately(self):
        self.assertEqual(self.h.import_ids(A)['status'], 'completed')
        self.authors(A, 'first', 'last')
        self.h.http.calls.clear()
        csv = f'title,paperId,abstract,citation number,date\nManual,{A},Manual abstract,0,2026-01-02'
        task = self.h.run('import', {'csv':csv})
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual([call['path'] for call in self.h.http.calls], ['/paper/batch', '/author/batch'])
        self.assertEqual(self.h.get()['papers'][A].first_author['citationCount'], 100)

    def test_missing_authors_ids_and_metrics_stay_unknown_without_substituting_other_authors(self):
        self.h.http.records[A]['authors'] = []
        self.authors(B, None, 'middle', None)
        self.authors(C, 'first', None)
        self.authors(D, 'missing')
        self.h.http.authors.pop('missing')
        self.h.http.records[E]['authors'] = None
        task = self.h.import_ids(A, B, C, D, E)
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual(self.author_calls()[0]['payload']['ids'], ['first', 'missing'])
        papers = self.h.get()['papers']
        self.assertIsNone(papers[A].first_author)
        self.assertIsNone(papers[A].last_author)
        self.assertIsNone(papers[B].first_author['authorId'])
        self.assertIsNone(papers[B].last_author['citationCount'])
        self.assertEqual(papers[C].first_author['citationCount'], 100)
        self.assertIsNone(papers[C].last_author['citationCount'])
        self.assertIsNone(papers[D].first_author['citationCount'])
        self.assertIsNone(papers[D].last_author['citationCount'])
        self.assertIsNone(papers[E].first_author)
        self.assertTrue(any(w['paperId'] == D and w['kind'] == 'firstAuthor' for w in task['warnings']))
        self.assertTrue(any(w['paperId'] == D and w['kind'] == 'lastAuthor' for w in task['warnings']))

    def test_each_workspace_and_reimport_refresh_both_author_roles(self):
        self.authors(A, 'first', 'last')
        self.assertEqual(self.h.import_ids(A)['status'], 'completed')
        self.h.id = self.h.store.create_workspace('Second workspace')['id']
        self.h.http.calls.clear()
        self.assertEqual(self.h.import_ids(A)['status'], 'completed')
        self.assertEqual([c['path'] for c in self.h.http.calls], ['/paper/batch', '/author/batch'])
        self.assertEqual(self.h.get()['papers'][A].first_author['citationCount'], 100)
        self.h.http.authors['first']['citationCount'] = 5
        self.h.http.authors['last']['citationCount'] = 6
        self.assertEqual(self.h.import_ids(A)['status'], 'completed')
        self.assertEqual(self.h.get()['papers'][A].first_author['citationCount'], 5)
        self.assertEqual(self.h.get()['papers'][A].last_author['citationCount'], 6)
        self.assertEqual(len(self.author_calls()), 2)

    def test_failed_author_query_resumes_after_restart_without_redoing_metadata(self):
        self.authors(A, 'first', 'last')
        def fail(call):
            if call['path'] == '/author/batch':
                raise error(503)
        self.h.http.hook = fail
        task = self.h.import_ids(A)
        self.assertEqual(task['status'], 'failed')
        self.assertEqual(self.h.get()['imports'][0]['status'], 'enriching')
        with self.assertRaisesRegex(ValueError, '未匹配'):
            self.h.run('export')
        self.restart()
        self.h.http.hook = None
        self.h.http.calls.clear()
        resumed = self.h.service.resume(task['id'], background=False)
        self.assertEqual(resumed['status'], 'completed', resumed['error'])
        self.assertEqual([call['path'] for call in self.h.http.calls], ['/author/batch'])
        self.assertEqual(self.h.get()['papers'][A].last_author['citationCount'], 101)
        self.assertEqual(self.h.get()['imports'][0]['status'], 'resolved')

    @patch('paper_atlas_v2.api.AUTHOR_BATCH_SIZE', 50)
    def test_cancelled_author_batches_resume_only_unfinished_papers(self):
        ids = [f'{index:040x}' for index in range(53)]
        for index, pid in enumerate(ids):
            self.h.http.records[pid] = record(pid)
            self.authors(pid, 'shared', f'last-{index}')
        def cancel_second_batch(call):
            if call['path'] == '/author/batch' and len(self.author_calls()) == 2:
                self.h.service.cancel(self.h.service.active[self.h.id]['task']['id'])
        self.h.http.hook = cancel_second_batch
        task = self.h.import_ids(*ids)
        self.assertEqual(task['status'], 'cancelled')
        self.assertEqual((task['progress']['saved'], task['progress']['done']), (53, 49))
        self.assertEqual([len(call['payload']['ids']) for call in self.author_calls()], [50, 4])
        self.assertEqual(sum(row['status'] == 'resolved' for row in self.h.get()['imports']), 49)
        self.restart()
        self.h.http.hook = None
        self.h.http.calls.clear()
        resumed = self.h.service.resume(task['id'], background=False)
        self.assertEqual(resumed['status'], 'completed', resumed['error'])
        self.assertEqual((resumed['progress']['saved'], resumed['progress']['total']), (53, 53))
        self.assertFalse(any(call['path'] == '/paper/batch' for call in self.h.http.calls))
        self.assertTrue(all('last-0' not in call['payload']['ids'] for call in self.author_calls()))
        self.assertTrue(all(row['status'] == 'resolved' for row in self.h.get()['imports']))
        self.assertTrue(all(p.first_author['citationCount'] == 100 and p.last_author['citationCount'] == 101
                            for p in self.h.get()['papers'].values()))

    def test_confirmed_candidate_also_gets_endpoint_author_metrics(self):
        self.authors(A, 'first', 'last')
        self.h.http.search_results['Ambiguous'] = [self.h.http.records[A], self.h.http.records[B]]
        task = self.h.run('import', {'papers':[{'title':'Ambiguous'}]})
        self.assertEqual(task['status'], 'partial')
        self.assertEqual(self.author_calls(), [])
        row = self.h.get()['imports'][0]
        workspace = self.h.service.resolve_import(self.h.id, row['id'], A)
        self.assertEqual(workspace['imports'][0]['status'], 'resolved')
        self.assertEqual(workspace['papers'][A].first_author['citationCount'], 100)
        self.assertEqual(workspace['papers'][A].last_author['citationCount'], 101)

    def test_model_preserves_metrics_by_identity_and_checks_both_roles(self):
        paper = Paper.from_sources(record(A, authors=[{'authorId':'first'}, {'authorId':'last'}]))
        paper.set_first_author_metrics({'authorId':'first', 'citationCount':0})
        paper.set_last_author_metrics({'authorId':'last', 'citationCount':100})
        paper = paper.with_metadata({'paperId':A, 'authors':[{'authorId':'last'}, {'authorId':'first'}]})
        self.assertEqual(paper.first_author['citationCount'], 100)
        self.assertEqual(paper.last_author['citationCount'], 0)
        paper.set_authors([{'authorId':'new'}, {'authorId':'last'}])
        self.assertIsNone(paper.first_author['citationCount'])
        with self.assertRaises(ValueError):
            paper.set_first_author_metrics({'authorId':'last', 'citationCount':10})
        for count in (-1, True, '10'):
            with self.subTest(count=count), self.assertRaises(ValueError):
                paper.set_first_author_metrics({'authorId':'new', 'citationCount':count})
        paper.set_authors([{'authorId':'last'}])
        paper.set_first_author_metrics({'authorId':'last', 'citationCount':200})
        self.assertEqual(paper.last_author['citationCount'], 200)
        paper.set_authors(None)
        self.assertIsNone(paper.first_author)
        self.assertIsNone(paper.last_author)

    def test_failed_candidate_author_lookup_can_resume_original_import_task(self):
        self.authors(A, 'first', 'last')
        self.h.http.search_results['Ambiguous'] = [self.h.http.records[A], self.h.http.records[B]]
        task = self.h.run('import', {'papers':[{'title':'Ambiguous'}]})
        row = self.h.get()['imports'][0]
        def fail(call):
            if call['path'] == '/author/batch':
                raise error(503)
        self.h.http.hook = fail
        with self.assertRaises(ValueError):
            self.h.service.resolve_import(self.h.id, row['id'], A)
        self.assertEqual(self.h.get()['imports'][0]['status'], 'enriching')
        self.h.http.hook = None
        self.h.http.calls.clear()
        resumed = self.h.service.resume(task['id'], background=False)
        self.assertEqual(resumed['status'], 'completed', resumed['error'])
        self.assertEqual([call['path'] for call in self.h.http.calls], ['/author/batch'])
        self.assertEqual(self.h.get()['papers'][A].first_author['citationCount'], 100)
