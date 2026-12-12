"""Paper model and lossless persistence regressions over pre-model JSON records."""
import io
import json
import os
import unittest
from unittest.mock import patch
import zipfile

from tests_v2.support import Harness, A, B, C, record
from paper_atlas_v2 import Paper
from paper_atlas_v2.papers import canonical_paper, export_bundle, export_filters
from paper_atlas_v2.storage import Store
from paper_atlas_v2.workflow import Service


class PaperModelTests(unittest.TestCase):
    def test_attributes_and_legacy_keys_share_one_value_and_standard_json(self):
        paper = Paper(paper_id=A, title='论文', citation_count=0)
        self.assertIsInstance(paper, dict)
        self.assertEqual(paper['paperId'], A)
        self.assertEqual(paper.citation_count, 0)
        paper.citation_count = 20
        self.assertEqual(paper['citationCount'], 20)
        paper['citationCount'] = None
        self.assertIsNone(paper.citation_count)
        paper.update(title='Updated')
        self.assertEqual(paper.title, 'Updated')
        self.assertEqual(json.loads(json.dumps(paper)), {'paperId':A,'title':'Updated','citationCount':None})
        self.assertNotIn('paper_id', paper)
        self.assertIsInstance(canonical_paper(record(A)), Paper)

    def test_legacy_snapshot_round_trip_preserves_missing_null_unknown_and_stored_score(self):
        raw = {'paperId':A,'title':None,'citationCount':0,'references':None,'citations':[],
               'relevance':.75,'assessment':{'votes':{'relevant':1,'valid':3,'failed':1}},
               'futureField':{'values':[None,0,'中文']},'legacyFlag':False}
        paper = Paper.from_dict(raw)
        self.assertEqual(paper.to_dict(), raw)
        self.assertEqual(json.loads(json.dumps(paper)), raw)
        self.assertAlmostEqual(paper.relevance, 1/3)
        self.assertEqual(paper.stored_relevance, .75, 'Reading must not overwrite a historical snapshot')
        self.assertEqual(paper.to_dict(), raw)
        self.assertNotIn('authors', paper)
        paper['futureField']['values'].append('changed')
        self.assertEqual(raw['futureField']['values'], [None,0,'中文'])
        snapshot = paper.to_dict()
        snapshot['assessment']['votes']['relevant'] = 9
        self.assertEqual(paper.assessment['votes']['relevant'], 1)

    def test_mutable_defaults_are_independent_and_missing_counts_stay_unknown(self):
        first, second = Paper(), Paper()
        first.sources.append({'paperId':A,'kind':'references'})
        first.coverage['references'] = {'status':'complete'}
        first.provided['abstract'] = 'Manual'
        first.other_links.append('https://example.org/paper')
        self.assertEqual(second.sources, [])
        self.assertEqual(second.coverage, {})
        self.assertEqual(second.provided, {})
        self.assertEqual(second.other_links, [])
        self.assertIsNone(first.citation_count)
        self.assertIsNone(first.references)
        self.assertIsNone(first.first_author)
        self.assertIsNone(first.last_author)

    def test_source_merging_keeps_manual_values_later_date_links_and_extension_fields(self):
        old = Paper.from_sources(record(A, externalIds={'DOI':'10.1000/old','custom':['one']},
                                      authors=[{'authorId':'last','name':'Last'}]))
        old['extension'] = {'items':['original']}
        old.set_last_author_metrics({'authorId':'last','citationCount':100})
        old.references = []
        updated = old.with_metadata(record(A, title='API Title', publicationDate='2025-01-01',
            externalIds={'ArXiv':'1706.03762'}, authors=[{'authorId':'last','name':'Last'}]),
            {'title':'Manual Title','abstract':'Manual abstract','date':'2026-01-02'})
        self.assertEqual(updated.title, 'API Title')
        self.assertEqual(updated.abstract, 'Manual abstract')
        self.assertEqual(updated.date, '2026-01-02')
        self.assertEqual(updated.last_author['citationCount'], 100)
        self.assertEqual(updated.references, [])
        self.assertEqual(updated.external_ids['custom'], ['one'])
        self.assertIn('https://doi.org/10.1000/old', updated.other_links)
        self.assertIn('https://arxiv.org/abs/1706.03762', updated.other_links)
        updated['extension']['items'].append('new')
        updated.external_ids['custom'].append('two')
        self.assertEqual(old['extension']['items'], ['original'])
        self.assertEqual(old.external_ids['custom'], ['one'])

    def test_author_identity_changes_reset_counts_and_metrics_must_match(self):
        paper = Paper.from_sources(record(A, authors=[{'authorId':'first'},{'authorId':'last'}]))
        paper.set_last_author_metrics({'authorId':'last','citationCount':1000})
        paper.set_authors([{'authorId':'last'}])
        self.assertEqual(paper.last_author['citationCount'], 1000)
        paper.set_authors([{'authorId':'first'}])
        self.assertIsNone(paper.last_author['citationCount'])
        with self.assertRaises(ValueError):
            paper.set_last_author_metrics({'authorId':'last','citationCount':1000})
        for count in (-1, True, '100'):
            with self.subTest(count=count), self.assertRaises(ValueError):
                paper.set_last_author_metrics({'authorId':'first','citationCount':count})
        paper.set_last_author_metrics({'authorId':'first','citationCount':0})
        paper.set_assessment({'relevant':True})
        self.assertTrue(paper.matches_export(export_filters({'minLastAuthorCitations':0})))
        paper.set_authors([{'authorId':'first'},{'authorId':None}])
        self.assertIsNone(paper.last_author['citationCount'])
        paper.set_authors([])
        self.assertIsNone(paper.last_author)

    def test_assessment_changes_and_legacy_votes_keep_strict_export_semantics(self):
        paper = Paper.from_sources(record(B, authors=[{'authorId':'last'}]))
        assessment = {'votes':{'relevant':1,'valid':3,'failed':1},'reviewAccepted':True}
        paper.set_assessment(assessment)
        assessment['votes']['relevant'] = 0
        self.assertAlmostEqual(paper.relevance, 1/3)
        self.assertAlmostEqual(paper['relevance'], 1/3)
        self.assertTrue(paper.accepted(0))
        self.assertFalse(paper.accepted(1/3))
        paper.set_last_author_metrics({'authorId':'last','citationCount':0})
        self.assertTrue(paper.matches_export(export_filters({'minLastAuthorCitations':0})))
        paper.set_assessment({'relevant':True})
        self.assertEqual(paper.relevance, 1)
        paper.set_assessment(None)
        self.assertIsNone(paper.relevance)
        imported = Paper.from_sources(record(A), imported=True)
        imported.set_assessment({'relevant':False})
        self.assertEqual(imported.relevance, 0)
        self.assertEqual(imported.stored_relevance, 0)

    def test_graph_updates_and_provenance_are_owned_by_the_paper(self):
        paper = Paper.from_sources(record(A))
        graph = {'ids':[B], 'records':{B:record(B)}, 'metadataIncluded':True,
                 'status':'complete','terminal':True,'warnings':[]}
        paper.set_graph('references', graph)
        graph['ids'].append(C)
        graph['warnings'].append('changed')
        self.assertEqual(paper.references, [B])
        self.assertNotIn('records', paper.coverage['references'])
        self.assertNotIn('metadataIncluded', paper.coverage['references'])
        self.assertEqual(paper.coverage['references']['warnings'], [])
        source = {'paperId':B,'kind':'citations'}
        paper.add_sources([source, source])
        self.assertEqual(paper.sources, [source])
        with self.assertRaises(ValueError):
            paper.set_graph('invalid', graph)


class PaperPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.close)

    def test_pre_model_rows_load_and_resave_without_losing_original_json(self):
        raw = {'paperId':A,'title':'Legacy','citationCount':0,'abstract':None,'date':'',
               'references':None,'citations':[], 'assessment':{'relevant':True},'relevance':.25,
               'extension':{'nested':[False,None,0]}}
        self.h.store.save_papers(self.h.id, [raw])
        with self.h.store.connection() as connection:
            before = connection.execute('SELECT value FROM papers WHERE paper_id=?',(A,)).fetchone()[0]
        store = Store(self.h.store.path)
        paper = store.get_paper(self.h.id, A)
        workspace_paper = store.get_workspace(self.h.id)['papers'][A]
        self.assertIsInstance(paper, Paper)
        self.assertIsInstance(workspace_paper, Paper)
        self.assertEqual(paper.to_dict(), raw)
        store.save_papers(self.h.id, [paper])
        with store.connection() as connection:
            after = connection.execute('SELECT value FROM papers WHERE paper_id=?',(A,)).fetchone()[0]
        self.assertEqual(before, after)
        self.assertIsNone(store.get_paper(self.h.id, B))
        store.edit_paper(self.h.id, A, lambda p:setattr(p, 'title', 'Edited'))
        self.assertEqual(store.get_paper(self.h.id, A)['extension'], raw['extension'])

    def test_pending_candidates_and_history_snapshots_restore_paper_instances(self):
        candidate = {'paperId':B,'title':'Candidate','extension':{'candidate':True}}
        def add_row(workspace):
            workspace['imports'].append({'id':'row','status':'review','input':{'title':'Candidate'},'candidates':[candidate]})
        self.h.store.mutate_workspace(self.h.id, add_row)
        workspace = self.h.store.get_workspace(self.h.id, include_papers=False)
        self.assertIsInstance(workspace['imports'][0]['candidates'][0], Paper)
        self.assertEqual(workspace['imports'][0]['candidates'][0], candidate)
        self.h.store.save_workspace(workspace)
        task = {'id':'legacy-filter','created':1,'kind':'filter','status':'completed','workspaceId':self.h.id}
        snapshot = {**candidate,'abstract':None,'relevance':.75}
        self.h.store.create_task(task)
        self.h.store.save_result(task['id'], B, {'paper':snapshot,'assessment':{'relevant':False}})
        result = self.h.store.get_task(task['id'])['results'][0]
        self.assertIsInstance(result['paper'], Paper)
        self.assertEqual(result['paper'].to_dict(), snapshot)
        self.assertNotIn('results', self.h.store.get_task(task['id'], include_results=False))


    def test_api_response_remains_raw_until_converted_to_paper(self):
        self.h.http.records[A]['authors'] = [{'authorId':'last'}]
        raw = self.h.client.batch([A], fields='paperId,title,references.paperId,authors')[0]
        self.assertIs(type(raw), dict)
        self.assertIs(type(raw['references'][0]), dict)
        self.assertEqual(raw['references'][0]['paperId'], B)
        self.assertEqual(len(self.h.http.calls), 1)

    def test_existing_filter_history_restores_and_deletes_after_restart(self):
        with patch.dict(os.environ, {'OPENAI_API_KEY':'test-only'}):
            self.h.import_ids(A)
            self.h.run('discover')
            self.h.service.save_prefilter(self.h.id, {'screeningScope':'expanded'})
            task = self.h.filter()
        before = self.h.store.get_paper(self.h.id, B)
        history_paper = self.h.store.get_task(task['id'])['results'][0]['paper']
        self.assertIsInstance(history_paper, Paper)
        self.h.store.edit_paper(self.h.id, B, lambda p:p.set_assessment(None))
        service = Service(Store(self.h.store.path), self.h.client, self.h.root/'exports')
        restored = service.restore_filter(task['id'])
        self.assertIsInstance(restored['papers'][B], Paper)
        self.assertEqual(restored['papers'][B].assessment, before.assessment)
        self.assertEqual(restored['papers'][B].relevance, before.relevance)
        service.delete_history(task['id'])
        self.assertIsNone(service.store.get_paper(self.h.id, B).assessment)
        self.assertIsNone(service.store.get_paper(self.h.id, A).relevance)

    def test_model_and_plain_dict_exports_have_identical_content_and_order(self):
        first = Paper.from_sources(record(A, references=[B]), imported=True)
        first.references = [B]
        second = Paper.from_sources(record(B))
        second.set_assessment({'relevant':True})
        models, _ = export_bundle([first, second])
        dictionaries, _ = export_bundle([first.to_dict(), second.to_dict()])
        with zipfile.ZipFile(io.BytesIO(models)) as left, zipfile.ZipFile(io.BytesIO(dictionaries)) as right:
            self.assertEqual(left.namelist(), right.namelist())
            for name in left.namelist():
                self.assertEqual(left.read(name), right.read(name))
