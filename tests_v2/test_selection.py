"""Paper Atlas v3 scope, named judgments and frozen output lists."""
import csv
import io
import os
import unittest
from unittest.mock import patch
import zipfile

from paper_atlas_v2.api import Cancelled
from paper_atlas_v2.workflow import Service
from tests_v2.support import A, B, C, D, E, Harness, record


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.close)
        env = patch.dict(os.environ, {'OPENAI_API_KEY':'test-only'})
        env.start()
        self.addCleanup(env.stop)
        self.h.http.records[A] = record(A, references=[B,C], citations=[D], citationCount=0)
        self.h.http.records[B] = record(B, references=[C,D], citationCount=3)
        self.h.http.records[C] = record(C, citationCount=4)
        self.h.http.records[D] = record(D, citationCount=0)
        self.h.import_ids(B,A,B)
        self.h.run('discover')
        self.h.http.calls.clear()

    def save(self, **criteria):
        return self.h.service.save_prefilter(self.h.id, criteria)['prefilter']

    def inspect(self, settings, expected):
        task = self.h.run('inspect', settings)
        self.assertEqual(task['status'], 'completed', task['error'])
        snapshot = self.h.store.export_snapshot(task['id'], final=True)
        self.assertEqual([p['paperId'] for p in snapshot['papers']], expected)
        return snapshot

    def review(self, settings, expected):
        self.h.http.calls.clear()
        task = self.h.run('extract', {'instructions':'test', **settings})
        self.assertEqual(task['status'], 'completed', task['error'])
        result = self.h.service.extraction_result(task['id'])
        self.assertEqual([p['paperId'] for p in result['papers']], expected)
        self.assertFalse(self.h.http.calls)
        return result

    def test_unfiltered_and_rules_are_independent_of_ai_and_deduplicate_both_sources(self):
        self.save(groups=[{'minCitations':2}], screeningScope='imported')
        for level, expanded, force, expected in (
                ('none', False, False, [B,A]), ('none', True, False, [B,A,C,D]),
                ('prefilter', True, False, [B]), ('prefilter', True, True, [B,A])):
            with self.subTest(level=level, expanded=expanded, force=force):
                settings = {'filterLevel':level, 'includeDiscovered':expanded, 'forceIncludeImported':force,
                            'relevanceThreshold':'unused', 'paperIds':[E], 'groups':[{}]}
                self.review(settings, expected)
                result = self.inspect(settings, expected)
                self.assertNotIn('relevanceThreshold', result['params'])
                self.assertTrue(all(p['relevance'] is None for p in result['papers']))
        self.save(screeningScope='expanded')
        for expanded, force, expected in ((False,False,[B]), (True,False,[B,C]), (True,True,[B,A,C])):
            settings = {'filterLevel':'prefilter','includeDiscovered':expanded,'forceIncludeImported':force}
            self.review(settings, expected)
            self.inspect(settings, expected)
        self.assertFalse(self.h.http.judgments)

    def test_named_scores_come_only_from_selected_task_even_with_duplicate_titles(self):
        self.save(screeningScope='expanded', groups=[{'minCitations':2}])
        self.h.http.judgment_votes = {'Paper B':[False,False], 'Paper C':[True,False]}
        question = {'title':' 同名题目 ', 'summary':'一'}
        first = self.h.filter(researchQuestion=question, judgmentsPerPaper=2)
        self.assertCountEqual(first['params']['paperIds'], [B,C])
        self.save(groups=[{}])
        self.h.http.judgment_votes = {'Paper B':[True], 'Paper C':[False]}
        second = self.h.filter(researchQuestion={**question, 'summary':'二'})
        self.save(screeningScope='imported', groups=[{'minCitations':999}])
        settings = {'filterLevel':'ai','filterTaskId':first['id'],'filterTitle':'forged',
                    'includeDiscovered':True,'relevanceThreshold':0}
        self.inspect(settings, [C])
        self.inspect({**settings, 'relevanceThreshold':.5}, [])
        self.inspect({**settings, 'includeDiscovered':False}, [])
        self.inspect({**settings, 'filterTaskId':second['id']}, [B,A,D])
        settings['forceIncludeImported'] = True
        source = self.inspect(settings, [B,A,C])
        self.assertEqual(source['params']['filterTitle'], '同名题目')
        self.assertEqual([p['relevance'] for p in source['papers']], [0,None,.5])
        self.assertEqual(self.h.get()['papers'][B].assessment['taskId'], second['id'])
        direct = self.review(settings, [B,A,C])
        self.assertEqual([row['relevance'] for row in direct['papers']], [0,None,.5])
        self.assertEqual(direct['params']['selection']['filterTaskId'], first['id'])
        self.h.service.delete_history(first['id'])
        linked = {'inspectionId':source['taskId'], 'filterLevel':'none'}
        self.review(linked, [B,A,C])
        exported = self.h.run('export', linked)
        with zipfile.ZipFile(self.h.service.export_path(exported['id'])) as archive:
            rows = list(csv.DictReader(io.StringIO(archive.read('papers_meta.csv').decode('utf-8-sig'))))
        self.assertEqual([row['relevance'] for row in rows], ['0%','','50%'])
        self.assertTrue(all(row['AI 筛选标题']=='同名题目' and row['AI 筛选任务 ID']==first['id'] for row in rows))
        self.assertEqual(self.h.store.export_snapshot(source['taskId'], final=True), source)
        self.assertEqual(len(self.h.http.judgments), 6)

    def test_resuming_earlier_task_restores_completed_scores_and_only_retries_incomplete(self):
        self.h.http.judgment_votes = {'Paper A':[True,None], 'Paper B':[True,True]}
        first = self.h.filter(judgmentsPerPaper=2)
        self.assertEqual(first['status'], 'partial')
        self.h.http.judgment_votes = {'Paper A':[False], 'Paper B':[False]}
        self.h.filter()
        self.save(screeningScope='expanded')
        self.h.http.judgment_votes = {'Paper A':[True,True]}
        self.h.http.judgments.clear()
        resumed = self.h.service.resume(first['id'], background=False)
        self.assertEqual(resumed['status'], 'completed', resumed['error'])
        self.assertEqual(len(self.h.http.judgments), 1)
        workspace = self.h.get()
        self.assertEqual(workspace['activeFilter'], first['id'])
        for pid in (A,B):
            self.assertEqual(workspace['papers'][pid].assessment['taskId'], first['id'])
            self.assertEqual(workspace['papers'][pid].relevance, 1)
        self.inspect({'filterLevel':'ai','filterTaskId':first['id'],'includeDiscovered':True}, [B,A])

    def test_frozen_scores_survive_resume_and_force_keeps_missing_graph_record(self):
        self.save(screeningScope='expanded', direction='references', sourceId=A)
        task = self.h.filter()
        self.assertCountEqual(task['params']['paperIds'], [A,B,C])
        settings = {'filterLevel':'ai','includeDiscovered':True,'filterTaskId':task['id'],
                    'forceIncludeImported':True,'strictPagination':True}
        with patch.object(self.h.client, 'graphs', side_effect=Cancelled('中断')):
            inspection = self.h.run('inspect', settings)
        self.assertEqual(inspection['status'], 'cancelled')
        self.h.service.delete_history(task['id'])
        self.h.import_ids(E)
        del self.h.http.records[A]
        service = Service(self.h.store, self.h.client, self.h.root/'exports')
        resumed = service.resume(inspection['id'], background=False)
        self.assertEqual(resumed['status'], 'completed', resumed['error'])
        snapshot = service.inspection_graph(resumed['id'])
        self.assertEqual([p['paperId'] for p in snapshot['papers']], [B,A])
        self.assertTrue(any(w['kind']=='graphUnavailable' and w['paperId']==A for w in snapshot['warnings']))

    def test_force_bypasses_metadata_and_author_checks_during_refresh(self):
        self.save(screeningScope='expanded', groups=[{'minCitations':3,'minLastAuthorCitations':500}])
        self.h.http.records[B]['authors'] = [{'authorId':'forced'}]
        self.h.http.records[C]['authors'] = [{'authorId':'checked'}]
        self.h.http.authors['checked'] = {'authorId':'checked','citationCount':500}
        settings = {'filterLevel':'prefilter','forceIncludeImported':True,'includeDiscovered':True,'refreshMetadata':True}
        self.inspect(settings, [B,A,C])
        self.assertEqual([call['payload']['ids'] for call in self.h.http.calls if call['path']=='/author/batch'],
                         [['checked'],['checked']])

    def test_reject_invalid_scope_or_task_before_saving_anything(self):
        for value in ('all', None, True, [], {}):
            with self.assertRaises(ValueError):
                self.save(screeningScope=value)
        with self.assertRaises(ValueError):
            self.save(groups=[{'screeningScope':'expanded'}])
        task = self.h.filter()
        other = self.h.store.create_workspace()['id']
        with self.assertRaises(ValueError):
            self.h.service.filter_scores(task['id'], other)
        self.h.service.delete_history(task['id'])
        count = len(self.h.store.list_tasks(self.h.id))
        self.h.http.calls.clear()
        for options in ({'filterLevel':'fake'}, {'filterLevel':'prefilter','includeDiscovered':1},
                        {'forceIncludeImported':'true'}, {'filterLevel':'ai'},
                        {'filterLevel':'ai','filterTaskId':task['id']},
                        {'filterLevel':'ai','filterTaskId':self.h.store.list_tasks(self.h.id)[0]['id']},
                        {'filterLevel':'ai','filterTaskId':'invalid','relevanceThreshold':True}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.h.run('inspect', options)
        self.assertFalse(self.h.http.calls)
        self.assertEqual(len(self.h.store.list_tasks(self.h.id)), count)
