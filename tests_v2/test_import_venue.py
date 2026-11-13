"""Venue collection through title/ID/CSV imports and persistence."""
import json
import unittest

from paper_atlas_v2 import Paper
from paper_atlas_v2.papers import input_paper, parse_csv
from paper_atlas_v2.storage import Store
from paper_atlas_v2.workflow import Service
from tests_v2.support import Harness, A, B, C, APIClient, record
from tests_v2.test_api import error


class ImportVenueTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.close)

    def restart(self):
        self.h.store = Store(self.h.store.path)
        self.h.client = APIClient(self.h.store, self.h.limiter, self.h.http, self.h.clock.sleep,
                                  clock=self.h.clock.time)
        self.h.service = Service(self.h.store, self.h.client, self.h.root/'exports')

    def full_csv(self):
        return f'title,paperId,abstract,citation number,date\nManual,{A},User abstract,0,2026-01-02'

    def test_title_import_collects_venue_in_the_original_request_and_persists(self):
        self.h.http.records[A]['venue'] = 'International Conference on Learning Representations'
        task = self.h.run('import', {'papers':[{'title':'Paper A'}]})
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual([c['path'] for c in self.h.http.calls], ['/paper/search'])
        self.assertIn('venue', self.h.http.calls[0]['params']['fields'].split(','))
        self.restart()
        paper = self.h.get()['papers'][A]
        self.assertEqual(paper.venue, self.h.http.records[A]['venue'])
        self.assertEqual(json.loads(json.dumps(paper))['venue'], paper.venue)

    def test_batch_import_preserves_known_venue_and_requeries_upstream_absence(self):
        self.h.http.records[A]['venue'] = 'NeurIPS'
        self.h.http.records[B]['venue'] = None
        self.h.http.records[C]['venue'] = ''
        task = self.h.import_ids(A, B, C)
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual(len(self.h.http.calls), 1)
        self.assertEqual(self.h.get()['papers'][A].venue, 'NeurIPS')
        for pid in (B, C):
            paper = self.h.get()['papers'][pid]
            self.assertIsNone(paper.venue)
            self.assertNotIn('venue', paper.metadata_missing, 'Venue is optional')
        self.h.http.calls.clear()
        self.assertEqual(self.h.import_ids(A, B, C)['status'], 'completed')
        self.assertEqual([c['path'] for c in self.h.http.calls], ['/paper/batch'])

    def test_full_csv_queries_current_venue_without_overwriting_user_fields(self):
        self.h.http.records[A].update(venue='ACL', authors=[])
        task = self.h.run('import', {'csv':self.full_csv()})
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual([c['path'] for c in self.h.http.calls], ['/paper/batch'])
        paper = self.h.get()['papers'][A]
        self.assertEqual((paper.venue, paper.title, paper.abstract, paper.citation_count, paper.date),
                         ('ACL', 'Manual', 'User abstract', 0, '2026-01-02'))

    def test_explicit_venue_absence_is_requeried_for_complete_csv(self):
        self.h.http.records[A].update(venue=None, authors=[])
        self.h.client.metadata([A])
        self.h.http.calls.clear()
        task = self.h.run('import', {'csv':self.full_csv()})
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual([c['path'] for c in self.h.http.calls], ['/paper/batch'])
        self.assertIsNone(self.h.get()['papers'][A].venue)

    def test_candidate_confirmation_and_manual_override_keep_the_selected_venue(self):
        self.h.http.records[A]['venue'] = 'EMNLP'
        self.h.http.records[B]['venue'] = 'ICML'
        self.h.http.search_results['Ambiguous'] = [self.h.http.records[A], self.h.http.records[B]]
        self.assertEqual(self.h.run('import', {'papers':[{'title':'Ambiguous'}]})['status'], 'partial')
        row = self.h.get()['imports'][0]
        self.assertEqual(row['candidates'][0].venue, 'EMNLP')
        self.h.service.resolve_import(self.h.id, row['id'], A)
        self.assertEqual(self.h.get()['papers'][A].venue, 'EMNLP')
        self.h.service.edit_metadata(self.h.id, A, {'venue':'User supplied venue'})
        self.assertEqual(self.h.run('discover')['status'], 'completed')
        self.assertEqual(self.h.get()['papers'][A].venue, 'User supplied venue')

    def test_complete_csv_is_retained_when_upstream_does_not_find_the_paper(self):
        self.h.http.records.pop(A)
        task = self.h.run('import', {'csv':self.full_csv()})
        self.assertEqual(task['status'], 'completed', task['error'])
        paper = self.h.get()['papers'][A]
        self.assertEqual((paper.title, paper.abstract, paper.citation_count), ('Manual', 'User abstract', 0))
        self.assertIsNone(paper.authors)
        self.assertEqual([c['path'] for c in self.h.http.calls], ['/paper/batch'])

    def test_failed_venue_enrichment_resumes_after_restart(self):
        self.h.http.records[A]['venue'] = 'ICML'
        self.h.http.hook = lambda call: (_ for _ in ()).throw(error(503))
        task = self.h.run('import', {'csv':self.full_csv()})
        self.assertEqual(task['status'], 'failed')
        self.assertEqual(self.h.get()['imports'][0]['status'], 'pending')
        self.assertNotIn(A, self.h.get()['papers'])
        self.restart()
        self.h.http.hook = None
        resumed = self.h.service.resume(task['id'], background=False)
        self.assertEqual(resumed['status'], 'completed', resumed['error'])
        self.assertEqual(self.h.get()['papers'][A].venue, 'ICML')
        self.assertEqual(self.h.get()['imports'][0]['status'], 'resolved')

    def test_model_merges_venue_without_erasing_known_values_and_leaves_old_json_lossless(self):
        paper = Paper.from_sources(record(A, venue='  NeurIPS  '))
        self.assertEqual(paper.venue, 'NeurIPS')
        for value in (None, '', '   '):
            updated = paper.with_metadata({'paperId':A, 'venue':value})
            self.assertEqual(updated.venue, 'NeurIPS')
            self.assertEqual(Paper.merge_metadata(paper, {'venue':value})['venue'], 'NeurIPS')
        updated = paper.with_metadata({'paperId':A, 'venue':'ICLR'}, {'venue':'Manual'})
        self.assertEqual(updated.venue, 'Manual')
        self.assertEqual(paper.venue, 'NeurIPS')
        raw = {'paperId':A, 'title':'Old paper'}
        self.assertEqual(Paper.from_dict(raw).to_dict(), raw)

    def test_venue_csv_aliases_and_api_values_are_validated(self):
        for header in ('venue', '发表来源', '会议/期刊'):
            self.assertEqual(parse_csv(f'title,{header}\nPaper A,ICLR')[0]['venue'], 'ICLR')
        for value in (True, 1, {}, []):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    input_paper({'title':'Paper A', 'venue':value})
                with self.assertRaises(ValueError):
                    Paper.validate_api_record({'paperId':A, 'venue':value})
        csv = self.full_csv().replace('date\n', 'date,venue\n') + ',Custom venue'
        self.h.http.records[A]['venue'] = 'Upstream venue'
        self.assertEqual(self.h.run('import', {'csv':csv})['status'], 'completed')
        self.assertEqual(self.h.get()['papers'][A].venue, 'Custom venue')
