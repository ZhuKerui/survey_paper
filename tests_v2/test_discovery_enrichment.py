"""Discovered paper venues and endpoint author metrics share import enrichment."""
import unittest
from unittest.mock import patch

from paper_atlas_v2.api import APIClient
from paper_atlas_v2.storage import Store
from paper_atlas_v2.workflow import Service
from tests_v2.support import Harness, A, B, C, D, record
from tests_v2.test_api import error


class DiscoveryEnrichmentTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.close)

    def authors(self, pid, *ids):
        self.h.http.records[pid]['authors'] = [
            {'authorId':identifier, 'name':'Author '+str(identifier)} for identifier in ids]

    def metrics(self, **counts):
        self.h.http.authors.update({key:{'authorId':key, 'citationCount':value} for key,value in counts.items()})

    def author_calls(self):
        return [c for c in self.h.http.calls if c['path'] == '/author/batch']

    def restart(self):
        self.h.store = Store(self.h.store.path)
        self.h.client = APIClient(self.h.store, self.h.limiter, self.h.http, self.h.clock.sleep,
                                  clock=self.h.clock.time)
        self.h.service = Service(self.h.store, self.h.client, self.h.root/'exports')

    def test_nested_venues_metrics_zero_single_author_and_deduplication(self):
        self.authors(A, 'shared')
        self.authors(B, 'zero', 'middle', 'shared')
        self.authors(C, 'shared')
        self.metrics(shared=1000, zero=0, middle=999999)
        self.h.http.records[B]['venue'] = 'ACL'
        self.h.http.records[C]['venue'] = 'ICLR'
        reference_bibtex = '@inproceedings{reference, title={Paper B}}'
        citation_bibtex = '@inproceedings{citation, title={Paper C}}'
        self.h.http.records[B]['citationStyles'] = {'bibtex':reference_bibtex}
        self.h.http.records[C]['citationStyles'] = {'bibtex':citation_bibtex}
        self.h.import_ids(A)
        self.h.http.calls.clear()
        task = self.h.run('discover')
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual([c['payload']['ids'] for c in self.author_calls()], [['zero', 'shared']])
        self.assertEqual([c['path'] for c in self.h.http.calls], ['/paper/'+A, '/author/batch'])
        fields = self.h.http.calls[0]['params']['fields'].split(',')
        self.assertTrue({'references.venue', 'citations.venue', 'references.authors', 'citations.authors',
                         'references.citationStyles', 'citations.citationStyles'} <= set(fields))
        self.restart()
        papers = self.h.get()['papers']
        self.assertEqual(papers[B].bibtex, reference_bibtex)
        self.assertEqual(papers[C].bibtex, citation_bibtex)
        self.assertEqual(papers[B].venue, 'ACL')
        self.assertEqual(papers[B].first_author['citationCount'], 0)
        self.assertEqual(papers[B].last_author['citationCount'], 1000)
        self.assertEqual(papers[C].first_author, papers[C].last_author)
        self.assertIsNot(papers[C].first_author, papers[C].last_author)
        for pid in (B, C):
            self.assertIsNone(papers[pid].references)
            self.assertIsNone(papers[pid].citations)
            self.assertIsNone(papers[pid].relevance)
        self.assertNotIn(D, papers)

    def test_unknown_authors_ids_counts_and_venue_are_not_zero_or_invented(self):
        self.authors(B, None, 'middle', 'unavailable')
        self.authors(C)
        self.h.http.records[B]['venue'] = None
        self.h.import_ids(A)
        self.h.http.calls.clear()
        task = self.h.run('discover')
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual(self.author_calls()[0]['payload']['ids'], ['unavailable'])
        papers = self.h.get()['papers']
        self.assertIsNone(papers[B].first_author['authorId'])
        self.assertIsNone(papers[B].first_author['citationCount'])
        self.assertIsNone(papers[B].last_author['citationCount'])
        self.assertIsNone(papers[C].first_author)
        self.assertIsNone(papers[B].venue)
        self.assertTrue(any(w['kind']=='lastAuthor' and w['paperId']==B for w in task['warnings']))
        self.assertNotIn('middle', self.author_calls()[0]['payload']['ids'])

    def test_rerun_fetches_new_author_metrics_and_graphs(self):
        self.authors(B, 'first', 'last')
        self.authors(C, 'last')
        self.metrics(first=10, last=20)
        self.h.import_ids(A)
        self.assertEqual(self.h.run('discover')['status'], 'completed')
        self.h.http.calls.clear()
        self.restart()
        self.metrics(first=99, last=20)
        task = self.h.run('discover')
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual([c['path'] for c in self.h.http.calls], ['/paper/'+A, '/author/batch'])
        self.assertEqual(self.h.get()['papers'][B].first_author['citationCount'], 99)

    def test_author_changes_clear_wrong_metrics_and_preserve_known_venue_on_empty_response(self):
        self.authors(B, 'first', 'last')
        self.metrics(first=10, last=20)
        self.h.http.records[B]['venue'] = 'NeurIPS'
        self.h.import_ids(A)
        self.h.run('discover')
        self.authors(B, 'last', 'new')
        self.h.http.records[B]['venue'] = None
        self.metrics(last=30)
        self.assertEqual(self.h.run('discover')['status'], 'completed')
        paper = self.h.get()['papers'][B]
        self.assertEqual(paper.first_author['authorId'], 'last')
        self.assertEqual(paper.first_author['citationCount'], 30)
        self.assertEqual(paper.last_author['authorId'], 'new')
        self.assertIsNone(paper.last_author['citationCount'])
        self.assertEqual(paper.venue, 'NeurIPS')

    def test_new_discovery_requeries_metadata_without_a_supplemental_phase(self):
        self.h.import_ids(A)
        self.assertEqual(self.h.run('discover')['status'], 'completed')
        self.authors(B, 'first', 'last')
        self.metrics(first=10, last=20)
        self.h.http.records[B]['venue'] = 'EMNLP'
        self.h.http.calls.clear()
        with patch.object(self.h.client, 'metadata', side_effect=AssertionError('No metadata refetch')):
            task = self.h.run('discover')
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual([c['path'] for c in self.h.http.calls], ['/paper/'+A, '/author/batch'])
        paper = self.h.get()['papers'][B]
        self.assertEqual(paper.venue, 'EMNLP')
        self.assertEqual(paper.first_author['citationCount'], 10)
        self.assertEqual(paper.last_author['citationCount'], 20)

    def test_failed_author_lookup_resumes_without_repeating_graph_collection(self):
        self.authors(B, 'first', 'last')
        self.metrics(first=10, last=20)
        self.h.http.records[B]['venue'] = 'ACL'
        self.h.import_ids(A)
        def fail(call):
            if call['path'] == '/author/batch':
                raise error(503)
        self.h.http.hook = fail
        task = self.h.run('discover')
        self.assertEqual(task['status'], 'failed')
        self.assertEqual(self.h.get()['papers'][B].venue, 'ACL')
        self.restart()
        self.h.http.hook = None
        self.h.http.calls.clear()
        resumed = self.h.service.resume(task['id'], background=False)
        self.assertEqual(resumed['status'], 'completed', resumed['error'])
        self.assertEqual([c['path'] for c in self.h.http.calls], ['/author/batch'])
        self.assertEqual(self.h.get()['papers'][B].last_author['citationCount'], 20)

    @patch('paper_atlas_v2.api.AUTHOR_BATCH_SIZE', 50)
    def test_cancellation_between_author_batches_retains_metrics_and_continues(self):
        ids = [f'{index+100:040x}' for index in range(53)]
        self.h.http.records[A] = record(A, references=ids)
        for index,pid in enumerate(ids):
            self.h.http.records[pid] = record(pid, venue='Test venue')
            self.authors(pid, str(index))
            self.h.http.authors[str(index)] = {'authorId':str(index), 'citationCount':index}
        self.h.import_ids(A)
        def cancel(call):
            if call['path'] == '/author/batch' and len(self.author_calls()) == 2:
                self.h.service.cancel(self.h.service.active[self.h.id]['task']['id'])
        self.h.http.hook = cancel
        task = self.h.run('discover')
        self.assertEqual(task['status'], 'cancelled')
        self.assertEqual([len(c['payload']['ids']) for c in self.author_calls()], [50, 3])
        papers = self.h.get()['papers']
        self.assertEqual(sum(papers[pid].last_author['citationCount'] is not None for pid in ids), 50)
        self.restart()
        self.h.http.hook = None
        self.h.http.calls.clear()
        resumed = self.h.service.resume(task['id'], background=False)
        self.assertEqual(resumed['status'], 'completed', resumed['error'])
        self.assertTrue(all(c['path']=='/author/batch' for c in self.h.http.calls))
        self.assertEqual([len(c['payload']['ids']) for c in self.author_calls()], [50, 3])
        papers = self.h.get()['papers']
        self.assertTrue(all(papers[pid].last_author['citationCount']==index for index,pid in enumerate(ids)))

    def test_pagination_also_collects_venue_and_authors_without_second_hop(self):
        self.h.http.truncate[(A, 'references')] = 0
        self.h.http.page_size = 1
        self.authors(B, 'first', 'last')
        self.metrics(first=0, last=100)
        self.h.http.records[B]['venue'] = 'ICML'
        self.h.import_ids(A)
        self.h.http.calls.clear()
        task = self.h.run('discover')
        self.assertEqual(task['status'], 'completed', task['error'])
        pages = [c for c in self.h.http.calls if c['path'].endswith('/references')]
        self.assertTrue(pages)
        self.assertTrue(all({'venue', 'authors'} <= set(c['params']['fields'].split(',')) for c in pages))
        paper = self.h.get()['papers'][B]
        self.assertEqual(paper.venue, 'ICML')
        self.assertEqual(paper.first_author['citationCount'], 0)
        self.assertIsNone(paper.references)

    def test_complementary_sources_keep_known_authors_when_other_direction_is_null(self):
        self.h.http.records[A] = record(A, references=[B], citations=[B])
        self.authors(B, 'first', 'last')
        self.metrics(first=10, last=20)
        self.h.http.records[B]['venue'] = 'ACL'
        bibtex = '@article{reference, title={Paper B}}'
        self.h.http.records[B]['citationStyles'] = {'bibtex':bibtex}
        self.h.http.related_overrides[(A, 'citations', B)] = {'authors':None, 'venue':None,
                                                              'citationStyles':{'bibtex':'  '}}
        self.h.import_ids(A)
        with patch.object(self.h.client, 'metadata', side_effect=AssertionError('No metadata refetch')):
            task = self.h.run('discover')
        self.assertEqual(task['status'], 'completed', task['error'])
        paper = self.h.get()['papers'][B]
        self.assertEqual(paper.first_author['citationCount'], 10)
        self.assertEqual(paper.last_author['citationCount'], 20)
        self.assertEqual(paper.venue, 'ACL')
        self.assertEqual(paper.bibtex, bibtex)
        self.assertEqual(len(paper.sources), 2)
