"""Venue selections are OR within a group, AND with its other criteria."""
import os
import unittest
from unittest.mock import patch

from paper_atlas_v2 import Paper
from paper_atlas_v2.papers import prefilter_filters
from paper_atlas_v2.storage import Store
from tests_v2.support import Harness, A, B, C, D, E, F, record


class VenueFilterTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.close)
        environment = patch.dict(os.environ, {'OPENAI_API_KEY':'test-only'})
        environment.start()
        self.addCleanup(environment.stop)

    def prepare(self):
        self.h.http.records[A] = record(A,references=[B,C,D,E,F],venue='Seed Venue')
        for pid,venue,count in ((B,'ICLR',10),(C,'NeurIPS',5),(D,'ACL',8),(E,None,50),(F,'ACL',100)):
            self.h.http.records[pid] = record(pid,venue=venue,citationCount=count)
        self.h.http.judgment_votes['Paper C'] = [True]
        self.h.import_ids(A)
        self.h.run('discover')

    def test_multi_venue_selection_is_and_with_group_criteria_and_or_between_groups(self):
        criteria = prefilter_filters({'groups':[
            {'venues':['ICLR','NeurIPS'],'minCitations':5},
            {'venues':['ACL'],'minCitations':100}]})
        paper = Paper.from_sources(record(B,venue='ICLR',citationCount=5))
        self.assertTrue(paper.matches_prefilter(criteria))
        paper.venue = 'NeurIPS'
        self.assertTrue(paper.matches_prefilter(criteria))
        paper.citation_count = 4
        self.assertFalse(paper.matches_prefilter(criteria))
        paper.venue = 'ACL';paper.citation_count = 5
        self.assertFalse(paper.matches_prefilter(criteria),'Venue and count cannot come from different groups')
        paper.citation_count = 100
        self.assertTrue(paper.matches_prefilter(criteria))
        paper.venue = ' ICLR '
        self.assertTrue(paper.matches_prefilter(criteria))
        for venue in (None,'',' \n ','iclr','ICLR Workshops'):
            paper.venue = venue
            self.assertFalse(paper.matches_prefilter(criteria))
            self.assertIn('venue 未提供或不在所选范围',paper.prefilter_exclusions(criteria)[0])
        self.assertTrue(paper.matches_prefilter(prefilter_filters({})))
        self.assertTrue(paper.matches_prefilter(prefilter_filters({'groups':[{}, *criteria['groups']]})))

    def test_venues_normalize_and_invalid_lists_do_not_replace_saved_conditions(self):
        saved = prefilter_filters({'groups':[{'venues':[' ICLR ','NeurIPS','ICLR']},{'venues':[]}]})
        self.assertEqual(saved['groups'][0]['venues'],['ICLR','NeurIPS'])
        self.assertEqual(prefilter_filters({})['venues'],[])
        self.h.service.save_prefilter(self.h.id,saved)
        for value in (None,'ICLR',{},True,[None],[''],[' \n '],[1],[['ICLR']]):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError,'条件组 2.*venue'):
                self.h.service.save_prefilter(self.h.id,{'groups':[{}, {'venues':value}]})
        self.assertEqual(self.h.get()['prefilter'],saved)
        self.assertFalse(self.h.http.calls)

    def test_selections_survive_restart_and_stay_separate_between_groups_and_workspaces(self):
        saved = prefilter_filters({'includeImported':True,'groups':[
            {'venues':['ICLR','NeurIPS']},{'venues':['ACL & <Workshop> "2026"']}]})
        self.h.service.save_prefilter(self.h.id,saved)
        self.assertEqual(Store(self.h.store.path).get_workspace(self.h.id)['prefilter'],saved)
        self.assertEqual(self.h.store.create_workspace('Other')['prefilter']['venues'],[])
        self.h.service.save_prefilter(self.h.id,{'includeImported':False})
        self.assertEqual(self.h.get()['prefilter']['groups'],saved['groups'])
        defaults = prefilter_filters({'groups':[{},{}]})
        defaults['groups'][0]['venues'].append('Only this group')
        self.assertEqual(defaults['groups'][1]['venues'],[])

    def test_real_ai_and_export_use_deduplicated_venue_union_and_global_import_scope(self):
        self.prepare()
        groups = [{'venues':['ICLR','NeurIPS'],'minCitations':5},
                  {'venues':['ACL'],'minCitations':100}, {'venues':['ICLR'],'minCitations':10}]
        for include in (False,True):
            with self.subTest(include=include):
                criteria = self.h.service.save_prefilter(self.h.id,{'includeImported':include,'groups':groups})['prefilter']
                before = len(self.h.http.judgments)
                task = self.h.filter(paperIds=[A,D,E],prefilter={'groups':[{}]})
                self.assertEqual(task['status'],'completed',task['error'])
                self.assertCountEqual(task['params']['paperIds'],[B,C,F])
                self.assertEqual(task['params']['prefilter'],criteria)
                self.assertEqual(len(self.h.http.judgments)-before,3)
                self.assertIsNone(self.h.get()['papers'][A].assessment)
                exported = self.h.run('export')
                self.assertEqual(exported['status'],'completed',exported['error'])
                snapshot = self.h.store.export_snapshot(exported['id'],final=True)
                self.assertCountEqual([p['paperId'] for p in snapshot['papers']],[B,C,F] if include else [A,B,C,F])
                self.assertEqual(snapshot['params']['groups'],criteria['groups'])

    def test_export_refresh_can_recover_a_new_venue_and_graph_changes_are_rechecked(self):
        self.h.http.records[A]['venue'] = 'ICLR'
        self.h.import_ids(A)
        self.h.score_imported_for_export()
        self.h.service.save_prefilter(self.h.id,{'groups':[{'venues':['NeurIPS']}]})
        self.h.http.records[A]['venue'] = 'NeurIPS'
        self.assertEqual(self.h.run('export')['stats']['papers'],0)
        refreshed = self.h.run('export',{'refreshMetadata':True})
        self.assertEqual(refreshed['status'],'completed',refreshed['error'])
        self.assertEqual(refreshed['stats']['papers'],1)
        self.h.http.records[A]['venue'] = 'ACL'
        exported = self.h.run('export')
        self.assertEqual(exported['status'],'completed',exported['error'])
        self.assertEqual(exported['params']['paperIds'],[A])
        self.assertEqual(exported['stats']['papers'],0)
        snapshot = self.h.store.export_snapshot(exported['id'],final=True)
        self.assertIn('venue 未提供或不在所选范围',snapshot['decisions'][0]['reasons'])

    def test_export_queries_authors_only_for_papers_matching_the_venue_condition(self):
        self.h.import_ids(A,B)
        self.h.score_imported_for_export()
        for pid,venue,author in ((A,'ICLR','high'),(B,'ACL','other')):
            self.h.http.records[pid].update(venue=venue,authors=[{'authorId':author}])
            self.h.store.edit_paper(self.h.id,pid,lambda p,venue=venue:p.update(venue=venue))
        self.h.http.authors['high'] = {'authorId':'high','citationCount':100}
        self.h.http.calls.clear()
        self.h.service.save_prefilter(self.h.id,{'groups':[{'venues':['ICLR'],'minLastAuthorCitations':100}]})
        task = self.h.run('export')
        self.assertEqual(task['status'],'completed',task['error'])
        self.assertEqual(task['params']['paperIds'],[A])
        self.assertEqual(task['stats']['papers'],1)
        queried = [identifier for call in self.h.http.calls if call['path']=='/author/batch' for identifier in call['payload']['ids']]
        self.assertEqual(set(queried),{'high'})

    def test_cancelled_ai_keeps_frozen_venues_and_does_not_add_new_matches(self):
        self.prepare()
        saved = self.h.service.save_prefilter(self.h.id,{'screeningScope':'expanded','groups':[{'venues':['ICLR','NeurIPS']}]})['prefilter']
        def cancel(call):
            if call['path']=='/v1/chat/completions':
                self.h.service.cancel(self.h.service.active[self.h.id]['task']['id'])
        self.h.http.hook = cancel
        task = self.h.filter()
        self.assertEqual(task['status'],'cancelled')
        self.h.http.hook = None
        self.h.service.save_prefilter(self.h.id,{'groups':[{'venues':['ACL']}]})
        resumed = self.h.service.resume(task['id'],background=False)
        self.assertEqual(resumed['status'],'completed',resumed['error'])
        self.assertEqual(resumed['params']['prefilter'],saved)
        self.assertCountEqual(resumed['params']['paperIds'],[B,C])
        self.assertEqual(len(self.h.http.judgments),2)

    def test_cancelled_export_keeps_its_frozen_venue_selection(self):
        self.h.http.records[A]['venue'] = 'ICLR'
        self.h.import_ids(A)
        self.h.score_imported_for_export()
        self.h.service.save_prefilter(self.h.id,{'groups':[{'venues':['ICLR']}]})
        def cancel(call):
            if 'references.paperId' in call['params'].get('fields',''):
                self.h.service.cancel(self.h.service.active[self.h.id]['task']['id'])
        self.h.http.hook = cancel
        task = self.h.run('export')
        self.assertEqual(task['status'],'cancelled')
        self.h.http.hook = None
        self.h.service.save_prefilter(self.h.id,{'groups':[{'venues':['ACL']}]})
        resumed = self.h.service.resume(task['id'],background=False)
        self.assertEqual(resumed['status'],'completed',resumed['error'])
        self.assertEqual(resumed['params']['groups'][0]['venues'],['ICLR'])
        self.assertEqual(resumed['stats']['papers'],1)
