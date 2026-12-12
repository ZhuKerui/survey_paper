"""Metadata prefiltering must reduce actual AI requests before judgments start."""
import json
import os
import threading
import unittest
from unittest.mock import patch

from paper_atlas_v2 import Paper
from paper_atlas_v2.papers import prefilter_filters
from paper_atlas_v2.storage import Store
from tests_v2.support import Harness, A, B, C, D, E, F, record


class PrefilterTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.close)
        self.environment = patch.dict(os.environ, {'OPENAI_API_KEY':'test-only'})
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def prepare(self):
        self.h.service.save_prefilter(self.h.id, {'screeningScope':'expanded'})
        self.h.http.records[A] = record(A, references=[B,C,D,E,F])
        for pid,count,value,abstract,last in (
                (B,5,'2025-06-01','Good abstract','high'),
                (C,6,None,'Good abstract','low'),
                (D,None,'2025-06-01','Good abstract','high'),
                (E,5,'2024-06-01','Good abstract','high'),
                (F,5,'2025-06-01',' \n ','high')):
            self.h.http.records[pid] = record(pid, citationCount=count, publicationDate=value,
                abstract=abstract, authors=[{'authorId':'first'}, {'authorId':last}])
        self.h.http.authors = {key:{'authorId':key,'citationCount':count} for key,count in
                               (('first',0),('high',1000),('low',999))}
        self.h.import_ids(A)
        self.assertEqual(self.h.run('discover')['status'], 'completed')

    def test_combined_prefilter_limits_actual_ai_calls_and_ignores_client_scope_override(self):
        self.prepare()
        self.h.store.edit_paper(self.h.id, D, lambda p:p.set_assessment({'votes':{'relevant':1,'valid':1,'failed':0}}))
        criteria = {'minCitations':5, 'minLastAuthorCitations':1000, 'dateFrom':'2025-06-01',
                    'dateTo':'2025-06-01', 'allowEmptyDate':False, 'requireAbstract':True}
        self.h.service.save_prefilter(self.h.id, criteria)
        task = self.h.filter(paperIds=[A,B,C,D,E,F], prefilter={})
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual(task['params']['paperIds'], [B])
        self.assertEqual(task['params']['prefilter'], {**criteria,'screeningScope':'expanded','requirePdf':False,'venues':[]})
        self.assertEqual(len(self.h.http.judgments), 1)
        payload = json.loads(self.h.http.judgments[0]['messages'][1]['content'])
        self.assertEqual(payload['title'], self.h.http.records[B]['title'])
        self.assertEqual(self.h.get()['papers'][D].relevance, 1, 'Excluded papers retain their prior scores')
        self.assertIsNone(self.h.get()['papers'][A].relevance)

    def test_metadata_criteria_do_not_require_an_ai_score_and_include_boundaries(self):
        criteria = prefilter_filters({'minCitations':0,'minLastAuthorCitations':0,
            'dateFrom':'2025-06-01','dateTo':'2025-06-01','requireAbstract':True})
        paper = Paper.from_sources(record(B, citationCount=0, publicationDate='2025-06-01',
                                          authors=[{'authorId':'last'}]))
        paper.set_last_author_metrics({'authorId':'last','citationCount':0})
        self.assertIsNone(paper.relevance)
        self.assertTrue(paper.matches_prefilter(criteria))
        paper.citation_count = None
        self.assertIn('论文引用量未知或低于下限', paper.prefilter_exclusions(criteria))
        paper.citation_count = 0
        paper.last_author['citationCount'] = None
        self.assertFalse(paper.matches_prefilter(criteria))
        paper.last_author['citationCount'] = 0
        paper.date = ''
        self.assertTrue(paper.matches_prefilter(criteria))
        self.assertFalse(paper.matches_prefilter({**criteria,'allowEmptyDate':False}))
        paper.date = '2025-05-31'
        self.assertFalse(paper.matches_prefilter(criteria))
        paper.date = '2025-06-01';paper.abstract = ' \n '
        self.assertIn('论文摘要为空', paper.prefilter_exclusions(criteria))

    def test_saved_conditions_survive_restart_and_are_isolated_per_workspace(self):
        saved = prefilter_filters({'minCitations':20,'requireAbstract':True})
        self.h.service.save_prefilter(self.h.id, saved)
        self.assertEqual(Store(self.h.store.path).get_workspace(self.h.id)['prefilter'], saved)
        other = self.h.store.create_workspace('Other')
        self.assertEqual(other['prefilter'], prefilter_filters({}))
        self.assertEqual(self.h.http.calls, [], 'Local prefiltering requires no upstream API')

    def test_legacy_workspace_uses_last_export_metadata_conditions_without_relevance_threshold(self):
        with self.h.store.connection() as connection:
            value = json.loads(connection.execute('SELECT value FROM workspaces WHERE id=?',(self.h.id,)).fetchone()[0])
            value.pop('prefilter')
            connection.execute('UPDATE workspaces SET value=? WHERE id=?',(json.dumps(value),self.h.id))
        task = {'id':'f'*32,'workspaceId':self.h.id,'kind':'export','status':'completed','created':1,
                'params':{'minCitations':10,'allowEmptyDate':False,'relevanceThreshold':.8}}
        self.h.store.create_task(task)
        expected = prefilter_filters(task['params'])
        self.assertEqual(self.h.get()['prefilter'], expected)
        self.assertNotIn('relevanceThreshold', self.h.get()['prefilter'])
        self.h.service.save_prefilter(self.h.id, {'requireAbstract':True})
        self.assertEqual(self.h.get()['prefilter'], prefilter_filters({'requireAbstract':True}))
        self.assertEqual(self.h.store.get_task(task['id'])['params']['relevanceThreshold'], .8)

    def test_invalid_or_busy_updates_do_not_change_saved_conditions_or_create_tasks(self):
        before = self.h.get()['prefilter']
        for value in ({'minCitations':-1},{'minCitations':True},{'minLastAuthorCitations':1.5},
                      {'dateFrom':'2025-02-30'},{'dateFrom':'2025-06-02','dateTo':'2025-06-01'},
                      {'allowEmptyDate':1},{'requireAbstract':'true'}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.h.service.save_prefilter(self.h.id, value)
        self.h.service.active[self.h.id] = {'cancel':threading.Event()}
        try:
            with self.assertRaises(ValueError):
                self.h.service.save_prefilter(self.h.id, {'screeningScope':'expanded','minCitations':5})
        finally:
            self.h.service.active.pop(self.h.id)
        self.assertEqual(self.h.get()['prefilter'], before)
        self.assertEqual(self.h.store.list_tasks(self.h.id), [])

    def test_source_and_direction_intersect_prefilter_and_empty_scope_makes_no_ai_request(self):
        self.prepare()
        self.h.service.save_prefilter(self.h.id, {'includeImported':False,'minCitations':6})
        count = len(self.h.store.list_tasks(self.h.id))
        with self.assertRaises(ValueError):
            self.h.filter(sourceId=A, direction='citations')
        self.assertEqual(len(self.h.store.list_tasks(self.h.id)), count)
        self.assertFalse(self.h.http.judgments)
        task = self.h.filter(sourceId=A, direction='references')
        self.assertEqual(task['params']['paperIds'], [C])
        self.assertEqual(len(self.h.http.judgments), 1)

    def test_export_inherits_saved_metadata_conditions(self):
        self.prepare()
        criteria = {'minCitations':5,'minLastAuthorCitations':1000,'dateFrom':'2025-06-01',
                    'dateTo':'2025-06-01','allowEmptyDate':False,'requireAbstract':True}
        self.h.service.save_prefilter(self.h.id, criteria)
        self.h.filter()
        exported = self.h.run('export', {'relevanceThreshold':0})
        self.assertEqual(exported['status'],'completed',exported['error'])
        self.assertEqual(exported['params']['paperIds'], [A,B])
        self.assertEqual(exported['stats']['papers'], 2)
        for key,value in criteria.items():
            self.assertEqual(exported['params'][key], value)

    def test_groups_use_or_with_whole_group_and_and_report_each_failed_group(self):
        criteria = prefilter_filters({'groups':[
            {'minCitations':10,'dateTo':'2024-12-31','allowEmptyDate':False},
            {'minCitations':100,'dateFrom':'2025-01-01','requireAbstract':True,'allowEmptyDate':False}]})
        paper = Paper.from_sources(record(B,citationCount=10,publicationDate='2025-06-01'))
        reasons = paper.prefilter_exclusions(criteria)
        self.assertEqual(len(reasons), 2, 'Conditions from different groups cannot be mixed')
        self.assertIn('条件组 1：论文日期超出范围', reasons)
        self.assertIn('条件组 2：论文引用量未知或低于下限', reasons)
        paper.date = '2024-12-31'
        self.assertTrue(paper.matches_prefilter(criteria))
        paper.date = '2025-01-01';paper.citation_count = 100
        self.assertTrue(paper.matches_prefilter(criteria))
        paper.abstract = ' \n '
        self.assertFalse(paper.matches_prefilter(criteria))
        self.assertTrue(paper.matches_prefilter(prefilter_filters({'groups':[{}, *criteria['groups']]})),
                        'An unrestricted OR group passes every paper')

    def test_groups_persist_and_limit_actual_ai_calls_to_the_deduplicated_union(self):
        self.prepare()
        saved = prefilter_filters({'screeningScope':'expanded','groups':[
            {'minCitations':5,'minLastAuthorCitations':1000,'dateFrom':'2025-06-01',
             'allowEmptyDate':False,'requireAbstract':True},
            {'minCitations':6,'requireAbstract':True},
            {'minCitations':5,'dateTo':'2024-12-31','allowEmptyDate':False,'requireAbstract':True},
            {'minCitations':6,'requireAbstract':True}]})
        self.h.service.save_prefilter(self.h.id,saved)
        self.assertEqual(Store(self.h.store.path).get_workspace(self.h.id)['prefilter'],saved)
        self.assertEqual(self.h.store.create_workspace('Other')['prefilter'],prefilter_filters({}))
        self.h.http.judgment_votes['Paper C']=[True]
        task = self.h.filter(paperIds=[A,D,F],prefilter={'groups':[{}]})
        self.assertEqual(task['status'],'completed',task['error'])
        self.assertCountEqual(task['params']['paperIds'],[B,C,E])
        self.assertEqual(task['params']['prefilter'],saved)
        self.assertEqual(len(self.h.http.judgments),3)
        exported = self.h.run('export',{'relevanceThreshold':0})
        self.assertEqual(exported['status'],'completed',exported['error'])
        self.assertEqual(exported['params']['groups'],saved['groups'])
        self.assertEqual(exported['stats']['papers'],4)
        self.assertCountEqual([p['paperId'] for p in self.h.store.export_snapshot(exported['id'],final=True)['papers']],[A,B,C,E])

    def test_invalid_groups_are_rejected_atomically_and_group_count_has_no_fixed_limit(self):
        saved = prefilter_filters({'groups':[{'minCitations':index} for index in range(150)]})
        self.h.service.save_prefilter(self.h.id,saved)
        self.assertEqual(len(self.h.get()['prefilter']['groups']),150)
        for groups in (None,{},'bad',[],[None],[[]],[{'groups':[{}]}],
                       [{},{'minCitations':-1}],[{},{'dateFrom':'2025-02-30'}],
                       [{},{'allowEmptyDate':1}],[{},{'requireAbstract':'true'}]):
            with self.subTest(groups=groups), self.assertRaises(ValueError):
                self.h.service.save_prefilter(self.h.id,{'groups':groups})
        with self.assertRaisesRegex(ValueError,'条件组 2'):
            prefilter_filters({'groups':[{}, {'dateFrom':'2026-01-01','dateTo':'2025-01-01'}]})
        self.assertEqual(self.h.get()['prefilter'],saved)
        self.assertFalse(self.h.http.calls)

    def test_grouped_export_resolves_authors_only_for_papers_that_need_that_branch(self):
        self.h.import_ids(A,B,C,D,E)
        self.h.score_imported_for_export()
        for pid, authors, date in (
                (A,[{'authorId':'high'}],'2024-06-01'),
                (B,[{'authorId':'low'}],'2024-06-01'),
                (C,[{'authorId':'bypass'}],'2025-06-01'),
                (D,[],'2024-06-01'),
                (E,[{'authorId':'overlap'}],'2025-06-01')):
            self.h.http.records[pid].update(authors=authors,publicationDate=date,citationCount=5)
            self.h.store.edit_paper(self.h.id,pid,lambda p,date=date:(p.update(date=date,citationCount=5)))
        self.h.http.authors = {key:{'authorId':key,'citationCount':count} for key,count in
                               (('high',100),('low',99),('bypass',0),('overlap',100))}
        self.h.http.calls.clear()
        saved = prefilter_filters({'groups':[
            {'minCitations':5,'minLastAuthorCitations':100},
            {'dateFrom':'2025-01-01','allowEmptyDate':False}]})
        self.h.service.save_prefilter(self.h.id,saved)
        task = self.h.run('export')
        self.assertEqual(task['status'],'completed',task['error'])
        snapshot = self.h.store.export_snapshot(task['id'],final=True)
        self.assertEqual([p['paperId'] for p in snapshot['papers']],[A,C,E])
        self.assertEqual(snapshot['params']['groups'],saved['groups'])
        author_ids = [pid for call in self.h.http.calls if call['path']=='/author/batch' for pid in call['payload']['ids']]
        self.assertEqual(set(author_ids),{'high','low'},'Papers passing the date branch need no author metric query')
        self.assertEqual(task['stats']['authors'],{'checkedPapers':3,'unknownPapers':1,'belowMinimumPapers':1,'passedPapers':1})
        excluded = {d['paperId']:d['reasons'] for d in snapshot['decisions'] if not d['selected']}
        self.assertIn('条件组 1',excluded[D][0])
        self.assertIn('条件组 2',excluded[D][1])

    def test_grouped_refresh_and_final_graph_metadata_are_rechecked_with_or(self):
        self.h.http.records[A].update(citationCount=1,publicationDate='2024-06-01')
        self.h.import_ids(A)
        self.h.score_imported_for_export()
        saved = prefilter_filters({'groups':[{'minCitations':10},{'dateFrom':'2025-01-01','allowEmptyDate':False}]})
        self.h.service.save_prefilter(self.h.id,saved)
        self.h.http.records[A]['publicationDate']='2025-06-01'
        refreshed = self.h.run('export',{'refreshMetadata':True})
        self.assertEqual(refreshed['status'],'completed',refreshed['error'])
        self.assertEqual(refreshed['stats']['papers'],1)
        self.h.http.records[A].update(citationCount=0,publicationDate='2024-06-01')
        # Citation counts can change during graph collection, invalidating one OR branch.
        self.h.service.save_prefilter(self.h.id,{'groups':[{'minCitations':1},{'minCitations':10}]})
        exported = self.h.run('export')
        self.assertEqual(exported['status'],'completed',exported['error'])
        self.assertEqual(exported['stats']['papers'],0)

    def test_resumed_ai_task_keeps_its_frozen_groups(self):
        self.prepare()
        saved = prefilter_filters({'screeningScope':'expanded','groups':[{'minCitations':6},{'dateTo':'2024-12-31','allowEmptyDate':False}]})
        self.h.service.save_prefilter(self.h.id,saved)
        def cancel(call):
            if call['path']=='/v1/chat/completions':
                self.h.service.cancel(self.h.service.active[self.h.id]['task']['id'])
        self.h.http.hook=cancel
        task=self.h.filter()
        self.assertEqual(task['status'],'cancelled')
        self.h.http.hook=None
        self.h.service.save_prefilter(self.h.id,{'groups':[{}]})
        resumed=self.h.service.resume(task['id'],background=False)
        self.assertEqual(resumed['status'],'completed',resumed['error'])
        self.assertCountEqual(resumed['params']['paperIds'],[C,E])
        self.assertEqual(resumed['params']['paperIds'],task['params']['paperIds'])
        self.assertEqual(resumed['params']['prefilter'],saved)
        self.assertEqual(len(self.h.http.judgments),2)

    def test_export_resolves_distinct_author_thresholds_within_their_own_groups(self):
        self.h.http.authors={key:{'authorId':key,'citationCount':count}
                             for key,count in (('medium',5),('high',100),('low',99))}
        for pid,count,author in ((A,10,'medium'),(B,1,'high'),(C,1,'low'),(D,1,'unknown')):
            self.h.http.records[pid].update(citationCount=count,authors=[{'authorId':author}])
        self.h.import_ids(A,B,C,D)
        self.h.score_imported_for_export()
        self.h.service.save_prefilter(self.h.id,{'groups':[
            {'minCitations':10,'minLastAuthorCitations':5},
            {'minCitations':1,'minLastAuthorCitations':100}]})
        task=self.h.run('export')
        self.assertEqual(task['status'],'completed',task['error'])
        snapshot=self.h.store.export_snapshot(task['id'],final=True)
        self.assertEqual([p['paperId'] for p in snapshot['papers']],[A,B])
        self.assertEqual(task['stats']['authors'],{'checkedPapers':4,'unknownPapers':1,'belowMinimumPapers':1,'passedPapers':2})

    def test_resumed_export_keeps_frozen_groups_and_legacy_export_override_still_works(self):
        for pid,count,value in ((A,10,'2024-06-01'),(B,1,'2025-06-01'),(C,0,'2024-06-01')):
            self.h.http.records[pid].update(citationCount=count,publicationDate=value)
        self.h.import_ids(A,B,C)
        self.h.score_imported_for_export()
        saved=prefilter_filters({'groups':[{'minCitations':10},{'dateFrom':'2025-01-01','allowEmptyDate':False}]})
        self.h.service.save_prefilter(self.h.id,saved)
        def cancel(call):
            if 'references.paperId' in call['params'].get('fields',''):
                self.h.service.cancel(self.h.service.active[self.h.id]['task']['id'])
        self.h.http.hook=cancel
        task=self.h.run('export')
        self.assertEqual(task['status'],'cancelled')
        self.h.http.hook=None
        self.h.service.save_prefilter(self.h.id,{'groups':[{'minCitations':999}]})
        resumed=self.h.service.resume(task['id'],background=False)
        self.assertEqual(resumed['status'],'completed',resumed['error'])
        self.assertEqual(resumed['params']['groups'],saved['groups'])
        self.assertEqual(resumed['params']['paperIds'],[A,B])
        self.assertEqual(resumed['stats']['papers'],2)
        legacy=self.h.run('export',{'minCitations':10})
        self.assertEqual(legacy['status'],'completed',legacy['error'])
        self.assertNotIn('groups',legacy['params'])
        self.assertEqual(legacy['params']['paperIds'],[A])

    def cancelled_filter(self):
        self.h.http.records[A] = record(A, references=[B,C,D])
        for pid,count in ((B,5),(C,1),(D,5)):
            self.h.http.records[pid] = record(pid,citationCount=count)
        self.h.import_ids(A);self.h.run('discover')
        self.h.service.save_prefilter(self.h.id, {'screeningScope':'expanded','minCitations':5})
        def cancel(call):
            if call['path']=='/v1/chat/completions':
                self.h.service.cancel(self.h.service.active[self.h.id]['task']['id'])
        self.h.http.hook=cancel
        task=self.h.filter()
        self.assertEqual(task['status'],'cancelled')
        self.h.http.hook=None
        return task

    def test_resumed_task_keeps_its_frozen_conditions_and_does_not_add_new_candidates(self):
        task=self.cancelled_filter()
        self.h.service.save_prefilter(self.h.id, {})
        resumed=self.h.service.resume(task['id'],background=False)
        self.assertEqual(resumed['status'],'completed',resumed['error'])
        self.assertEqual(resumed['params']['paperIds'],[B,D])
        self.assertEqual(resumed['params']['prefilter']['minCitations'],5)
        self.assertEqual(len(self.h.http.judgments),2)
        self.assertIsNone(self.h.get()['papers'][C].assessment)

    def test_legacy_unfinished_task_is_upgraded_before_resuming(self):
        task=self.cancelled_filter()
        old=self.h.store.get_task(task['id'],include_results=False)
        old['params'].pop('prefilter');old['params']['paperIds']=[B,C,D]
        self.h.store.save_task(old)
        resumed=self.h.service.resume(task['id'],background=False)
        self.assertEqual(resumed['status'],'completed',resumed['error'])
        self.assertEqual(resumed['params']['paperIds'],[B,D])
        self.assertEqual(resumed['params']['prefilter']['minCitations'],5)
        self.assertIsNone(self.h.get()['papers'][C].assessment)
