"""Explicit refresh updates the current library and resumes its own work."""
import unittest

from tests_v2.support import A, B, C, D, E, Harness, record


class RefreshImportedTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.close)

    def test_refreshes_live_metadata_and_later_citations_with_frozen_import_scope(self):
        self.h.http.records[A]['authors'] = [{'authorId':'old', 'name':'Old author'}]
        self.h.http.authors['old'] = {'authorId':'old', 'citationCount':12}
        self.h.run('import', {'papers':[{'title':'Paper A', 'paperId':A, 'label':'Local alias',
                                         'abstract':'Local abstract', 'citationCount':10}]})
        self.h.score_imported_for_export()
        inspected = self.h.run('inspect')
        snapshot = self.h.store.export_snapshot(inspected['id'], final=True)
        self.assertIsNotNone(snapshot)
        self.h.run('import', {'papers':[{'title':'Waiting to be matched'}]})
        before = self.h.get()
        another = self.h.store.create_workspace('Unrelated workspace')
        self.h.service.start(another['id'], 'import', {'papers':[{'title':'Paper A', 'paperId':A}]}, background=False)
        self.h.http.records[A] = record(A, 'Updated title', references=[B], citations=[C,E],
                                        authors=[{'authorId':'new', 'name':'New author'}],
                                        venue='Updated venue', publicationDate='2026-05-01')
        self.h.http.authors['new'] = {'authorId':'new', 'citationCount':0}
        self.h.http.truncate[A,'citations'] = 1
        self.h.http.calls.clear()

        task = self.h.run('refresh', {'paperIds':[D]})

        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual(task['params'], {'paperIds':[A]})
        self.assertEqual(tuple(task['progress'][key] for key in ('done','total')), (1,1))
        workspace = self.h.get()
        paper = workspace['papers'][A]
        self.assertEqual(workspace['imports'], before['imports'])
        self.assertEqual(workspace['importedIds'], [A])
        self.assertEqual(paper.title, 'Updated title')
        self.assertEqual(paper.venue, 'Updated venue')
        self.assertEqual(paper.date, '2026-05-01')
        self.assertEqual(paper.label, 'Local alias')
        self.assertEqual(paper.abstract, 'Local abstract')
        self.assertEqual(paper.assessment, before['papers'][A].assessment)
        self.assertEqual(paper.citation_count, 2)
        self.assertEqual(paper.references, [B])
        self.assertEqual(paper.citations, [C,E])
        self.assertEqual(paper.first_author, {'authorId':'new', 'name':'New author', 'citationCount':0})
        self.assertEqual(paper.last_author, paper.first_author)
        later = workspace['papers'][E]
        self.assertEqual(later.title, 'Paper E')
        self.assertEqual(later.sources, [{'paperId':A, 'kind':'citations'}])
        self.assertIsNone(later.references)
        self.assertFalse(later.imported)
        self.assertEqual(self.h.store.get_paper(another['id'], A).title, 'Paper A')
        self.assertEqual(self.h.store.export_snapshot(inspected['id'], final=True), snapshot)
        self.assertEqual([c['path'] for c in self.h.http.calls], ['/paper/batch', f'/paper/{A}/citations', '/author/batch'])

    def test_unavailable_paper_does_not_skip_remaining_papers_or_clear_known_graph(self):
        with self.assertRaisesRegex(ValueError, '请先导入'):
            self.h.run('refresh')
        self.h.import_ids(A,B)
        self.h.run('refresh')
        old = self.h.get()['papers'][A]
        del self.h.http.records[A]
        self.h.http.unavailable.add((B,'references'))
        self.h.http.records[B]['citationCount'] = 0

        task = self.h.run('refresh')

        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertIn('已更新 1/2 篇', task['message'])
        self.assertTrue(any(w['paperId']==A and '未返回' in w['message'] for w in task['warnings']))
        self.assertEqual(self.h.get()['papers'][A], old)
        paper = self.h.get()['papers'][B]
        self.assertEqual(paper.citation_count, 0)
        self.assertEqual(paper.references, [D])
        self.assertEqual(paper.coverage['references']['status'], 'unavailable')

    def test_cancelled_refresh_resumes_pages_and_next_refresh_queries_again(self):
        self.h.import_ids(A)
        self.h.http.records[A] = record(A, citations=[B,C,D])
        self.h.http.truncate[A,'citations'] = 0
        self.h.http.page_size = 1

        def cancel_first_page(call):
            if call['path'].endswith('/citations'):
                self.h.service.cancel(self.h.service.active[self.h.id]['task']['id'])

        self.h.http.hook = cancel_first_page
        task = self.h.run('refresh')
        self.assertEqual(task['status'], 'cancelled')
        self.h.http.hook = None
        self.h.http.calls.clear()
        resumed = self.h.service.resume(task['id'], background=False)
        self.assertEqual(resumed['status'], 'completed', resumed['error'])
        self.assertEqual([call['params']['offset'] for call in self.h.http.calls], ['1','2'])
        self.assertEqual(self.h.get()['papers'][A].citations, [B,C,D])

        self.h.http.records[A] = record(A, citations=[E])
        self.h.http.calls.clear()
        self.assertEqual(self.h.run('refresh')['status'], 'completed')
        self.assertEqual([call['path'] for call in self.h.http.calls], ['/paper/batch', f'/paper/{A}/citations'])
        self.assertEqual(self.h.get()['papers'][A].citations, [E])

    def test_resume_after_author_request_is_cancelled_keeps_the_saved_graph(self):
        self.h.import_ids(A)
        self.h.http.records[A] = record(A, citations=[E], authors=[{'authorId':'later', 'name':'Later Author'}])
        self.h.http.authors['later'] = {'authorId':'later', 'citationCount':25}

        def cancel_author(call):
            if call['path'] == '/author/batch':
                self.h.service.cancel(self.h.service.active[self.h.id]['task']['id'])

        self.h.http.hook = cancel_author
        task = self.h.run('refresh')
        self.assertEqual(task['status'], 'cancelled')
        self.assertEqual(self.h.get()['papers'][A].citations, [E])
        self.assertEqual(self.h.get()['papers'][E].sources, [{'paperId':A, 'kind':'citations'}])
        self.h.http.hook = None
        self.h.http.calls.clear()
        resumed = self.h.service.resume(task['id'], background=False)
        self.assertEqual(resumed['status'], 'completed', resumed['error'])
        self.assertEqual([call['path'] for call in self.h.http.calls], ['/author/batch'])
        self.assertEqual(self.h.get()['papers'][A].last_author['citationCount'], 25)
