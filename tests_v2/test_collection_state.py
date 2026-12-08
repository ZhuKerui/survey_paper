"""Durable page checkpoints and immutable export snapshots."""
import hashlib
import json
import unittest
from unittest.mock import patch
import zipfile

from tests_v2.support import Harness, A, B, C, D, record, APIClient
from tests_v2.test_api import error
from paper_atlas_v2.storage import Store
from paper_atlas_v2.workflow import Service


class CollectionStateTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.close)

    def restart(self):
        self.h.store = Store(self.h.store.path)
        self.h.client = APIClient(self.h.store, self.h.limiter, self.h.http, self.h.clock.sleep, clock=self.h.clock.time)
        self.h.service = Service(self.h.store, self.h.client, self.h.root/'exports')

    def csvs(self, task):
        with zipfile.ZipFile(self.h.service.export_path(task['id'])) as archive:
            return {name:archive.read(name) for name in archive.namelist()}

    def test_legacy_storage_upgrade_removes_only_query_caches(self):
        self.h.import_ids(A)
        exported = self.h.run('export')
        frozen = self.h.store.export_snapshot(exported['id'], final=True)
        archive = self.h.service.export_path(exported['id']).read_bytes()
        self.h.store.edit_paper(self.h.id, A, lambda paper:paper.update(
            fieldQueries={'abstract':{'status':'available', 'expiresAt':9999999999}}))
        header = self.h.store.get_workspace(self.h.id, include_papers=False)
        header['cacheGeneration'] = 10
        with self.h.store.connection() as connection:
            connection.executescript("""
                CREATE TABLE cache (kind TEXT, key TEXT, created REAL, value TEXT);
                INSERT INTO cache VALUES ('metadata', 'old', 1, '{}');
                CREATE TABLE cache_state (id INTEGER, generation INTEGER);
                INSERT INTO cache_state VALUES (1, 10);
                CREATE TABLE field_queries (paper_id TEXT, field TEXT, value TEXT);
                INSERT INTO field_queries VALUES ('old', 'abstract', '{}');
            """)
            connection.execute('UPDATE workspaces SET value=? WHERE id=?',
                               (json.dumps(header), self.h.id))
        self.restart()
        with self.h.store.connection() as connection:
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertFalse({'cache', 'cache_state', 'field_queries'} & tables)
        self.assertNotIn('cacheGeneration', self.h.get())
        self.assertNotIn('fieldQueries', self.h.get()['papers'][A])
        self.assertEqual(self.h.get()['papers'][A].title, 'Paper A')
        self.assertEqual(self.h.store.export_snapshot(exported['id'], final=True), frozen)
        self.assertEqual(self.h.service.export_path(exported['id']).read_bytes(), archive)
        self.assertEqual(self.h.limiter.get_interval(), 1.1)
        self.h.http.calls.clear()
        self.assertEqual(self.h.import_ids(A)['status'], 'completed')
        self.assertEqual([call['path'] for call in self.h.http.calls], ['/paper/batch'])

    def test_metadata_queries_remain_fresh_after_restart(self):
        self.h.http.records[C].update(abstract=None, publicationDate=None)
        self.assertIsNone(self.h.client.metadata([C])[C]['abstract'])
        self.restart()
        self.h.http.records[C]['abstract'] = 'New abstract'
        self.h.http.calls.clear()
        self.assertEqual(self.h.client.metadata([C])[C]['abstract'], 'New abstract')
        self.assertEqual(len(self.h.http.calls), 1)

    def test_failed_metadata_query_can_be_retried_immediately(self):
        self.h.http.hook = lambda call: (_ for _ in ()).throw(error(503))
        with self.assertRaises(ValueError):
            self.h.client.metadata([C])
        self.h.http.hook = None
        self.assertEqual(self.h.client.metadata([C])[C]['abstract'], 'Abstract for c')
        self.assertEqual(len(self.h.http.calls), 2)

    def test_missing_nested_fields_are_not_supplemented_even_when_direct_data_is_available(self):
        self.h.http.related_overrides[(A,'citations',C)] = {'abstract':None}
        self.h.import_ids(A)
        self.h.http.calls.clear()
        with patch.object(self.h.client, 'metadata', side_effect=AssertionError('No second stage')):
            task = self.h.run('discover')
        self.assertEqual(task['status'], 'completed')
        self.assertFalse(self.h.get()['papers'][C].abstract)
        self.assertEqual(len(self.h.http.calls), 1)

    def test_another_workspace_queries_independently(self):
        self.h.http.related_overrides[(A,'citations',C)] = {'abstract':None}
        self.h.import_ids(A)
        self.h.run('discover')
        self.h.client.metadata([C])
        self.h.id = self.h.store.create_workspace('Second workspace')['id']
        self.h.import_ids(A)
        self.h.http.calls.clear()
        task = self.h.run('discover')
        self.assertEqual(task['status'], 'completed')
        self.assertFalse(self.h.get()['papers'][C].abstract)
        self.assertEqual(task['stats']['discovery']['missingMetadata'], 1)
        self.assertEqual(len(self.h.http.calls), 1)

    def test_page_checkpoint_survives_cancel_and_restart(self):
        self.h.http.records[A] = record(A, references=[B,C,D])
        bibtex = '@article{onFirstPage, title={Paper B}}'
        self.h.http.records[B]['citationStyles'] = {'bibtex':bibtex}
        self.h.http.truncate[(A,'references')] = 0
        self.h.http.page_size = 1
        self.h.import_ids(A)
        def cancel(call):
            if call['path'].endswith('/references') and call['params']['offset']=='0':
                self.h.service.cancel(self.h.service.active[self.h.id]['task']['id'])
        self.h.http.hook = cancel
        task = self.h.run('discover')
        self.assertEqual(task['status'], 'cancelled')
        checkpoint = self.h.store.graph_checkpoint(task['id'], A, 'references', True)
        self.assertEqual(checkpoint['pagination']['nextOffset'], 1)
        self.assertEqual(checkpoint['pagination']['graph']['records'][B]['title'], 'Paper B')
        self.assertEqual(checkpoint['pagination']['graph']['records'][B]['bibtex'], bibtex)
        self.restart()
        self.h.http.calls.clear()
        self.h.http.hook = None
        resumed = self.h.service.resume(task['id'], background=False)
        self.assertEqual(resumed['status'], 'completed', resumed['error'])
        self.assertEqual([c['params']['offset'] for c in self.h.http.calls if c['path'].endswith('/references')], ['1','2'])
        self.assertFalse(any(c['path']=='/paper/'+A or c['path']=='/paper/batch' for c in self.h.http.calls))
        self.assertEqual(self.h.get()['papers'][A].references, [B,C,D])
        self.assertEqual(self.h.get()['papers'][B].abstract, 'Abstract for b')
        self.assertEqual(self.h.get()['papers'][B].bibtex, bibtex)

    def test_final_page_is_durable_even_if_cancelled_before_merge_callback(self):
        self.h.http.truncate[(A,'references')] = 0
        self.h.import_ids(A)
        def cancel(call):
            if call['path'].endswith('/references'):
                self.h.service.cancel(self.h.service.active[self.h.id]['task']['id'])
        self.h.http.hook = cancel
        task = self.h.run('discover')
        self.assertEqual(task['status'], 'cancelled')
        self.restart()
        self.h.http.calls.clear()
        self.h.http.hook = None
        task = self.h.service.resume(task['id'], background=False)
        self.assertEqual(task['status'], 'completed')
        self.assertEqual(self.h.http.calls, [])
        self.assertEqual(self.h.get()['papers'][A].references, [B])

    def test_invalid_cursor_does_not_advance_checkpoint(self):
        self.h.http.records[A] = record(A, references=[B,C,D])
        self.h.http.truncate[(A,'references')] = 0
        self.h.http.page_size = 1
        self.h.import_ids(A)
        def bad_page(call):
            if call['path'].endswith('/references') and call['params']['offset']=='1':
                return {'data':[{'citedPaper':self.h.http.records[C]}], 'next':1}
        self.h.http.hook = bad_page
        task = self.h.run('discover')
        self.assertEqual(task['status'], 'failed')
        self.assertEqual(self.h.store.graph_checkpoint(task['id'], A, 'references', True)['pagination']['nextOffset'], 1)
        self.h.http.hook = None
        self.h.http.calls.clear()
        resumed = self.h.service.resume(task['id'], background=False)
        self.assertEqual(resumed['status'], 'completed', resumed['error'])
        self.assertEqual([c['params']['offset'] for c in self.h.http.calls], ['1','2'])

    def test_snapshots_freeze_input_scores_criteria_and_output_and_have_a_hash(self):
        self.h.import_ids(A,B)
        task = self.h.run('export')
        self.assertEqual(task['status'], 'completed', task['error'])
        frozen = self.h.store.export_snapshot(task['id'], final=True)
        unhashed = {k:v for k,v in frozen.items() if k!='sha256'}
        expected = hashlib.sha256(json.dumps(unhashed, ensure_ascii=False, sort_keys=True, separators=(',',':')).encode()).hexdigest()
        self.assertEqual(frozen['sha256'], expected)
        self.assertEqual(task['snapshot']['sha256'], expected)
        self.assertEqual([p['paperId'] for p in frozen['inputPapers']], [A,B])
        self.assertTrue(all(p['assessment'] is None for p in frozen['papers']))
        before = self.csvs(task)
        self.h.service.edit_metadata(self.h.id, A, {'title':'Changed later', 'abstract':'Changed later'})
        self.assertEqual(self.h.store.export_snapshot(task['id'], final=True), frozen)
        self.assertEqual(self.csvs(task), before)
        overwritten = self.h.store.finalize_export(task['id'], {'papers':[]})
        self.assertEqual(overwritten, frozen)

    def test_export_resume_uses_frozen_input_after_user_edits_and_new_imports(self):
        self.h.import_ids(A)
        def cancel(call):
            if call['path']=='/paper/batch':
                self.h.service.cancel(self.h.service.active[self.h.id]['task']['id'])
        self.h.http.hook = cancel
        task = self.h.run('export')
        self.assertEqual(task['status'], 'cancelled')
        self.h.service.edit_metadata(self.h.id, A, {'label':'New label', 'abstract':'Manual change'})
        self.h.http.hook = None
        self.h.import_ids(B)
        self.restart()
        resumed = self.h.service.resume(task['id'], background=False)
        self.assertEqual(resumed['status'], 'completed', resumed['error'])
        snapshot = self.h.store.export_snapshot(task['id'], final=True)
        self.assertEqual([p['paperId'] for p in snapshot['papers']], [A])
        self.assertEqual(snapshot['papers'][0]['abstract'], 'Abstract for a')
        self.assertEqual(self.h.get()['papers'][A].abstract, 'Manual change')
        self.assertEqual(self.h.get()['papers'][A].label, 'New label')

    def test_refresh_before_export_recovers_papers_excluded_by_stale_counts(self):
        self.h.http.records[A]['citationCount'] = 9
        self.h.import_ids(A)
        self.h.score_imported_for_export()
        self.h.http.records[A]['citationCount'] = 15
        fast = self.h.run('export', {'minCitations':10})
        self.assertEqual(fast['stats']['papers'], 0)
        fresh = self.h.run('export', {'minCitations':10, 'refreshMetadata':True})
        self.assertEqual(fresh['status'], 'completed', fresh['error'])
        self.assertEqual(fresh['stats']['papers'], 1)
        snapshot = self.h.store.export_snapshot(fresh['id'], final=True)
        self.assertEqual(snapshot['inputPapers'][0]['citationCount'], 9)
        self.assertEqual(snapshot['papers'][0]['citationCount'], 15)
        self.assertEqual(snapshot['decisions'][0]['reasons'], [])

    def test_refresh_saves_exclusion_reasons_and_only_graphs_selected_papers(self):
        self.h.http.records[A]['citationCount'] = 10
        self.h.import_ids(A,B)
        self.h.score_imported_for_export()
        self.h.http.records[A]['citationCount'] = 0
        self.h.http.records[B]['citationCount'] = 11
        self.h.http.calls.clear()
        task = self.h.run('export', {'minCitations':5, 'refreshMetadata':True})
        self.assertEqual(task['status'], 'completed', task['error'])
        frozen = self.h.store.export_snapshot(task['id'], final=True)
        self.assertEqual([p['paperId'] for p in frozen['papers']], [B])
        self.assertEqual(frozen['decisions'][0]['reasons'], ['论文引用量未知或低于下限'])
        calls = [c for c in self.h.http.calls if c['path']=='/paper/batch']
        self.assertEqual([c['payload']['ids'] for c in calls], [[A,B], [B]])

    def test_refresh_resume_skips_committed_batches_after_restart(self):
        ids = [str(n).zfill(40) for n in range(53)]
        self.h.http.records.update({pid:record(pid) for pid in ids})
        self.h.import_ids(*ids)
        saved = self.h.store.save_export_paper
        count = 0
        def cancel(task_id, paper, refreshed=False):
            nonlocal count
            saved(task_id, paper, refreshed=refreshed)
            if refreshed:
                count += 1
                if count == 50:
                    self.h.service.cancel(task_id)
        with patch.object(self.h.store, 'save_export_paper', side_effect=cancel):
            task = self.h.run('export', {'refreshMetadata':True})
        self.assertEqual(task['status'], 'cancelled')
        self.assertEqual(len(self.h.store.export_papers(task['id'], pending_refresh=True)), 3)
        self.restart()
        self.h.http.calls.clear()
        resumed = self.h.service.resume(task['id'], background=False)
        self.assertEqual(resumed['status'], 'completed', resumed['error'])
        metadata_calls = [c for c in self.h.http.calls if 'references.paperId' not in c['params'].get('fields', '')]
        self.assertEqual([c['payload']['ids'] for c in metadata_calls], [ids[50:]])
        self.assertEqual(resumed['stats']['papers'], 53)

    def test_snapshot_preserves_ai_assessment_when_live_score_changes_during_pause(self):
        self.h.import_ids(A)
        self.h.run('discover')
        def assessed(p):
            p.set_assessment({'votes':{'relevant':1,'valid':2,'failed':0},'reason':'Frozen reason'})
        self.h.store.edit_paper(self.h.id, C, assessed)
        def cancel(call):
            if call['path']=='/paper/batch':
                self.h.service.cancel(self.h.service.active[self.h.id]['task']['id'])
        self.h.http.hook = cancel
        task = self.h.run('export')
        self.assertEqual(task['status'], 'cancelled')
        self.h.store.edit_paper(self.h.id, C, lambda p:p.set_assessment(None))
        self.h.http.hook = None
        resumed = self.h.service.resume(task['id'], background=False)
        self.assertEqual(resumed['status'], 'completed', resumed['error'])
        frozen = self.h.store.export_snapshot(task['id'], final=True)
        paper = next(p for p in frozen['papers'] if p['paperId']==C)
        self.assertEqual(paper['relevance'], 0.5)
        self.assertEqual(paper['assessment']['reason'], 'Frozen reason')
        self.assertIsNone(self.h.get()['papers'][C].assessment)

    def test_cancelled_packaging_resumes_from_final_snapshot_without_any_api(self):
        self.h.import_ids(A)
        package = self.h.service._package_export
        def cancel(ctx, snapshot):
            self.h.service.cancel(ctx.task['id'])
            return package(ctx, snapshot)
        with patch.object(self.h.service, '_package_export', side_effect=cancel):
            task = self.h.run('export')
        self.assertEqual(task['status'], 'cancelled')
        frozen = self.h.store.export_snapshot(task['id'], final=True)
        self.assertIsNotNone(frozen)
        self.assertFalse(self.h.service.export_path(task['id']).exists())
        self.restart()
        self.h.http.calls.clear()
        resumed = self.h.service.resume(task['id'], background=False)
        self.assertEqual(resumed['status'], 'completed', resumed['error'])
        self.assertEqual(self.h.http.calls, [])
        self.assertEqual(self.h.store.export_snapshot(task['id'], final=True), frozen)
        self.assertEqual(resumed['stats']['papers'], 1)

    def test_new_options_are_validated_before_task_creation(self):
        self.h.import_ids(A)
        for kind,key in (('export','refreshMetadata'),):
            before = len(self.h.store.list_tasks(self.h.id))
            with self.assertRaises(ValueError):
                self.h.run(kind, {key:'true'})
            self.assertEqual(len(self.h.store.list_tasks(self.h.id)), before)
