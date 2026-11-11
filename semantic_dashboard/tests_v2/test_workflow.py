import csv
import copy
import io
import os
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import patch
import zipfile

from tests_v2.support import Harness, A, B, C, D, E, record
from paper_atlas_v2.api import UpstreamError
from paper_atlas_v2.papers import accepted, relevance
from paper_atlas_v2.storage import Store
from paper_atlas_v2.workflow import Service
from tests_v2.test_api import error


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.close)
        patcher = patch.dict(os.environ, {'OPENAI_API_KEY':'test-only'})
        patcher.start()
        self.addCleanup(patcher.stop)

    def csvs(self, task):
        with zipfile.ZipFile(self.h.service.export_path(task['id'])) as archive:
            self.assertEqual(archive.namelist(),['papers.csv','citations.csv'])
            return tuple(list(csv.DictReader(io.StringIO(archive.read(name).decode('utf-8-sig')))) for name in archive.namelist())

    def prepare(self):
        self.assertEqual(self.h.import_ids(A)['status'],'completed')
        self.assertEqual(self.h.run('discover')['status'],'completed')

    def test_title_import_only_resolves_metadata_without_loading_graphs_or_ai(self):
        task = self.h.run('import',{'papers':[{'title':'Paper A'}]})
        self.assertEqual(task['status'],'completed')
        workspace = self.h.get()
        self.assertEqual(workspace['importedIds'],[A])
        paper = workspace['papers'][A]
        self.assertFalse(paper['metadataMissing'])
        self.assertIsNone(paper['references'])
        self.assertIsNone(paper['citations'])
        self.assertEqual(relevance(paper),1)
        self.assertEqual([c['path'] for c in self.h.http.calls],['/paper/search'])
        self.assertFalse(self.h.http.judgments)

    def test_paperid_and_batch_take_priority_over_a_mismatching_input_title(self):
        task = self.h.run('import',{'papers':[{'title':'Wrong title','paperId':A}]})
        self.assertEqual(task['status'],'completed')
        self.assertEqual(self.h.get()['papers'][A]['title'],'Paper A')
        self.assertEqual([c['path'] for c in self.h.http.calls],['/paper/batch'])
        self.assertEqual(self.h.http.calls[0]['payload']['ids'],[A])

    def test_csv_batch_optional_fields_dedup_and_full_metadata_without_api(self):
        text=f'简称,论文标题,paperId,abstract,citation number,date,relevance\nCustom,Paper A,{A},User abstract,0,2026-01-02,0%\nAgain,Paper A,{A},User abstract,0,2026-01-02,0%'
        task=self.h.run('import',{'csv':text})
        self.assertEqual(task['status'],'completed')
        self.assertEqual(self.h.http.calls,[])
        workspace=self.h.get()
        self.assertEqual(workspace['importedIds'],[A])
        self.assertEqual(len(workspace['imports']),2)
        self.assertEqual(workspace['papers'][A]['relevance'],1)
        self.assertEqual(workspace['papers'][A]['abstract'],'User abstract')

    def test_two_incomplete_id_rows_use_one_metadata_batch(self):
        self.h.import_ids(A,B)
        self.assertEqual(len(self.h.http.calls),1)
        self.assertEqual(self.h.http.calls[0]['payload']['ids'],[A,B])
        self.assertNotIn('references',self.h.http.calls[0]['params']['fields'])

    def test_ambiguous_titles_need_confirmation_and_cannot_be_silently_exported(self):
        self.h.http.search_results['Ambiguous']=[record(A,'Ambiguous'),record(B,'Ambiguous')]
        task=self.h.run('import',{'papers':[{'title':'Ambiguous'}]})
        self.assertEqual(task['status'],'partial')
        row=self.h.get()['imports'][0]
        self.assertEqual(row['status'],'review')
        with self.assertRaisesRegex(ValueError,'至少一篇'):
            self.h.run('export')
        with self.assertRaisesRegex(ValueError,'有效候选'):
            self.h.service.resolve_import(self.h.id,row['id'],C)
        self.h.service.resolve_import(self.h.id,row['id'],B)
        self.assertEqual(self.h.get()['importedIds'],[B])
        self.assertEqual(self.h.run('export')['status'],'completed')

    def test_fix_unmatched_row_retries_existing_row_without_duplicate_imports(self):
        self.h.run('import',{'papers':[{'title':'Not found'}]})
        row=self.h.get()['imports'][0]
        self.h.service.resolve_import(self.h.id,row['id'],replacement={'title':'Paper A','paperId':A})
        task=self.h.run('import',{'rowIds':[row['id']]})
        self.assertEqual(task['status'],'completed')
        self.assertEqual(len(self.h.get()['imports']),1)
        self.assertEqual(self.h.get()['imports'][0]['status'],'resolved')
        with self.assertRaises(ValueError):
            self.h.run('import',{'rowIds':['foreign-row']})

    def test_missing_abstract_date_stay_visible_and_do_not_block_import_or_export(self):
        self.h.http.records[A].update(abstract=None,publicationDate=None)
        task=self.h.import_ids(A)
        self.assertEqual(task['status'],'completed')
        self.assertEqual(set(self.h.get()['papers'][A]['metadataMissing']),{'abstract','date'})
        self.assertTrue(task['warnings'])
        exported=self.h.run('export')
        self.assertEqual(exported['status'],'completed')
        papers,_=self.csvs(exported)
        self.assertEqual(papers[0]['abstract'],'')
        self.assertEqual(papers[0]['date'],'')

    def test_single_seed_fetches_related_metadata_without_second_lookup_or_second_hop(self):
        self.h.import_ids(A)
        self.h.http.calls.clear()
        task=self.h.run('discover')
        self.assertEqual(task['status'],'completed')
        self.assertEqual(self.h.http.calls[0]['path'],'/paper/'+A)
        self.assertIn('citations.paperId',self.h.http.calls[0]['params']['fields'])
        self.assertIn('references.abstract',self.h.http.calls[0]['params']['fields'])
        self.assertIn('citations.publicationDate',self.h.http.calls[0]['params']['fields'])
        self.assertEqual(len(self.h.http.calls),1)
        self.assertEqual(task['stats']['metadata']['skippedComplete'],2)
        self.assertEqual(task['stats']['metadata']['checked'],0)
        workspace=self.h.get()
        self.assertEqual(set(workspace['papers']),{A,B,C})
        self.assertEqual(workspace['papers'][A]['references'],[B])
        self.assertEqual(workspace['papers'][A]['citations'],[C])
        self.assertEqual(workspace['papers'][B]['abstract'],'Abstract for b')
        self.assertIsNone(workspace['papers'][B]['references'])
        self.assertIsNone(workspace['papers'][B]['citations'])
        self.assertNotIn(D,workspace['papers'],'Discovery must stay at one hop')

    def test_multiple_imports_use_batch_and_never_rediscover_the_originals(self):
        self.h.import_ids(A,B)
        self.h.http.calls.clear()
        self.h.run('discover')
        graph_call=self.h.http.calls[0]
        self.assertEqual(graph_call['path'],'/paper/batch')
        self.assertEqual(graph_call['payload']['ids'],[A,B])
        workspace=self.h.get()
        self.assertEqual({pid for pid,p in workspace['papers'].items() if not p['imported']},{C,D})
        self.assertTrue(all(relevance(workspace['papers'][pid])==1 for pid in (A,B)))

    def test_only_missing_papers_are_supplemented_and_new_fields_counted_once(self):
        self.h.import_ids(A)
        self.h.http.related_overrides[(A,'citations',C)] = {'abstract':None,'publicationDate':None,'citationCount':None}
        self.h.http.calls.clear()
        snapshots=[]
        save = self.h.store.save_task
        def capture(task):
            snapshots.append(copy.deepcopy(task['progress']))
            return save(task)
        with patch.object(self.h.store,'save_task',side_effect=capture):
            task = self.h.run('discover')
        self.assertEqual(task['status'],'completed')
        self.assertEqual([call['payload']['ids'] for call in self.h.http.calls if call['path']=='/paper/batch'],[[C]])
        stats = task['stats']['metadata']
        self.assertEqual((stats['discovered'],stats['skippedComplete'],stats['candidates'],stats['checked']),(2,1,1,1))
        self.assertEqual((stats['improved'],stats['unchanged'],stats['remainingMissing']),(1,0,0))
        self.assertEqual(stats['filledByField'],{'title':0,'url':0,'abstract':1,'citationCount':1,'date':1})
        self.assertEqual(self.h.get()['papers'][C]['citationCount'],0,'Zero is real newly obtained data')
        self.assertTrue(any(p.get('phase')=='搜索引用' and p['total']==1 for p in snapshots))
        self.assertTrue(any(p.get('phase')=='补齐元数据' and p['done']==0 and p['total']==1 for p in snapshots))
        self.assertEqual(task['progress']['done'],1)
        comparison = self.h.store.get_task(task['id'])['results'][0]
        self.assertEqual(set(comparison['filledFields']),{'abstract','citationCount','date'})

    def test_supplement_with_no_new_data_is_reported_as_zero_gain(self):
        self.h.http.records[C].update(abstract=None,publicationDate=None)
        self.h.import_ids(A)
        task = self.h.run('discover')
        stats = task['stats']['metadata']
        self.assertEqual(task['status'],'completed')
        self.assertEqual((stats['candidates'],stats['checked'],stats['improved'],stats['unchanged']),(1,1,0,1))
        self.assertEqual(stats['remainingMissing'],1)
        self.assertTrue(all(count==0 for count in stats['filledByField'].values()))
        self.assertEqual(set(self.h.get()['papers'][C]['metadataMissing']),{'abstract','date'})

    def test_complementary_metadata_across_sources_is_merged_before_supplement(self):
        self.h.http.records[A] = record(A,references=[C],citations=[C])
        self.h.http.records[B] = record(B,references=[C])
        self.h.http.related_overrides[(A,'references',C)] = {'abstract':None}
        self.h.http.related_overrides[(A,'citations',C)] = {'abstract':None}
        self.h.http.related_overrides[(B,'references',C)] = {'publicationDate':None}
        self.h.import_ids(A,B)
        self.h.http.calls.clear()
        task = self.h.run('discover')
        self.assertEqual(len(self.h.http.calls),1,'Complete union must not trigger a second batch')
        self.assertEqual(task['stats']['metadata']['skippedComplete'],1)
        self.assertEqual(task['stats']['metadata']['candidates'],0)
        paper = self.h.get()['papers'][C]
        self.assertEqual(paper['abstract'],'Abstract for c')
        self.assertEqual(paper['date'],'2025-09-12')
        self.assertEqual(len(paper['sources']),3)
        self.assertIsNone(paper['references'])

    def test_null_supplement_preserves_first_pass_metadata_and_counts_no_gain(self):
        self.h.http.related_overrides[(A,'citations',C)] = {'abstract':None}
        self.h.import_ids(A)
        def hook(call):
            if call['path']=='/paper/batch' and call['payload']['ids']==[C]:
                return [None]
        self.h.http.hook = hook
        task = self.h.run('discover')
        self.assertEqual(task['stats']['metadata']['unchanged'],1)
        paper = self.h.get()['papers'][C]
        self.assertEqual(paper['title'],'Paper C')
        self.assertEqual(paper['citationCount'],0)
        self.assertEqual(paper['date'],'2025-09-12')

    def test_updating_existing_values_is_not_counted_as_filling_missing_data(self):
        self.h.http.related_overrides[(A,'citations',C)] = {'abstract':None,'citationCount':3,'publicationDate':'2026-03-01'}
        self.h.http.records[C].update(abstract=None,citationCount=4)
        self.h.import_ids(A)
        task = self.h.run('discover')
        self.assertEqual(self.h.get()['papers'][C]['citationCount'],4)
        self.assertEqual(self.h.get()['papers'][C]['date'],'2026-03-01','A cached earlier date must not erase a known later revision')
        self.assertEqual(task['stats']['metadata']['improved'],0)
        self.assertEqual(task['stats']['metadata']['unchanged'],1)

    def test_cancelled_supplement_resumes_without_requerying_or_double_counting_finished_papers(self):
        ids = [str(n).zfill(40) for n in range(53)]
        self.h.http.records.update({pid:record(pid) for pid in ids})
        self.h.http.records[A] = record(A,references=ids)
        self.h.http.related_overrides.update({(A,'references',pid):{'abstract':None} for pid in ids})
        self.h.import_ids(A)
        original = self.h.store.save_result
        count=0
        def save(task_id,pid,result):
            nonlocal count
            original(task_id,pid,result)
            count+=1
            if count==50:
                self.h.service.cancel(task_id)
        with patch.object(self.h.store,'save_result',side_effect=save):
            task = self.h.run('discover')
        self.assertEqual(task['status'],'cancelled')
        self.assertEqual(task['stats']['metadata']['checked'],50)
        self.h.http.calls.clear()
        resumed = self.h.service.resume(task['id'],background=False)
        self.assertEqual(resumed['status'],'completed')
        self.assertEqual(resumed['stats']['metadata']['checked'],53)
        self.assertEqual(resumed['stats']['metadata']['improved'],53)
        self.assertEqual(resumed['stats']['metadata']['filledByField']['abstract'],53)
        self.assertEqual([call['payload']['ids'] for call in self.h.http.calls], [ids[50:]])
        self.assertEqual(len(self.h.store.get_task(task['id'])['results']),53)

    def test_ai_only_sees_discovered_papers_and_retains_effort_votes_and_settings(self):
        self.prepare()
        task=self.h.filter(effort='high',judgmentsPerPaper=3,concurrency=4,paperIds=[A])
        self.assertEqual(task['status'],'completed')
        payloads=self.h.http.judgments
        self.assertEqual(len(payloads),6)
        self.assertEqual({__import__('json').loads(p['input'])['title'] for p in payloads},{'Paper B','Paper C'})
        self.assertTrue(all(p['reasoning']=={'effort':'high'} for p in payloads))
        self.assertEqual(task['progress']['done'],6)
        self.assertEqual(task['progress']['total'],6)
        self.assertEqual(relevance(self.h.get()['papers'][A]),1)
        self.assertIsNone(self.h.get()['papers'][A]['assessment'])
        self.assertFalse(accepted(self.h.get()['papers'][C]))

    def test_only_originals_have_nothing_to_ai_filter(self):
        self.h.import_ids(A)
        with self.assertRaisesRegex(ValueError,'无需 AI'):
            self.h.filter()
        self.assertFalse(self.h.http.judgments)

    def test_ai_source_direction_scope_excludes_imported_and_other_direction(self):
        self.prepare()
        self.h.filter(sourceId=A,direction='references')
        self.assertEqual(len(self.h.http.judgments),1)
        self.assertEqual(__import__('json').loads(self.h.http.judgments[0]['input'])['title'],'Paper B')
        self.assertIsNone(self.h.get()['papers'][C]['assessment'])
        with self.assertRaises(ValueError):
            self.h.filter(sourceId=B)

    def test_promoting_a_discovered_paper_by_import_makes_it_permanently_default_passed(self):
        self.prepare();self.h.filter()
        self.assertFalse(accepted(self.h.get()['papers'][C]))
        self.h.import_ids(C)
        paper=self.h.get()['papers'][C]
        self.assertTrue(paper['imported'])
        self.assertTrue(accepted(paper))
        self.assertEqual(relevance(paper),1)
        before=len(self.h.http.judgments)
        self.h.filter()
        self.assertEqual(len(self.h.http.judgments)-before,1)
        with self.assertRaisesRegex(ValueError,'固定通过'):
            self.h.service.review(self.h.id,C,False)

    def test_seed_only_direct_export_completes_graphs_and_uses_ids(self):
        self.h.import_ids(A,B)
        self.h.http.calls.clear()
        task=self.h.run('export')
        self.assertEqual(task['status'],'completed')
        self.assertEqual(self.h.http.calls[0]['path'],'/paper/batch')
        papers,edges=self.csvs(task)
        self.assertEqual({p['paperId'] for p in papers},{A,B})
        self.assertTrue(all(p['relevance']=='100%' for p in papers))
        self.assertEqual({(e['source'],e['target']) for e in edges},{(A,B)})
        self.assertEqual(set(self.h.get()['papers']),{A,B},'Export must not add outside nodes')
        self.assertFalse(self.h.http.judgments)

    def test_default_export_skips_partial_pagination_and_strict_export_adds_internal_edge(self):
        self.h.http.records[A]=record(A,references=[B])
        self.h.http.records[B]=record(B)
        self.h.http.truncate[(A,'references')]=0
        self.h.import_ids(A,B)
        self.h.http.calls.clear()
        batch=self.h.run('export')
        self.assertFalse(batch['params']['strictPagination'])
        self.assertEqual(self.csvs(batch)[1],[])
        self.assertEqual([call['path'] for call in self.h.http.calls],['/paper/batch'])
        self.assertEqual(batch['stats']['graph']['requests'],0)
        self.assertEqual(batch['stats']['graph']['skippedDirections'],1)
        self.assertTrue(batch['warnings'])
        self.h.http.calls.clear()
        strict=self.h.run('export',{'strictPagination':True})
        self.assertEqual(strict['status'],'completed')
        self.assertEqual([call['path'] for call in self.h.http.calls],['/paper/'+A+'/references'])
        self.assertEqual(self.csvs(strict)[1],[{'source':A,'target':B}])
        s=strict['stats']['graph']
        self.assertEqual((s['requests'],s['papersWithNewEdges'],s['newInternalEdges']),(1,1,1))
        self.assertGreater(s['elapsedSeconds'],0)
        self.assertFalse(strict['warnings'],'Resolved default-mode warnings must be removed')
        reused=self.h.run('export',{'strictPagination':True})
        self.assertEqual(reused['stats']['graph']['requests'],0)
        self.assertEqual(reused['stats']['graph']['newInternalEdges'],0)

    def test_strict_gain_uses_all_batch_results_including_later_batches(self):
        self.h.http.truncate[(A,'references')]=0
        self.h.import_ids(A,B)
        with patch('paper_atlas_v2.api.BATCH_SIZE',1):
            task=self.h.run('export',{'strictPagination':True})
        self.assertEqual(task['status'],'completed')
        self.assertEqual(task['stats']['graph']['requests'],1)
        self.assertEqual(task['stats']['graph']['papersWithNewEdges'],0)
        self.assertEqual(task['stats']['graph']['newInternalEdges'],0,'A→B was already returned via B.citations in a later batch')

    def test_strict_new_edges_are_global_unique_internal_and_not_self_citations(self):
        self.h.http.records[A]=record(A,references=[B,B,A,D])
        self.h.http.records[B]=record(B,citations=[A])
        self.h.http.truncate[(A,'references')]=0
        self.h.http.truncate[(B,'citations')]=0
        self.h.import_ids(A,B)
        def delay(call):
            if call['path'].endswith(('/references','/citations')):self.h.clock.sleep(2)
        self.h.http.hook=delay
        task=self.h.run('export',{'strictPagination':True})
        self.assertEqual(task['status'],'completed')
        s=task['stats']['graph']
        self.assertEqual((s['requests'],s['checkedPapers'],s['papersWithNewEdges'],s['newInternalEdges']),(2,2,2,1))
        self.assertAlmostEqual(s['elapsedSeconds'],6.2)
        self.assertEqual(self.csvs(task)[1],[{'source':A,'target':B}])

    def test_strict_null_has_zero_gain_and_non_429_error_stops_without_zip(self):
        self.h.import_ids(A)
        self.h.http.unavailable.add((A,'references'))
        null=self.h.run('export',{'strictPagination':True})
        self.assertEqual(null['status'],'completed')
        self.assertEqual(null['stats']['graph']['requests'],1)
        self.assertEqual(null['stats']['graph']['newInternalEdges'],0)
        self.h.store.clear_cache()
        self.h.http.hook=lambda call:(_ for _ in ()).throw(error(503)) if call['path'].endswith('/references') else None
        failure=self.h.run('export',{'strictPagination':True})
        self.assertEqual(failure['status'],'failed')
        self.assertEqual(failure['stats']['graph']['requests'],1)
        self.assertFalse(self.h.service.export_path(failure['id']).exists())

    def test_strict_cancel_resume_preserves_baseline_and_accumulates_without_double_counting(self):
        self.h.http.records.update({A:record(A,references=[B]),B:record(B,references=[C]),C:record(C)})
        self.h.http.truncate.update({(A,'references'):0,(B,'references'):0})
        self.h.import_ids(A,B,C)
        def cancel(call):
            if call['path']=='/paper/'+A+'/references':
                self.h.service.cancel(self.h.service.active[self.h.id]['task']['id'])
        self.h.http.hook=cancel
        task=self.h.run('export',{'strictPagination':True})
        self.assertEqual(task['status'],'cancelled')
        self.assertEqual(task['stats']['graph']['requests'],1)
        self.assertEqual(task['stats']['graph']['newInternalEdges'],1)
        self.assertFalse(self.h.service.export_path(task['id']).exists())
        self.h.http.hook=None
        self.h.http.calls.clear()
        resumed=self.h.service.resume(task['id'],background=False)
        self.assertEqual(resumed['status'],'completed')
        self.assertEqual([call['path'] for call in self.h.http.calls],['/paper/'+B+'/references'])
        self.assertEqual(resumed['stats']['graph']['requests'],2)
        self.assertEqual(resumed['stats']['graph']['newInternalEdges'],2)
        self.assertEqual(resumed['stats']['graph']['papersWithNewEdges'],2)

    def test_strict_option_rejects_non_boolean_values(self):
        self.h.import_ids(A)
        for value in (None,1,'true',[]):
            with self.subTest(value=value),self.assertRaisesRegex(ValueError,'布尔'):
                self.h.run('export',{'strictPagination':value})

    def test_export_includes_manual_promotions_excludes_manual_rejections_and_preserves_rate(self):
        self.prepare();self.h.filter()
        self.h.service.review(self.h.id,C,True)
        self.h.service.review(self.h.id,B,False)
        self.h.http.calls.clear()
        task=self.h.run('export')
        papers,edges=self.csvs(task)
        self.assertEqual({p['paperId'] for p in papers},{A,C})
        self.assertEqual(next(p for p in papers if p['paperId']==C)['relevance'],'0%')
        graph_calls=[c for c in self.h.http.calls if c['path']=='/paper/batch' and 'references.paperId' in c['params']['fields']]
        self.assertEqual(graph_calls[0]['payload']['ids'],[C])
        self.assertEqual({(e['source'],e['target']) for e in edges},{(C,A)})
        self.assertNotIn(B,{e['source'] for e in edges})

    def test_export_omits_unassessed_or_failed_discovered_papers(self):
        self.prepare()
        before=self.h.run('export')
        self.assertEqual({p['paperId'] for p in self.csvs(before)[0]},{A})
        self.h.client.judge=lambda *args,**kwargs:(_ for _ in ()).throw(ValueError('Temporary AI error'))
        task=self.h.filter()
        self.assertEqual(task['status'],'failed')
        after=self.h.run('export')
        self.assertEqual({p['paperId'] for p in self.csvs(after)[0]},{A})

    def test_reexport_uses_cache_but_clear_cache_forces_new_queries_and_keeps_history(self):
        self.prepare();self.h.filter()
        self.h.run('export')
        before=len(self.h.http.calls)
        self.h.run('export')
        self.assertEqual(len(self.h.http.calls),before)
        old=self.h.get()
        self.assertGreater(self.h.store.clear_cache(),0)
        self.assertEqual(self.h.get(),old)
        self.h.http.records[A]['publicationDate']='2026-02-03'
        fresh=self.h.run('export')
        self.assertGreater(len(self.h.http.calls),before)
        self.assertEqual(self.h.get()['papers'][A]['date'],'2026-02-03')
        self.assertTrue(self.h.store.list_tasks(self.h.id,True))

    def test_unavailable_graph_warns_but_preserves_two_file_contract(self):
        self.h.import_ids(A)
        self.h.http.unavailable.add((A,'references'))
        task=self.h.run('export')
        self.assertEqual(task['status'],'completed')
        self.assertTrue(task['warnings'])
        self.csvs(task)
        self.assertEqual(self.h.get()['papers'][A]['coverage']['references']['status'],'unavailable')

    def test_failed_or_cancelled_export_never_publishes_a_zip(self):
        self.h.import_ids(A)
        self.h.http.hook=lambda call:(_ for _ in ()).throw(error(503))
        failed=self.h.run('export')
        self.assertEqual(failed['status'],'failed')
        self.assertFalse(self.h.service.export_path(failed['id']).exists())
        def cancel(call):
            self.h.service.active[self.h.id]['cancel'].set()
        self.h.http.hook=cancel
        cancelled=self.h.run('export')
        self.assertEqual(cancelled['status'],'cancelled')
        self.assertFalse(self.h.service.export_path(cancelled['id']).exists())

    def test_history_restore_manual_override_and_restart_preserve_all_metadata(self):
        self.prepare()
        first=self.h.filter()
        self.h.service.review(self.h.id,C,True)
        self.h.client.judge=lambda *args,**kwargs:{'relevant':False,'reason':'No'}
        self.h.filter()
        self.assertFalse(accepted(self.h.get()['papers'][C]))
        self.h.service.restore_filter(first['id'])
        self.assertTrue(accepted(self.h.get()['papers'][C]))
        restored=Store(self.h.store.path)
        self.assertEqual(restored.get_workspace(self.h.id),self.h.get())
        self.assertEqual(relevance(restored.get_workspace(self.h.id)['papers'][A]),1)
        self.assertEqual(relevance(restored.get_workspace(self.h.id)['papers'][C]),0)

    def test_cancel_filter_and_resume_skip_successfully_finished_papers(self):
        self.prepare()
        entered,release=threading.Event(),threading.Event()
        calls=[]
        def judge(paper,*args):
            calls.append(paper['paperId']);entered.set()
            release.wait(3)
            return {'relevant':True,'reason':'Yes'}
        self.h.client.judge=judge
        task=self.h.service.start(self.h.id,'filter',{'query':'Q','model':'M'})
        self.assertTrue(entered.wait(3))
        runtime=self.h.service.active[self.h.id]
        with self.assertRaisesRegex(ValueError,'已有任务'):
            self.h.run('export')
        self.h.service.cancel(task['id']);release.set();runtime['thread'].join(5)
        self.assertEqual(len(calls),1)
        saved=self.h.store.get_task(task['id'])
        self.assertEqual(saved['status'],'cancelled')
        resumed=self.h.service.resume(task['id'],background=False)
        self.assertEqual(resumed['status'],'completed')
        self.assertEqual(set(calls),{B,C})
        self.assertEqual(len(calls),2)

    def test_deleting_running_history_stops_new_calls_and_cannot_be_recreated(self):
        self.prepare()
        entered,release=threading.Event(),threading.Event()
        calls=[]
        def judge(paper,*args):
            calls.append(paper['paperId']);entered.set();release.wait(3)
            return {'relevant':True,'reason':'Yes'}
        self.h.client.judge=judge
        task=self.h.service.start(self.h.id,'filter',{'query':'Q','model':'M'})
        self.assertTrue(entered.wait(3));runtime=self.h.service.active[self.h.id]
        self.h.service.delete_history(task['id']);release.set();runtime['thread'].join(5)
        self.assertEqual(len(calls),1)
        with self.assertRaises(ValueError):self.h.store.get_task(task['id'])
        self.assertEqual(self.h.store.list_tasks(self.h.id,True),[])

    def test_fatal_ai_error_stops_claiming_other_papers(self):
        self.prepare()
        calls=[]
        def fail(paper,*args):
            calls.append(paper['paperId']);raise UpstreamError(429,'insufficient_quota')
        self.h.client.judge=fail
        task=self.h.filter()
        self.assertEqual(task['status'],'failed')
        self.assertEqual(len(calls),1)
        self.assertEqual(relevance(self.h.get()['papers'][A]),1)

    def test_repeated_judgments_are_parallel_and_negative_needs_all_votes(self):
        self.prepare()
        barrier=threading.Barrier(3)
        lock=threading.Lock()
        next_vote={B:iter([True,False,False]),C:iter([False,False,False])}
        active=peak=0
        def judge(paper,*args):
            nonlocal active,peak
            with lock:
                active+=1;peak=max(peak,active);vote=next(next_vote[paper['paperId']])
            try:barrier.wait(3);return {'relevant':vote,'reason':'Vote'}
            finally:
                with lock:active-=1
        self.h.client.judge=judge
        task=self.h.filter(judgmentsPerPaper=3,concurrency=1)
        self.assertEqual(task['status'],'completed')
        self.assertEqual(peak,3)
        self.assertAlmostEqual(relevance(self.h.get()['papers'][B]),1/3)
        self.assertEqual(relevance(self.h.get()['papers'][C]),0)
        self.assertFalse(accepted(self.h.get()['papers'][C]))

    def test_incomplete_valid_negative_with_failures_is_not_a_conclusive_rejection(self):
        result=Service._combine([{'relevant':False,'reason':'No'},{'relevant':None,'error':True,'reason':'Offline'}],2)
        self.assertTrue(result['error'])
        self.assertIsNone(result['relevant'])
        self.assertEqual(result['votes'],{'relevant':0,'valid':1,'failed':1})

    def test_restart_marks_unfinished_task_interrupted_without_auto_calling_ai(self):
        task={'id':'0'*32,'workspaceId':self.h.id,'kind':'filter','params':{},'created':1,'status':'running',
              'progress':{'started':1,'updated':2,'done':1,'total':3},'warnings':[]}
        self.h.store.create_task(task)
        Service(self.h.store,self.h.client,self.h.root/'exports')
        saved=self.h.store.get_task(task['id'])
        self.assertEqual(saved['status'],'interrupted')
        self.assertEqual(saved['progress']['finished'],2)
        self.assertFalse(self.h.http.judgments)

    def test_storage_failure_in_filter_worker_is_reported_as_failure(self):
        self.prepare()
        with patch.object(self.h.store,'save_result',side_effect=OSError('Temporary disk failure')):
            task=self.h.filter()
        self.assertEqual(task['status'],'failed')
        self.assertIn('disk failure',task['error'])

    def test_deleting_completed_history_clears_its_current_judgments_but_not_originals(self):
        self.prepare();task=self.h.filter()
        self.h.service.delete_history(task['id'])
        workspace=self.h.get()
        self.assertEqual(set(workspace['papers']),{A,B,C})
        self.assertTrue(accepted(workspace['papers'][A]))
        self.assertIsNone(workspace['papers'][B]['assessment'])
        self.assertIsNone(workspace['papers'][C]['assessment'])
        self.assertEqual(relevance(workspace['papers'][A]),1)

    def test_hyphenated_title_is_searchable_without_losing_exact_title_matching(self):
        self.h.http.search_results['Memory R1']=[record(A,'Memory-R1')]
        task=self.h.run('import',{'papers':[{'title':'Memory-R1'}]})
        self.assertEqual(task['status'],'completed')
        self.assertEqual(self.h.http.calls[0]['params']['query'],'Memory R1')
        self.assertEqual(self.h.get()['papers'][A]['title'],'Memory-R1')
