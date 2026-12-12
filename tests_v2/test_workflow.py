import csv
import copy
import io
import json
import os
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import patch
import zipfile

from tests_v2.support import Harness, A, B, C, D, E, F, record
from paper_atlas_v2.api import UpstreamError
from paper_atlas_v2.papers import accepted, relevance
from paper_atlas_v2.storage import Store
from paper_atlas_v2.workflow import Service
from tests_v2.test_api import error


class WorkflowTests(unittest.TestCase):
    def test_last_author_filter_queries_legacy_authors_deduplicates_and_limits_graph(self):
        self.h.import_ids(A,B,C,D,E,F)
        self.h.score_imported_for_export()
        self.h.http.records[A]['authors'] = [{'authorId':'low'}, {'authorId':'high'}]
        self.h.http.records[B]['authors'] = [{'authorId':'high'}, {'authorId':'low'}]
        self.h.http.records[C]['authors'] = [{'authorId':'high'}]
        self.h.http.records[D]['authors'] = [{'authorId':'high'}, {'authorId':None,'name':'Unknown'}]
        self.h.http.records[E]['authors'] = []
        self.h.http.records[F]['authors'] = [{'authorId':'missing'}]
        self.h.http.authors = {'high':{'authorId':'high','citationCount':1000},
                               'low':{'authorId':'low','citationCount':999}}
        self.h.http.calls.clear()
        task = self.h.run('export', {'minLastAuthorCitations':1000})
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual(task['params']['minLastAuthorCitations'], 1000)
        self.assertEqual(task['stats']['authors'], {'checkedPapers':6,'unknownPapers':3,'belowMinimumPapers':1,'passedPapers':2})
        for name in ('papers.csv', 'papers_meta.csv'):
            self.assertEqual([p['paperId'] for p in self.csvs(task, name)[0]], [A,C])
        self.assertEqual([p['paperId'] for p in self.downloads(task)], [A,C])
        self.assertEqual(self.csvs(task)[1], [{'source':C,'target':A}])
        author_calls = [c for c in self.h.http.calls if c['path']=='/author/batch']
        self.assertEqual(len(author_calls), 2)
        self.assertEqual(author_calls[0]['payload']['ids'], ['high','low','missing'])
        graph_calls = [c for c in self.h.http.calls if 'references.paperId' in c['params'].get('fields','')]
        self.assertEqual([c['payload']['ids'] for c in graph_calls], [[A,C]])
        calls = len(self.h.http.calls)
        self.assertEqual(self.h.run('export', {'minLastAuthorCitations':1000})['status'], 'completed')
        self.assertGreater(len(self.h.http.calls), calls)
        self.assertFalse(self.h.http.judgments)
        self.h.http.authors['high']['citationCount'] = 1
        refreshed = self.h.run('export', {'minLastAuthorCitations':1000})
        self.assertEqual(refreshed['stats']['papers'], 0)

    def test_last_author_zero_excludes_unknown_and_disabled_filter_makes_no_author_requests(self):
        self.h.http.records[A]['authors'] = [{'authorId':'zero'}]
        self.h.http.records[B]['authors'] = [{'authorId':None}]
        self.h.http.authors['zero'] = {'authorId':'zero','citationCount':0}
        self.h.import_ids(A,B)
        self.assertTrue(any(c['path']=='/author/batch' for c in self.h.http.calls))
        self.h.http.calls.clear()
        self.assertEqual(self.h.run('export')['stats']['papers'], 2)
        self.assertFalse(any(c['path']=='/author/batch' for c in self.h.http.calls))
        self.h.score_imported_for_export()
        task = self.h.run('export', {'minLastAuthorCitations':0})
        self.assertEqual([p['paperId'] for p in self.csvs(task)[0]], [A])
        self.assertTrue(any(w['kind']=='lastAuthor' and w['paperId']==B for w in task['warnings']))

    def test_last_author_correction_from_graph_is_rechecked_before_packaging(self):
        self.h.http.records[A]['authors'] = [{'authorId':'high'}]
        self.h.http.authors = {'high':{'authorId':'high','citationCount':100},
                               'low':{'authorId':'low','citationCount':0}}
        self.h.import_ids(A)
        self.h.score_imported_for_export()
        self.h.http.records[A]['authors'] = [{'authorId':'low'}]
        task = self.h.run('export', {'minLastAuthorCitations':100})
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual(task['stats']['papers'], 0)
        self.assertEqual(task['stats']['excludedAfterRefresh'], 1)
        self.assertEqual(self.h.get()['papers'][A]['lastAuthor']['authorId'], 'low')
        self.assertEqual(self.downloads(task), [])

    def test_author_lookup_failure_and_cancel_resume_never_publish_partial_export(self):
        self.h.http.records[A]['authors'] = [{'authorId':'1'}]
        self.h.http.authors['1'] = {'authorId':'1','citationCount':100}
        self.h.import_ids(A)
        self.h.score_imported_for_export()
        def fail(call):
            if call['path']=='/author/batch':
                raise error(503)
        self.h.http.hook = fail
        failed = self.h.run('export', {'minLastAuthorCitations':100})
        self.assertEqual(failed['status'], 'failed')
        self.assertFalse(self.h.service.export_path(failed['id']).exists())
        def cancel(call):
            if call['path']=='/author/batch':
                self.h.service.cancel(next(iter(self.h.service.active.values()))['task']['id'])
        self.h.http.hook = cancel
        cancelled = self.h.service.resume(failed['id'], background=False)
        self.assertEqual(cancelled['status'], 'cancelled')
        self.assertFalse(self.h.service.export_path(failed['id']).exists())
        self.h.http.hook = None
        resumed = self.h.service.resume(failed['id'], background=False)
        self.assertEqual(resumed['status'], 'completed', resumed['error'])
        self.assertEqual(resumed['stats']['papers'], 1)

    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.close)
        patcher = patch.dict(os.environ, {'OPENAI_API_KEY':'test-only'})
        patcher.start()
        self.addCleanup(patcher.stop)

    def csvs(self, task, paper_file='papers_meta.csv'):
        with zipfile.ZipFile(self.h.service.export_path(task['id'])) as archive:
            self.assertEqual(archive.namelist()[:5],['papers.csv','papers_meta.csv','papers_download.json','citations.csv','papers.bib'])
            self.assertTrue(all(name.startswith('papers/') and name.endswith('.pdf') for name in archive.namelist()[5:]))
            return tuple(list(csv.DictReader(io.StringIO(archive.read(name).decode('utf-8-sig'))))
                         for name in (paper_file,'citations.csv'))

    def downloads(self, task):
        with zipfile.ZipFile(self.h.service.export_path(task['id'])) as archive:
            return json.loads(archive.read('papers_download.json'))

    def prepare(self):
        # Exercise the discovery-only input used by existing tasks.
        self.h.service.save_prefilter(self.h.id, {'includeImported':False})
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
        self.assertIsNone(relevance(paper))
        self.assertEqual([c['path'] for c in self.h.http.calls],['/paper/search'])
        self.assertFalse(self.h.http.judgments)

    def test_paperid_and_batch_take_priority_over_a_mismatching_input_title(self):
        task = self.h.run('import',{'papers':[{'title':'Wrong title','paperId':A}]})
        self.assertEqual(task['status'],'completed')
        self.assertEqual(self.h.get()['papers'][A]['title'],'Paper A')
        self.assertEqual([c['path'] for c in self.h.http.calls],['/paper/batch'])
        self.assertEqual(self.h.http.calls[0]['payload']['ids'],[A])

    def test_csv_batch_optional_fields_dedup_and_full_metadata_still_checks_authors(self):
        text=f'简称,论文标题,paperId,abstract,citation number,date,relevance\nCustom,Paper A,{A},User abstract,0,2026-01-02,0%\nAgain,Paper A,{A},User abstract,0,2026-01-02,0%'
        task=self.h.run('import',{'csv':text})
        self.assertEqual(task['status'],'completed')
        self.assertEqual([c['path'] for c in self.h.http.calls], ['/paper/batch'])
        self.assertEqual(self.h.http.calls[0]['payload']['ids'], [A])
        workspace=self.h.get()
        self.assertEqual(workspace['importedIds'],[A])
        self.assertEqual(len(workspace['imports']),2)
        self.assertIsNone(workspace['papers'][A]['relevance'])
        self.assertEqual(workspace['papers'][A]['abstract'],'User abstract')

    def test_two_incomplete_id_rows_use_one_metadata_batch(self):
        self.h.import_ids(A,B)
        self.assertEqual(len(self.h.http.calls),1)
        self.assertEqual(self.h.http.calls[0]['payload']['ids'],[A,B])
        self.assertNotIn('references',self.h.http.calls[0]['params']['fields'])

    def test_ambiguous_titles_need_confirmation_and_cannot_be_silently_exported(self):
        bibtex = '@article{confirmed, title={Ambiguous}}'
        self.h.http.search_results['Ambiguous']=[record(A,'Ambiguous'),
                                               record(B,'Ambiguous', citationStyles={'bibtex':bibtex})]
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
        self.assertEqual(self.h.get()['papers'][B].bibtex, bibtex)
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
        self.assertEqual(papers[0]['date'],'')
        self.assertEqual(self.csvs(exported,'papers.csv')[0][0]['abstract'],'')

    def test_export_recovers_links_from_current_graph_response(self):
        self.h.http.records[A].update(externalIds={'DOI':'10.1000/cached'},
            openAccessPdf={'url':'https://publisher.example/cached.pdf'})
        self.h.import_ids(A)
        self.h.client.graphs([self.h.get()['papers'][A]],True,strict_pagination=False)
        def legacy(paper):
            for key in ('externalIds','openAccessPdf','otherLinks'):
                paper.pop(key, None)
        self.h.store.edit_paper(self.h.id,A,legacy)
        before = len(self.h.http.calls)
        task = self.h.run('export')
        self.assertEqual(task['status'],'completed')
        papers = self.downloads(task)
        self.assertEqual({link for links in papers[0]['其他链接'].values() for link in links},
            {'https://doi.org/10.1000/cached','https://publisher.example/cached.pdf'})
        self.assertGreater(len(self.h.http.calls),before)
        self.assertEqual(self.h.get()['papers'][A]['externalIds'],{'DOI':'10.1000/cached'})
        self.assertEqual(self.h.run('export')['status'],'completed')
        self.assertGreater(len(self.h.http.calls),before)

    def test_discovery_merges_links_from_different_sources_and_keeps_them_on_export(self):
        self.h.http.records[A] = record(A,references=[B])
        self.h.http.records[C] = record(C,references=[B])
        self.h.http.related_overrides[(A,'references',B)] = {
            'externalIds':{'DOI':'10.1000/discovered'},
            'openAccessPdf':{'url':'https://publisher.example/discovered.pdf'}}
        self.h.http.related_overrides[(C,'references',B)] = {
            'externalIds':{'ArXiv':'1706.03762'}, 'openAccessPdf':None}
        self.h.import_ids(A,C)
        self.h.http.calls.clear()
        task = self.h.run('discover')
        self.assertEqual(task['status'],'completed')
        self.assertEqual(task['stats']['discovery']['missingMetadata'],0)
        self.assertEqual(len(self.h.http.calls),1,'Links travel in the existing discovery request')
        paper = self.h.get()['papers'][B]
        self.assertEqual(paper['externalIds'],{'DOI':'10.1000/discovered','ArXiv':'1706.03762'})
        expected = {'https://doi.org/10.1000/discovered','https://arxiv.org/abs/1706.03762',
                    'https://publisher.example/discovered.pdf'}
        self.assertEqual(set(paper['otherLinks']),expected)
        self.h.store.edit_paper(self.h.id,B,lambda p:p.update(assessment={'relevance':1}))
        exported = self.h.run('export')
        self.assertEqual(exported['status'],'completed')
        papers = self.downloads(exported)
        links = next(p for p in papers if p['paperId']==B)['其他链接']
        self.assertEqual({link for values in links.values() for link in values},expected)

    def test_reimported_legacy_csv_preserves_other_links_with_fresh_metadata(self):
        self.h.http.records[A].update(externalIds={'DOI':'10.1000/round-trip'},
            openAccessPdf={'url':'https://publisher.example/round-trip.pdf?x=1,2'})
        self.h.import_ids(A)
        paper = self.h.get()['papers'][A]
        buffer = io.StringIO(newline='')
        csv.writer(buffer).writerows([
            ['简称','论文标题','论文链接','paperId','abstract','citation number','date','relevance','其他链接'],
            [paper['label'],paper['title'],paper['url'],A,paper['abstract'],paper['citationCount'],paper['date'],'100%',
             '\n'.join(paper['otherLinks'])]])
        text = buffer.getvalue()
        before = len(self.h.http.calls)
        # Remove saved link metadata to ensure it is restored from the CSV itself.
        self.h.store.edit_paper(self.h.id,A,lambda p:[p.pop(k,None) for k in ('externalIds','openAccessPdf','otherLinks')])
        task = self.h.run('import',{'csv':text})
        self.assertEqual(task['status'],'completed')
        self.assertGreater(len(self.h.http.calls),before)
        self.assertEqual(set(self.h.get()['papers'][A]['otherLinks']),
            {'https://doi.org/10.1000/round-trip','https://publisher.example/round-trip.pdf?x=1,2'})

    def test_split_export_files_share_the_final_filtered_papers_and_order(self):
        kept_bibtex = '@inproceedings{included, title={Paper A}}'
        self.h.http.records[A]['citationStyles'] = {'bibtex':kept_bibtex}
        self.h.http.records[B]['citationStyles'] = {'bibtex':'@article{excluded, title={Paper B}}'}
        self.h.import_ids(A,B)
        self.h.score_imported_for_export()
        self.h.http.records[B]['citationCount'] = 0
        task = self.h.run('export',{'minCitations':1})
        self.assertEqual(task['status'],'completed')
        papers,edges = self.csvs(task,'papers.csv')
        meta,_ = self.csvs(task)
        downloads = self.downloads(task)
        self.assertEqual([p['paperId'] for p in papers],[A])
        self.assertEqual([p['paperId'] for p in meta],[A])
        self.assertEqual([p['paperId'] for p in downloads],[A])
        with zipfile.ZipFile(self.h.service.export_path(task['id'])) as archive:
            self.assertEqual(archive.read('papers.bib').decode('utf-8'), kept_bibtex+'\n')
        self.assertEqual(edges,[])
        self.assertEqual(task['stats']['excludedAfterRefresh'],1)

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
        self.assertEqual(task['stats']['discovery'], {'discovered':2,'missingMetadata':0})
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
        self.assertTrue(all(relevance(workspace['papers'][pid]) is None for pid in (A,B)))

    def test_discovery_never_supplements_missing_metadata_or_creates_a_second_phase(self):
        self.h.import_ids(A)
        self.h.http.related_overrides[(A,'citations',C)] = {'abstract':None,'publicationDate':None,'citationCount':None}
        self.h.http.calls.clear()
        progress = []
        save = self.h.store.save_task
        def capture(task):
            progress.append(copy.deepcopy(task['progress']))
            return save(task)
        with patch.object(self.h.store, 'save_task', side_effect=capture), patch.object(
                self.h.client, 'metadata', side_effect=AssertionError('Discovery must not supplement metadata')):
            task = self.h.run('discover')
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual([c['path'] for c in self.h.http.calls], ['/paper/'+A])
        self.assertEqual(task['stats']['discovery'], {'discovered':2,'missingMetadata':1})
        self.assertTrue(all('phase' not in p and p['total']==1 for p in progress))
        self.assertEqual((task['progress']['done'],task['progress']['total']), (1,1))
        self.assertEqual(self.h.store.get_task(task['id'])['results'], [])
        paper = self.h.get()['papers'][C]
        self.assertEqual(set(paper.missing_metadata()), {'abstract','citationCount','date'})
        self.assertIsNone(paper.citation_count)

    def test_unavailable_nested_fields_remain_missing_without_extra_requests(self):
        self.h.http.records[C].update(abstract=None, publicationDate=None)
        self.h.import_ids(A)
        self.h.http.calls.clear()
        task = self.h.run('discover')
        self.assertEqual(task['status'], 'completed')
        self.assertEqual(task['stats']['discovery'], {'discovered':2,'missingMetadata':1})
        self.assertEqual(len(self.h.http.calls), 1)
        self.assertEqual(set(self.h.get()['papers'][C]['metadataMissing']), {'abstract','date'})
        self.assertNotIn('metadata', task['stats'])
        self.assertNotIn('补查', task['message'])

    def test_complementary_metadata_across_sources_is_merged_in_one_pass(self):
        self.h.http.records[A] = record(A,references=[C],citations=[C])
        self.h.http.records[B] = record(B,references=[C])
        self.h.http.related_overrides[(A,'references',C)] = {'abstract':None}
        self.h.http.related_overrides[(A,'citations',C)] = {'abstract':None}
        self.h.http.related_overrides[(B,'references',C)] = {'publicationDate':None}
        self.h.import_ids(A,B)
        self.h.http.calls.clear()
        task = self.h.run('discover')
        self.assertEqual(len(self.h.http.calls),1,'Complete union must not trigger a second batch')
        self.assertEqual(task['stats']['discovery']['discovered'],1)
        self.assertEqual(task['stats']['discovery']['missingMetadata'],0)
        paper = self.h.get()['papers'][C]
        self.assertEqual(paper['abstract'],'Abstract for c')
        self.assertEqual(paper['date'],'2025-09-12')
        self.assertEqual(len(paper['sources']),3)
        self.assertIsNone(paper['references'])

    def test_empty_nested_paper_is_retained_without_direct_lookup(self):
        self.h.http.related_overrides[(A,'citations',C)] = {
            'title':None, 'url':None, 'abstract':None, 'citationCount':None, 'publicationDate':None}
        self.h.import_ids(A)
        self.h.http.calls.clear()
        task = self.h.run('discover')
        self.assertEqual(task['status'], 'completed')
        self.assertEqual([call['path'] for call in self.h.http.calls], ['/paper/'+A])
        paper = self.h.get()['papers'][C]
        self.assertEqual(paper.paper_id, C)
        self.assertEqual(paper.title, '')
        self.assertEqual(paper.url, 'https://www.semanticscholar.org/paper/'+C)
        self.assertEqual(paper.sources, [{'paperId':A,'kind':'citations'}])
        self.assertIsNone(paper.references)

    def test_discovery_keeps_nested_values_without_followup_refresh(self):
        self.h.http.related_overrides[(A,'citations',C)] = {
            'abstract':None, 'citationCount':3, 'publicationDate':'2026-03-01'}
        self.h.http.records[C].update(abstract=None, citationCount=4)
        self.h.import_ids(A)
        self.h.http.calls.clear()
        task = self.h.run('discover')
        self.assertEqual(task['status'], 'completed')
        self.assertEqual(self.h.get()['papers'][C].citation_count, 3)
        self.assertEqual(self.h.get()['papers'][C].date, '2026-03-01')
        self.assertEqual(len(self.h.http.calls), 1)

    def test_many_missing_neighbors_do_not_trigger_metadata_batches(self):
        ids = [str(n).zfill(40) for n in range(53)]
        self.h.http.records.update({pid:record(pid) for pid in ids})
        self.h.http.records[A] = record(A, references=ids)
        self.h.http.related_overrides.update({(A,'references',pid):{'abstract':None} for pid in ids})
        self.h.import_ids(A)
        self.h.http.calls.clear()
        with patch.object(self.h.client, 'metadata', side_effect=AssertionError('No supplemental batches')):
            task = self.h.run('discover')
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual(task['stats']['discovery'], {'discovered':53,'missingMetadata':53})
        self.assertEqual([c['path'] for c in self.h.http.calls], ['/paper/'+A])
        self.assertEqual(self.h.store.get_task(task['id'])['results'], [])
        self.assertEqual(len(self.h.get()['papers']), 54)

    def test_ai_only_sees_discovered_papers_and_retains_effort_votes_and_settings(self):
        self.prepare()
        task=self.h.filter(effort='high',judgmentsPerPaper=3,concurrency=4,paperIds=[A])
        self.assertEqual(task['status'],'completed')
        payloads=self.h.http.judgments
        self.assertEqual(len(payloads),2)
        self.assertTrue(all(p['n']==3 for p in payloads))
        self.assertEqual({c['path'] for c in self.h.http.calls if c['path'].startswith('/v1/')},{'/v1/chat/completions'})
        self.assertEqual({__import__('json').loads(p['messages'][1]['content'])['title'] for p in payloads},{'Paper B','Paper C'})
        self.assertTrue(all(p['reasoning_effort']=='high' for p in payloads))
        self.assertEqual(task['progress']['done'],6)
        self.assertEqual(task['progress']['total'],6)
        self.assertIsNone(relevance(self.h.get()['papers'][A]))
        self.assertIsNone(self.h.get()['papers'][A]['assessment'])
        self.assertFalse(accepted(self.h.get()['papers'][C]))

    def test_imported_papers_are_the_default_ai_scope(self):
        self.h.import_ids(A)
        self.assertEqual(self.h.filter()['params']['paperIds'], [A])
        self.assertEqual(len(self.h.http.judgments), 1)

    def test_ai_source_direction_scope_excludes_imported_and_other_direction(self):
        self.prepare()
        self.h.filter(sourceId=A,direction='references')
        self.assertEqual(len(self.h.http.judgments),1)
        self.assertEqual(__import__('json').loads(self.h.http.judgments[0]['messages'][1]['content'])['title'],'Paper B')
        self.assertIsNone(self.h.get()['papers'][C]['assessment'])
        with self.assertRaises(ValueError):
            self.h.filter(sourceId=B)

    def test_importing_a_discovered_paper_preserves_the_actual_score(self):
        self.prepare();self.h.filter()
        self.assertFalse(accepted(self.h.get()['papers'][C]))
        self.h.import_ids(C)
        paper=self.h.get()['papers'][C]
        self.assertTrue(paper['imported'])
        self.assertFalse(accepted(paper))
        self.assertEqual(relevance(paper),0)
        before=len(self.h.http.judgments)
        self.h.filter()
        self.assertEqual(len(self.h.http.judgments)-before,1)
        with self.assertRaisesRegex(ValueError,'导出阈值'):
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
        self.assertEqual([call['path'] for call in self.h.http.calls],['/paper/batch','/paper/'+A+'/references'])
        self.assertEqual(self.csvs(strict)[1],[{'source':A,'target':B}])
        s=strict['stats']['graph']
        self.assertEqual((s['requests'],s['papersWithNewEdges'],s['newInternalEdges']),(1,1,1))
        self.assertGreater(s['elapsedSeconds'],0)
        self.assertFalse(strict['warnings'],'Resolved default-mode warnings must be removed')
        repeated=self.h.run('export',{'strictPagination':True})
        self.assertEqual(repeated['stats']['graph']['requests'],1)
        self.assertEqual(repeated['stats']['graph']['newInternalEdges'],1)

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

    def test_export_applies_threshold_without_rerunning_ai_and_limits_graph_to_selection(self):
        self.prepare()
        self.h.http.judgment_votes = {'Paper B':[True,False,False], 'Paper C':[True,True,False]}
        filtered = self.h.filter(judgmentsPerPaper=3)
        self.assertEqual(filtered['stats']['scored'], 2)
        self.assertNotIn('passed', filtered['stats'])
        before = self.h.get()
        for pid in (B,C):
            self.assertNotIn('relevant', before['papers'][pid]['assessment'])
            self.assertNotIn('reviewAccepted', before['papers'][pid]['assessment'])
        self.h.http.calls.clear()
        task=self.h.run('export', {'relevanceThreshold':1/3, 'paperIds':[B]})
        self.assertEqual(task['params']['relevanceThreshold'], 1/3)
        papers,edges=self.csvs(task)
        self.assertEqual({p['paperId'] for p in papers},{A,C})
        self.assertEqual(next(p for p in papers if p['paperId']==C)['relevance'],'66.7%')
        graph_calls=[c for c in self.h.http.calls if c['path']=='/paper/batch' and 'references.paperId' in c['params']['fields']]
        self.assertEqual(graph_calls[0]['payload']['ids'],[A,C])
        self.assertEqual({(e['source'],e['target']) for e in edges},{(C,A)})
        self.assertEqual({p['paperId'] for p in self.csvs(self.h.run('export', {'relevanceThreshold':0}))[0]}, {A,B,C})
        for pid in (B,C):
            self.assertEqual(self.h.get()['papers'][pid]['assessment'], before['papers'][pid]['assessment'])
        empty = self.h.run('export', {'relevanceThreshold':1})
        self.assertEqual(empty['status'], 'completed')
        self.assertEqual([p['paperId'] for p in self.csvs(empty)[0]], [A])
        self.assertEqual(self.csvs(empty)[1], [])

    def test_export_threshold_validation_rejects_invalid_values_before_creating_tasks(self):
        self.h.import_ids(A)
        count = len(self.h.store.list_tasks(self.h.id))
        for value in (None, True, False, '0.5', -.1, 1.1, float('nan'), float('inf'), [], {}):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'threshold'):
                self.h.run('export', {'relevanceThreshold':value})
        self.assertEqual(len(self.h.store.list_tasks(self.h.id)), count)

    def test_export_combines_metadata_filters_persists_options_and_scopes_graph(self):
        for pid in (A,B,C,D,E,F):
            self.h.http.records[pid].update(citationCount=5,publicationDate='2025-01-01')
        self.h.http.records[B]['citationCount']=4
        self.h.http.records[C]['publicationDate']=None
        self.h.http.records[D]['abstract']=None
        self.h.http.records[E]['publicationDate']='2024-12-31'
        self.h.http.records[F]['citationCount']=None
        self.h.import_ids(A,B,C,D,E,F)
        self.h.score_imported_for_export()
        self.h.http.calls.clear()
        params={'relevanceThreshold':.5,'minCitations':5,'dateFrom':'2025-01-01',
                'dateTo':'2025-01-01','allowEmptyDate':True,'requireAbstract':True}
        task=self.h.run('export',{**params,'paperIds':[D]})
        self.assertEqual(task['status'],'completed')
        self.assertEqual(task['params']['paperIds'],[A,C])
        for key,value in params.items():
            self.assertEqual(self.h.store.get_task(task['id'])['params'][key],value)
        papers,edges=self.csvs(task)
        self.assertEqual({p['paperId'] for p in papers},{A,C})
        self.assertEqual({(e['source'],e['target']) for e in edges},{(C,A)})
        graph_calls=[c for c in self.h.http.calls if c['path']=='/paper/batch']
        self.assertEqual([c['payload']['ids'] for c in graph_calls],[[A,C]])
        no_empty=self.h.run('export',{**params,'allowEmptyDate':False})
        self.assertEqual({p['paperId'] for p in self.csvs(no_empty)[0]},{A})
        with_empty_abstract=self.h.run('export',{**params,'allowEmptyDate':False,'requireAbstract':False})
        self.assertEqual({p['paperId'] for p in self.csvs(with_empty_abstract)[0]},{A,D})
        self.assertFalse(self.h.http.judgments)

    def test_export_rechecks_refreshed_metadata_and_graph_yield_against_final_selection(self):
        self.h.http.records[A]=record(A,references=[B],citationCount=1)
        self.h.http.records[B]=record(B,citationCount=1)
        self.h.import_ids(A,B)
        self.h.score_imported_for_export()
        self.h.http.records[B]['citationCount']=0
        self.h.http.truncate[(A,'references')]=0
        task=self.h.run('export',{'minCitations':1,'strictPagination':True})
        self.assertEqual(task['status'],'completed')
        self.assertEqual(task['params']['paperIds'],[A,B])
        self.assertEqual({p['paperId'] for p in self.csvs(task)[0]},{A})
        self.assertEqual(self.csvs(task)[1],[])
        self.assertEqual(task['stats']['excludedAfterRefresh'],1)
        self.assertEqual(task['stats']['graph']['newInternalEdges'],0)
        self.assertEqual(task['stats']['graph']['papersWithNewEdges'],0)

    def test_invalid_export_metadata_filters_fail_before_creating_tasks(self):
        self.h.import_ids(A)
        count=len(self.h.store.list_tasks(self.h.id))
        calls=len(self.h.http.calls)
        for params in ({'minCitations':-1},{'minCitations':True},{'dateFrom':'2025-02-30'},
                       {'dateFrom':'2026-01-01','dateTo':'2025-01-01'},
                       {'allowEmptyDate':'true'},{'requireAbstract':1}):
            with self.subTest(params=params),self.assertRaises(ValueError):
                self.h.run('export',params)
        self.assertEqual(len(self.h.store.list_tasks(self.h.id)),count)
        self.assertEqual(len(self.h.http.calls),calls)

    def test_legacy_manual_overrides_cannot_bypass_export_threshold(self):
        self.prepare()
        for pid, positives, override in ((B,1,False), (C,0,True)):
            self.h.store.edit_paper(self.h.id, pid, lambda p:p.update(assessment={
                'relevant':bool(positives), 'reviewAccepted':override,
                'votes':{'relevant':positives,'valid':3,'failed':0}}))
        papers,_ = self.csvs(self.h.run('export', {'relevanceThreshold':0}))
        self.assertEqual({p['paperId'] for p in papers}, {A,B})

    def test_export_omits_unassessed_or_failed_discovered_papers(self):
        self.prepare()
        before=self.h.run('export')
        self.assertEqual({p['paperId'] for p in self.csvs(before)[0]},{A})
        self.h.client.judge=lambda *args,**kwargs:(_ for _ in ()).throw(ValueError('Temporary AI error'))
        task=self.h.filter()
        self.assertEqual(task['status'],'failed')
        after=self.h.run('export')
        self.assertEqual({p['paperId'] for p in self.csvs(after)[0]},{A})


    def test_each_reexport_queries_current_data_and_keeps_history(self):
        self.prepare()
        self.h.filter()
        first = self.h.run('export')
        self.assertEqual(first['status'], 'completed', first['error'])
        before = len(self.h.http.calls)
        self.h.http.records[A]['publicationDate'] = '2026-02-03'
        fresh = self.h.run('export')
        self.assertEqual(fresh['status'], 'completed', fresh['error'])
        self.assertGreater(len(self.h.http.calls), before)
        self.assertEqual(self.h.get()['papers'][A]['date'], '2026-02-03')
        self.assertTrue(self.h.store.list_tasks(self.h.id, True))
        self.assertTrue(self.h.service.export_path(first['id']).exists())

    def test_unavailable_graph_warns_but_still_exports_paper_lists(self):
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

    def test_history_restore_and_restart_preserve_scores_without_acceptance(self):
        self.prepare()
        first=self.h.filter()
        self.h.http.judgment_votes = {'Paper B':[False], 'Paper C':[False]}
        self.h.filter()
        self.assertEqual(relevance(self.h.get()['papers'][B]),0)
        self.h.service.restore_filter(first['id'])
        self.assertEqual(relevance(self.h.get()['papers'][B]),1)
        restored=Store(self.h.store.path)
        self.assertEqual(restored.get_workspace(self.h.id),self.h.get())
        self.assertIsNone(relevance(restored.get_workspace(self.h.id)['papers'][A]))
        self.assertEqual(relevance(restored.get_workspace(self.h.id)['papers'][C]),0)
        self.assertNotIn('relevant', restored.get_workspace(self.h.id)['papers'][B]['assessment'])

    def test_cancel_filter_and_resume_skip_successfully_finished_papers(self):
        self.prepare()
        entered,release=threading.Event(),threading.Event()
        calls=[]
        def judge(paper,*args,n=1):
            calls.append(paper['paperId']);entered.set()
            release.wait(3)
            return [{'relevant':True,'reason':'Yes'} for _ in range(n)]
        self.h.client.judge=judge
        task=self.h.service.start(self.h.id,'filter',{'researchQuestion':{'title':'Test label','summary':'Q'},'model':'M','judgmentsPerPaper':3})
        self.assertTrue(entered.wait(3))
        runtime=self.h.service.active[self.h.id]
        with self.assertRaisesRegex(ValueError,'已有任务'):
            self.h.run('export')
        self.h.service.cancel(task['id']);release.set();runtime['thread'].join(5)
        self.assertEqual(len(calls),1)
        saved=self.h.store.get_task(task['id'])
        self.assertEqual(saved['status'],'cancelled')
        self.assertTrue(saved['results'][0]['assessment']['complete'])
        self.assertEqual(saved['results'][0]['assessment']['votes']['valid'],3)
        resumed=self.h.service.resume(task['id'],background=False)
        self.assertEqual(resumed['status'],'completed')
        self.assertEqual(set(calls),{B,C})
        self.assertEqual(len(calls),2)

    def test_deleting_running_history_stops_new_calls_and_cannot_be_recreated(self):
        self.prepare()
        entered,release=threading.Event(),threading.Event()
        calls=[]
        def judge(paper,*args,n=1):
            calls.append(paper['paperId']);entered.set();release.wait(3)
            return [{'relevant':True,'reason':'Yes'} for _ in range(n)]
        self.h.client.judge=judge
        task=self.h.service.start(self.h.id,'filter',{'researchQuestion':{'title':'Test label','summary':'Q'},'model':'M'})
        self.assertTrue(entered.wait(3));runtime=self.h.service.active[self.h.id]
        self.h.service.delete_history(task['id']);release.set();runtime['thread'].join(5)
        self.assertEqual(len(calls),1)
        with self.assertRaises(ValueError):self.h.store.get_task(task['id'])
        self.assertEqual(self.h.store.list_tasks(self.h.id,True),[])

    def test_fatal_ai_error_stops_claiming_other_papers(self):
        self.prepare()
        calls=[]
        def fail(paper,*args,**kwargs):
            calls.append(paper['paperId']);raise UpstreamError(429,'insufficient_quota')
        self.h.client.judge=fail
        task=self.h.filter()
        self.assertEqual(task['status'],'failed')
        self.assertEqual(len(calls),1)
        self.assertIsNone(relevance(self.h.get()['papers'][A]))

    def test_multi_candidate_requests_parallelize_papers_without_dividing_concurrency_by_n(self):
        self.prepare()
        barrier=threading.Barrier(2)
        lock=threading.Lock()
        active=peak=0
        original_judge=self.h.client.judge
        def judge(paper,*args,n=1):
            nonlocal active,peak
            with lock:
                active+=1;peak=max(peak,active)
            try:
                barrier.wait(3)
                return original_judge(paper,*args,n=n)
            finally:
                with lock:active-=1
        self.h.client.judge=judge
        task=self.h.filter(judgmentsPerPaper=16,concurrency=2)
        self.assertEqual(task['status'],'completed')
        self.assertEqual(peak,2)
        self.assertEqual(len(self.h.http.judgments),2)
        self.assertTrue(all(p['n']==16 for p in self.h.http.judgments))
        self.assertEqual(task['progress']['done'],32)
        for pid, score in ((B,1),(C,0)):
            paper=self.h.get()['papers'][pid]
            self.assertEqual(relevance(paper),score)
            self.assertEqual(len(paper['assessment']['candidates']),16)

    def test_partial_judgments_record_score_using_only_valid_votes(self):
        failure = {'relevant':None,'error':True,'reason':'Offline'}
        for vote in (True, False):
            result=Service._combine([{'relevant':vote,'reason':'Vote'},failure],2)
            self.assertFalse(result['error'])
            self.assertFalse(result['complete'])
            self.assertEqual(result['relevance'], float(vote))
            self.assertNotIn('relevant', result)
            self.assertEqual(result['votes'],{'relevant':int(vote),'valid':1,'failed':1})
        result=Service._combine([failure,failure],2)
        self.assertTrue(result['error'])
        self.assertIsNone(result['relevance'])

    def test_resume_retries_one_multi_candidate_request_for_each_incomplete_paper(self):
        self.prepare()
        self.h.http.judgment_votes = {'Paper B':[True,None,False], 'Paper C':[False,False,False]}
        task = self.h.filter(judgmentsPerPaper=3)
        self.assertEqual(task['status'], 'partial')
        self.assertEqual(task['stats']['scored'], 2)
        self.assertEqual(task['stats']['failed'], 1)
        self.assertEqual(relevance(self.h.get()['papers'][B]), .5)
        self.assertEqual(self.h.get()['papers'][B]['assessment']['votes'], {'relevant':1,'valid':2,'failed':1})
        self.assertEqual({p['paperId'] for p in self.csvs(self.h.run('export', {'relevanceThreshold':0}))[0]}, {A,B})
        self.h.http.judgments.clear()
        self.h.http.judgment_votes['Paper B'] = [False,False,False]
        resumed = self.h.service.resume(task['id'], background=False)
        self.assertEqual(resumed['status'], 'completed')
        self.assertEqual(len(self.h.http.judgments),1)
        payload = self.h.http.judgments[0]
        self.assertEqual(payload['n'],3)
        self.assertEqual(__import__('json').loads(payload['messages'][1]['content'])['title'],'Paper B')
        self.assertEqual(relevance(self.h.get()['papers'][B]), 0)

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
        self.assertFalse(accepted(workspace['papers'][A]))
        self.assertIsNone(workspace['papers'][B]['assessment'])
        self.assertIsNone(workspace['papers'][C]['assessment'])
        self.assertIsNone(relevance(workspace['papers'][A]))

    def test_hyphenated_title_is_searchable_without_losing_exact_title_matching(self):
        self.h.http.search_results['Memory R1']=[record(A,'Memory-R1')]
        task=self.h.run('import',{'papers':[{'title':'Memory-R1'}]})
        self.assertEqual(task['status'],'completed')
        self.assertEqual(self.h.http.calls[0]['params']['query'],'Memory R1')
        self.assertEqual(self.h.get()['papers'][A]['title'],'Memory-R1')
