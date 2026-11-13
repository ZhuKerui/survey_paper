"""The global import policy must agree across preview, real AI work and export."""
import csv
import io
import json
import os
import threading
import unittest
from unittest.mock import patch
import zipfile

from paper_atlas_v2.storage import Store
from paper_atlas_v2.papers import export_filters
from tests_v2.support import Harness, A, B, C, D, E, record


class ImportScopeTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.close)
        environment = patch.dict(os.environ, {'OPENAI_API_KEY':'test-only'})
        environment.start()
        self.addCleanup(environment.stop)

    def prepare(self):
        self.h.http.records[A] = record(A,references=[B,C,D],citationCount=5)
        self.h.http.records[E] = record(E,citationCount=5,abstract=' \n ')
        for pid,count in ((B,5),(C,5),(D,0)):
            self.h.http.records[pid] = record(pid,citationCount=count)
        self.h.http.judgment_votes['Paper A'] = [False]
        self.h.import_ids(A,E)
        self.h.run('discover')

    def exported_ids(self, task):
        self.assertEqual(task['status'],'completed',task['error'])
        snapshot = self.h.store.export_snapshot(task['id'],final=True)
        with zipfile.ZipFile(self.h.service.export_path(task['id'])) as archive:
            ids = []
            for name in ('papers.csv','papers_meta.csv'):
                rows = list(csv.DictReader(io.StringIO(archive.read(name).decode('utf-8-sig'))))
                ids.append([row['paperId'] for row in rows])
            ids.append([row['paperId'] for row in json.loads(archive.read('papers_download.json'))])
            self.assertEqual(ids[0],ids[1])
            self.assertEqual(ids[0],ids[2])
            self.assertEqual(ids[0],[p['paperId'] for p in snapshot['papers']])
            self.assertEqual(len(ids[0]),len(set(ids[0])))
            return set(ids[0]), snapshot

    def test_checked_imports_receive_real_ai_scores_and_only_full_passes_are_exported(self):
        self.prepare()
        self.h.service.save_prefilter(self.h.id,{'includeImported':True,'groups':[
            {'minCitations':5,'requireAbstract':True}]})
        task = self.h.filter(paperIds=[E,D],prefilter={'includeImported':False},includeImported=False)
        self.assertEqual(task['status'],'completed',task['error'])
        self.assertCountEqual(task['params']['paperIds'],[A,B,C])
        self.assertTrue(task['params']['prefilter']['includeImported'])
        self.assertEqual(len(self.h.http.judgments),3)
        papers = self.h.get()['papers']
        self.assertEqual(papers[A].ai_relevance,0)
        self.assertEqual(papers[A].relevance,0)
        self.assertTrue(papers[A].assessment['includeImported'])
        self.assertIsNone(papers[E].assessment)
        exported = self.h.run('export',{'includeImported':False})
        ids,snapshot = self.exported_ids(exported)
        self.assertEqual(ids,{B})
        self.assertTrue(snapshot['params']['includeImported'],'Client parameters cannot override the saved global scope')

    def test_unchecked_imports_skip_ai_and_bypass_metadata_and_relevance_in_export(self):
        self.prepare()
        self.h.service.save_prefilter(self.h.id,{'includeImported':False,'groups':[
            {'minCitations':5,'requireAbstract':True,'minLastAuthorCitations':1000}]})
        # There are no known authors, so no discovered paper can pass this group.
        with self.assertRaises(ValueError):
            self.h.filter(paperIds=[A,E],prefilter={'includeImported':True})
        self.assertFalse(self.h.http.judgments)
        self.h.http.calls.clear()
        task = self.h.run('export',{'relevanceThreshold':1,'refreshMetadata':True})
        ids,snapshot = self.exported_ids(task)
        self.assertEqual(ids,{A,E})
        self.assertFalse(snapshot['params']['includeImported'])
        self.assertTrue(all(p['relevance']==1 for p in snapshot['papers']))
        self.assertTrue(all(d['reasons']==[] for d in snapshot['decisions']))
        self.assertFalse(any(c['path']=='/author/batch' for c in self.h.http.calls))
        self.assertTrue(all(self.h.get()['papers'][pid].assessment is None for pid in (A,E)))

    def test_unchecked_only_discovered_papers_receive_ai_requests(self):
        self.prepare()
        self.h.service.save_prefilter(self.h.id,{'includeImported':False,'minCitations':5})
        task = self.h.filter()
        self.assertCountEqual(task['params']['paperIds'],[B,C])
        self.assertEqual(len(self.h.http.judgments),2)
        self.assertIsNone(self.h.get()['papers'][A].assessment)
        self.assertEqual(self.exported_ids(self.h.run('export'))[0],{A,B,E})

    def test_checked_unscored_import_is_pending_and_actual_score_obeys_strict_threshold(self):
        self.h.import_ids(A)
        self.h.service.save_prefilter(self.h.id,{'includeImported':True})
        self.assertEqual(self.exported_ids(self.h.run('export'))[0],set())
        self.h.http.judgment_votes['Paper A'] = [True,False,False]
        filtered = self.h.filter(judgmentsPerPaper=3,sourceId=A,direction='citations')
        self.assertEqual(filtered['params']['paperIds'],[A],'Imported papers need no discovery provenance')
        self.assertAlmostEqual(self.h.get()['papers'][A].relevance,1/3)
        task = self.h.run('export',{'relevanceThreshold':0})
        ids,snapshot = self.exported_ids(task)
        self.assertEqual(ids,{A})
        self.assertAlmostEqual(snapshot['papers'][0]['relevance'],1/3)
        with zipfile.ZipFile(self.h.service.export_path(task['id'])) as archive:
            rows = list(csv.DictReader(io.StringIO(archive.read('papers_meta.csv').decode('utf-8-sig'))))
            self.assertEqual(rows[0]['relevance'],'33.3%')
        self.assertEqual(self.exported_ids(self.h.run('export',{'relevanceThreshold':1/3}))[0],set())
        self.h.service.save_prefilter(self.h.id,{'includeImported':False})
        self.assertEqual(self.exported_ids(self.h.run('export',{'relevanceThreshold':1}))[0],{A})

    def test_scope_persists_independently_of_condition_groups_and_rejects_invalid_updates(self):
        saved = self.h.service.save_prefilter(self.h.id,{'groups':[{'minCitations':5},{'requireAbstract':True}]})['prefilter']
        self.h.service.save_prefilter(self.h.id,{'includeImported':True})
        expected = {**saved,'includeImported':True}
        self.assertEqual(self.h.get()['prefilter'],expected)
        self.assertEqual(Store(self.h.store.path).get_workspace(self.h.id)['prefilter'],expected)
        other = self.h.store.create_workspace('Other')
        self.assertFalse(other['prefilter'].get('includeImported',False))
        self.h.service.save_prefilter(self.h.id,{'groups':[{'requireAbstract':True}]})
        self.assertTrue(self.h.get()['prefilter']['includeImported'])
        before = self.h.get()['prefilter']
        for value in (None,0,1,'true',[],{}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.h.service.save_prefilter(self.h.id,{'includeImported':value})
        with self.assertRaises(ValueError):
            self.h.service.save_prefilter(self.h.id,{'groups':[{'includeImported':True}]})
        self.h.service.active[self.h.id] = {'cancel':threading.Event()}
        try:
            with self.assertRaises(ValueError):
                self.h.service.save_prefilter(self.h.id,{'includeImported':False})
        finally:
            self.h.service.active.pop(self.h.id)
        self.assertEqual(self.h.get()['prefilter'],before)
        self.assertFalse(self.h.http.calls)

    def test_source_and_direction_only_restrict_discoveries_and_never_duplicate_imports(self):
        self.h.http.records[A] = record(A,references=[B,E],citations=[C])
        self.h.import_ids(A,E)
        self.h.run('discover')
        self.h.service.save_prefilter(self.h.id,{'includeImported':True})
        task = self.h.filter(sourceId=A,direction='citations')
        self.assertCountEqual(task['params']['paperIds'],[A,C,E])
        self.assertEqual(len(self.h.http.judgments),3)

    def test_cancelled_ai_task_keeps_scope_and_history_restores_and_deletes_import_scores(self):
        self.h.import_ids(A,E)
        self.h.service.save_prefilter(self.h.id,{'includeImported':True})
        def cancel(call):
            if call['path']=='/v1/chat/completions':
                self.h.service.cancel(self.h.service.active[self.h.id]['task']['id'])
        self.h.http.hook = cancel
        task = self.h.filter()
        self.assertEqual(task['status'],'cancelled')
        self.h.http.hook = None
        self.h.service.save_prefilter(self.h.id,{'includeImported':False,'minCitations':999})
        resumed = self.h.service.resume(task['id'],background=False)
        self.assertEqual(resumed['status'],'completed',resumed['error'])
        self.assertTrue(resumed['params']['prefilter']['includeImported'])
        self.assertCountEqual(resumed['params']['paperIds'],[A,E])
        self.assertEqual(len(self.h.http.judgments),2)
        before = self.h.get()['papers'][A].assessment
        self.h.store.edit_paper(self.h.id,A,lambda p:p.set_assessment(None))
        self.h.service.restore_filter(task['id'])
        self.assertEqual(self.h.get()['papers'][A].assessment,before)
        self.h.service.delete_history(task['id'])
        self.assertTrue(all(self.h.get()['papers'][pid].assessment is None for pid in (A,E)))
        self.assertFalse(self.h.get()['prefilter']['includeImported'])

    def test_cancelled_exports_keep_each_frozen_scope_when_workspace_scope_changes(self):
        self.h.import_ids(A,B)
        self.h.score_imported_for_export()
        self.h.store.edit_paper(self.h.id,B,lambda p:p.set_assessment({'relevant':False,'includeImported':True}))
        for include in (True,False):
            with self.subTest(include=include):
                self.h.service.save_prefilter(self.h.id,{'includeImported':include})
                def cancel(call):
                    if 'references.paperId' in call['params'].get('fields',''):
                        self.h.service.cancel(self.h.service.active[self.h.id]['task']['id'])
                self.h.http.hook = cancel
                task = self.h.run('export')
                self.assertEqual(task['status'],'cancelled')
                self.h.http.hook = None
                self.h.service.save_prefilter(self.h.id,{'includeImported':not include})
                resumed = self.h.service.resume(task['id'],background=False)
                ids,snapshot = self.exported_ids(resumed)
                self.assertEqual(ids,{A} if include else {A,B})
                self.assertIs(snapshot['params']['includeImported'],include)

    def test_legacy_frozen_export_without_scope_retains_its_original_selection_rules(self):
        self.h.import_ids(A,B)
        papers=list(self.h.get()['papers'].values())
        task={'id':'9'*32,'workspaceId':self.h.id,'kind':'export','created':1,'status':'cancelled',
              'error':'','message':'','warnings':[],
              'params':{'paperIds':[A,B],'strictPagination':False,'refreshMetadata':False,
                        **export_filters({'minCitations':1})}}
        self.h.store.create_task(task,export_papers=papers)
        self.h.http.records[B]['citationCount']=0
        self.h.service.save_prefilter(self.h.id,{'includeImported':True})
        resumed=self.h.service.resume(task['id'],background=False)
        ids,snapshot=self.exported_ids(resumed)
        self.assertEqual(ids,{A})
        self.assertNotIn('includeImported',snapshot['params'])
        self.assertTrue(self.h.get()['prefilter']['includeImported'])

