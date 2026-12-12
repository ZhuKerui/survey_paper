"""Graph preparation and ZIP export share an immutable, workspace-owned selection."""
import csv
import io
import json
import unittest
from unittest.mock import patch
import zipfile

from tests_v2.support import Harness, PDFResponse, A, B, C, D, E, record
from tests_v2.test_api import error
from paper_atlas_v2.workflow import Service


class InspectionTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.close)

    def inspect(self, **params):
        task = self.h.run('inspect', params)
        self.assertEqual(task['status'], 'completed', task['error'])
        return task, self.h.service.inspection_graph(task['id'])

    def test_prepare_collects_only_selected_internal_edges_without_pdf_or_zip(self):
        self.h.http.records[A].update(openAccessPdf={'url':'https://example.org/a.pdf'},
                                     references=[{'paperId':A}, {'paperId':B}, {'paperId':C}])
        self.h.http.records[B]['externalIds'] = {'ArXiv':'2501.12345'}
        self.h.http.records[B]['references'] = []
        self.h.import_ids(A, B, D)
        self.h.http.calls.clear()
        task, graph = self.inspect()
        self.assertEqual([p['paperId'] for p in graph['papers']], [A, B, D])
        self.assertEqual(graph['edges'], [{'source':A, 'target':B}])
        self.assertEqual(task['stats']['edges'], 1)
        self.assertFalse(self.h.service.export_path(task['id']).exists())
        self.assertFalse(self.h.service.export_pdf_dir(task['id']).exists())
        self.assertEqual(self.h.http.pdf_calls, [])
        self.assertEqual(graph['papers'][1]['pdfCandidates'][0]['source'], 'arxiv')
        self.assertEqual(graph['papers'][0]['relevance'], 1)
        self.assertNotIn('inputPapers', graph)
        self.assertNotIn('papers', task['snapshot'])
        before = len(self.h.http.calls)
        self.assertEqual(self.h.service.inspection_graph(task['id']), graph)
        self.assertEqual(len(self.h.http.calls), before, 'Viewing a graph never calls external APIs')

    def test_linked_export_downloads_pdfs_but_never_requeries_graph_or_refilters_frozen_papers(self):
        self.h.http.records[A]['openAccessPdf'] = {'url':'https://example.org/a.pdf'}
        self.h.import_ids(A, B)
        inspection, graph = self.inspect(strictPagination=True, refreshMetadata=True)
        source = self.h.store.export_snapshot(inspection['id'], final=True)
        self.h.store.edit_paper(self.h.id, A, lambda p:p.update(label='Changed', references=[], citationCount=0))
        self.h.service.save_prefilter(self.h.id, {'includeImported':True, 'minCitations':999})
        self.h.http.calls.clear()
        with (patch.object(self.h.client, 'graphs', side_effect=AssertionError('No graph request')),
              patch.object(self.h.client, 'metadata', side_effect=AssertionError('No metadata request'))):
            task = self.h.run('export', {'inspectionId':inspection['id'], 'paperIds':[C], 'relevanceThreshold':1,
                                         'includeImported':True, 'minCitations':999})
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual(self.h.http.calls, [])
        self.assertEqual(len(self.h.http.pdf_calls), 1)
        with zipfile.ZipFile(self.h.service.export_path(task['id'])) as archive:
            rows = list(csv.DictReader(io.StringIO(archive.read('papers.csv').decode('utf-8-sig'))))
            edges = list(csv.DictReader(io.StringIO(archive.read('citations.csv').decode('utf-8-sig'))))
            self.assertEqual([p['paperId'] for p in rows], [p['paperId'] for p in graph['papers']])
            self.assertEqual(rows[0]['简称'], 'Paper A')
            self.assertEqual(edges, graph['edges'])
            self.assertTrue(archive.read('papers/Paper A.pdf').startswith(b'%PDF-'))
        snapshot = self.h.store.export_snapshot(task['id'], final=True)
        self.assertEqual(snapshot['papers'], source['papers'])
        self.assertEqual(snapshot['inputPapers'], source['inputPapers'])
        self.assertEqual(snapshot['decisions'], source['decisions'])
        self.assertEqual(snapshot['inspectionSha256'], source['sha256'])
        self.assertEqual(self.h.store.export_snapshot(inspection['id'], final=True), source)

    def test_imported_scope_freezes_only_imported_ids_even_with_scored_discoveries(self):
        self.h.import_ids(B, A, B)
        self.h.run('discover')
        self.h.store.edit_paper(self.h.id, C, lambda p:p.set_assessment({'relevant':True}))
        self.h.service.save_prefilter(self.h.id, {'includeImported':True, 'minCitations':9999})
        self.h.http.calls.clear()

        task, graph = self.inspect(paperScope='imported', refreshMetadata=True,
                                   relevanceThreshold='unused', groups=[], paperIds=[C])

        self.assertEqual(task['params'], {'paperScope':'imported', 'refreshMetadata':True,
                                         'strictPagination':False, 'paperIds':[B,A]})
        self.assertEqual([p['paperId'] for p in graph['papers']], [B,A])
        self.assertEqual(graph['edges'], [{'source':A, 'target':B}])
        batches = [call for call in self.h.http.calls if call['path'] == '/paper/batch']
        self.assertEqual(len(batches), 2)
        self.assertTrue(all(call['payload']['ids'] == [B,A] for call in batches))
        self.assertEqual(set(self.h.get()['papers']), {A,B,C,D})

        _, screened = self.inspect(paperScope='screened', groups=[{}], includeImported=False)
        self.assertEqual(screened['papers'], [], 'The screened scope uses server-side saved criteria')
        self.h.service.save_prefilter(self.h.id, {'minCitations':None})
        _, screened = self.inspect(paperScope='screened')
        self.assertEqual([p['paperId'] for p in screened['papers']], [C])
        with self.assertRaisesRegex(ValueError, '论文范围'):
            self.h.run('inspect', {'paperScope':'all'})

    def test_saved_discovery_scope_controls_ai_and_screened_inspection(self):
        self.h.http.records[A]['references'].append({'paperId':C})
        self.h.http.records[B]['citations'].append({'paperId':C})
        self.h.http.judgment_votes.update({'Paper C':[True], 'Paper D':[True]})
        self.h.import_ids(A, B)
        self.h.run('discover')
        self.h.service.save_prefilter(self.h.id, {'screeningScope':'expanded'})
        self.assertCountEqual(self.h.filter()['params']['paperIds'], [A,B,C,D])
        self.assertEqual(self.h.get()['papers'][C].relevance, 1)

        settings = {'sourceId':B, 'direction':'references', 'groups':[{}, {'minCitations':100}]}
        self.h.http.calls.clear()
        saved = self.h.service.save_prefilter(self.h.id, settings)['prefilter']
        for invalid in ({'sourceId':C}, {'sourceId':None}, {'direction':'backlinks'},
                        {'groups':[{'sourceId':A}]}, {'groups':[{'direction':'citations'}]}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.h.service.save_prefilter(self.h.id, invalid)
        self.assertEqual(self.h.get()['prefilter'], saved)
        self.assertEqual(self.h.http.calls, [])

        # C was found from B and via references, but on different discovery records.
        for refresh in (False, True):
            task, graph = self.inspect(paperScope='screened', sourceId=A,
                                       direction='all', refreshMetadata=refresh)
            self.assertEqual(task['params']['sourceId'], B)
            self.assertEqual(task['params']['direction'], 'references')
            self.assertCountEqual([p['paperId'] for p in graph['papers']], [A,B,D])
        exported = self.h.run('export', {'sourceId':A, 'direction':'all'})
        self.assertEqual(exported['status'], 'completed', exported['error'])
        self.assertCountEqual(exported['params']['paperIds'], [A,B,D])

        def cancel(call):
            if call['path'] == '/v1/chat/completions':
                self.h.service.cancel(self.h.service.active[self.h.id]['task']['id'])
        self.h.http.hook = cancel
        task = self.h.filter(sourceId=A, direction='all')
        self.assertEqual(task['status'], 'cancelled')
        self.assertCountEqual(task['params']['paperIds'], [A,B,D])
        self.assertEqual(task['params']['prefilter'], saved)
        self.h.http.hook = None
        current = self.h.service.save_prefilter(self.h.id, {'sourceId':A, 'direction':'citations'})['prefilter']
        self.assertEqual(current['groups'], saved['groups'])
        self.h.service = Service(self.h.store, self.h.client, self.h.root/'exports')
        self.assertEqual(self.h.get()['prefilter'], current)
        resumed = self.h.service.resume(task['id'], background=False)
        self.assertEqual(resumed['status'], 'completed', resumed['error'])
        self.assertCountEqual(resumed['params']['paperIds'], [A,B,D])
        self.assertEqual(resumed['params']['prefilter'], saved)

    def test_imported_scope_keeps_papers_when_the_graph_batch_lacks_valid_records(self):
        self.h.import_ids(A, B, D)
        self.h.run('discover')
        del self.h.http.records[A]
        self.h.http.aliases[B] = D

        for strict in (False, True):
            with self.subTest(strict=strict):
                task, graph = self.inspect(paperScope='imported', strictPagination=strict)
                self.assertEqual([p['paperId'] for p in graph['papers']], [A,B,D])
                self.assertIn({'source':A, 'target':B}, graph['edges'])
                self.assertEqual([w['paperId'] for w in graph['warnings'] if w['kind']=='graphUnavailable'], [A,B])
                self.assertEqual(task['stats']['excludedAfterRefresh'], 0)

    def test_imported_scope_continues_with_its_original_list_and_unavailable_graph_warnings(self):
        self.h.http.truncate[B,'references'] = 0
        self.h.import_ids(A, B, D)
        missing_record = self.h.http.records.pop(A)

        def fail_page(call):
            if call['path'] == f'/paper/{B}/references':
                raise error(503)

        self.h.http.hook = fail_page
        task = self.h.run('inspect', {'paperScope':'imported', 'strictPagination':True})
        self.assertEqual(task['status'], 'failed')
        self.h.http.hook = None
        self.h.http.records[A] = missing_record
        self.h.import_ids(E)
        self.h.http.calls.clear()

        resumed = self.h.service.resume(task['id'], background=False)

        self.assertEqual(resumed['status'], 'completed', resumed['error'])
        graph = self.h.service.inspection_graph(task['id'])
        self.assertEqual([p['paperId'] for p in graph['papers']], [A,B,D])
        self.assertEqual([w['paperId'] for w in graph['warnings'] if w['kind']=='graphUnavailable'], [A])
        self.assertEqual([c['path'] for c in self.h.http.calls], [f'/paper/{B}/references'])

    def test_linked_export_rejects_other_workspace_wrong_kind_unfinished_and_invalid_sources(self):
        self.h.import_ids(A)
        inspection, _ = self.inspect()
        ordinary_export = self.h.run('export')
        invalid = [None, [], {}, 12, '', 'missing', ordinary_export['id']]
        other_id = self.h.store.create_workspace('Other')['id']
        self.h.service.start(other_id, 'import', {'papers':[{'title':'Paper A', 'paperId':A}]}, background=False)
        with self.assertRaisesRegex(ValueError, '当前工作区'):
            self.h.service.start(other_id, 'export', {'inspectionId':inspection['id']}, background=False)
        task = self.h.store.get_task(inspection['id'], include_results=False)
        task['status'] = 'failed'
        self.h.store.save_task(task)
        invalid.append(inspection['id'])
        before = len(self.h.store.list_tasks(self.h.id))
        for source in invalid:
            with self.subTest(source=source), self.assertRaises(ValueError):
                self.h.run('export', {'inspectionId':source})
        self.assertEqual(len(self.h.store.list_tasks(self.h.id)), before)

    def test_cancelled_preparation_resumes_original_criteria_and_restores_after_restart(self):
        self.h.import_ids(A, B)
        def cancel(call):
            if 'references.paperId' in call['params'].get('fields', ''):
                self.h.service.cancel(self.h.service.active[self.h.id]['task']['id'])
        self.h.http.hook = cancel
        task = self.h.run('inspect', {'strictPagination':True})
        self.assertEqual(task['status'], 'cancelled')
        with self.assertRaises(ValueError):
            self.h.service.inspection_graph(task['id'])
        self.h.service.save_prefilter(self.h.id, {'includeImported':True, 'requireAbstract':True})
        self.h.http.hook = None
        resumed = self.h.service.resume(task['id'], background=False)
        self.assertEqual(resumed['status'], 'completed', resumed['error'])
        self.assertFalse(resumed['params']['includeImported'])
        graph = self.h.service.inspection_graph(task['id'])
        self.h.service = Service(self.h.store, self.h.client, self.h.root/'exports')
        self.assertEqual(self.h.service.inspection_graph(task['id']), graph)
        self.assertEqual(self.h.http.pdf_calls, [])

    def test_strict_inspection_skips_missing_or_mismatched_papers_in_graph_and_linked_zip(self):
        self.h.http.records[A]['openAccessPdf'] = {'url':'https://example.org/a.pdf'}
        self.h.http.records[B]['openAccessPdf'] = {'url':'https://example.org/b.pdf'}
        self.h.http.records[C] = record(C, references=[A,B,D], openAccessPdf={'url':'https://example.org/c.pdf'})
        self.h.http.truncate[C,'references'] = 0
        self.h.import_ids(A, B, C, D)
        del self.h.http.records[A]
        self.h.http.aliases[B] = D

        task, graph = self.inspect(strictPagination=True)

        self.assertEqual([p['paperId'] for p in graph['papers']], [C,D])
        self.assertEqual(graph['edges'], [{'source':C, 'target':D}])
        self.assertEqual(task['stats']['graph']['requests'], 1)
        self.assertEqual(task['stats']['graph']['newInternalEdges'], 1)
        self.assertEqual(task['progress']['done'], task['progress']['total'])
        skipped = {w['paperId']:w['message'] for w in graph['warnings'] if w['kind']=='graphExcluded'}
        self.assertEqual(set(skipped), {A,B})
        self.assertIn('《Paper A》：Semantic Scholar 未返回', skipped[A])
        self.assertIn('《Paper B》：Semantic Scholar 返回的 paperId 与请求不一致', skipped[B])
        self.assertIn(A, self.h.get()['papers'])
        self.assertIn(B, self.h.get()['papers'])
        frozen = self.h.store.export_snapshot(task['id'], final=True)
        decisions = {d['paperId']:d for d in frozen['decisions']}
        for pid in (A,B):
            self.assertFalse(decisions[pid]['selected'])
            self.assertEqual(decisions[pid]['reasons'], [skipped[pid]])

        exported = self.h.run('export', {'inspectionId':task['id']})
        self.assertEqual(exported['status'], 'completed', exported['error'])
        self.assertEqual([r.full_url for r in self.h.http.pdf_calls], ['https://example.org/c.pdf'])
        with zipfile.ZipFile(self.h.service.export_path(exported['id'])) as archive:
            for name in ('papers.csv', 'papers_meta.csv'):
                rows = list(csv.DictReader(io.StringIO(archive.read(name).decode('utf-8-sig'))))
                self.assertEqual([p['paperId'] for p in rows], [C,D])
            self.assertEqual([p['paperId'] for p in json.loads(archive.read('papers_download.json'))], [C,D])
            edges = list(csv.DictReader(io.StringIO(archive.read('citations.csv').decode('utf-8-sig'))))
            self.assertEqual(edges, graph['edges'])

    def test_strict_retry_keeps_previous_skip_and_reports_pagination_failure(self):
        self.h.http.truncate[B,'references'] = 0
        self.h.import_ids(A, B, D)
        missing_record = self.h.http.records.pop(A)

        def fail_page(call):
            if call['path'] == f'/paper/{B}/references':
                raise error(503)

        self.h.http.hook = fail_page
        task = self.h.run('inspect', {'strictPagination':True})
        self.assertEqual(task['status'], 'failed')
        self.assertIn('HTTP 503', task['error'])
        self.assertEqual([w['paperId'] for w in task['warnings'] if w['kind']=='graphExcluded'], [A])
        self.assertIsNone(self.h.store.export_snapshot(task['id'], final=True))

        self.h.http.hook = None
        self.h.http.records[A] = missing_record
        self.h.http.calls.clear()
        self.h.service = Service(self.h.store, self.h.client, self.h.root/'exports')
        resumed = self.h.service.resume(task['id'], background=False)
        self.assertEqual(resumed['status'], 'completed', resumed['error'])
        self.assertEqual([c['path'] for c in self.h.http.calls], [f'/paper/{B}/references'])
        graph = self.h.service.inspection_graph(task['id'])
        self.assertEqual([p['paperId'] for p in graph['papers']], [B,D])
        self.assertEqual(graph['edges'], [{'source':B, 'target':D}])
        _, fresh = self.inspect(strictPagination=True)
        self.assertCountEqual([p['paperId'] for p in fresh['papers']], [A,B,D])

    def test_cancelled_linked_pdf_download_resumes_without_graph_calls(self):
        self.h.http.records[A]['openAccessPdf'] = {'url':'https://example.org/a.pdf'}
        self.h.import_ids(A)
        inspection, _ = self.inspect()
        def cancel(request):
            self.h.service.cancel(self.h.service.active[self.h.id]['task']['id'])
            return PDFResponse()
        self.h.http.pdf_responses['https://example.org/a.pdf'] = cancel
        task = self.h.run('export', {'inspectionId':inspection['id']})
        self.assertEqual(task['status'], 'cancelled')
        self.h.http.pdf_responses.clear()
        self.h.http.calls.clear()
        self.h.service.delete_history(inspection['id'])
        resumed = self.h.service.resume(task['id'], background=False)
        self.assertEqual(resumed['status'], 'completed', resumed['error'])
        self.assertEqual(self.h.http.calls, [])

    def test_new_preparation_queries_current_data_and_keeps_old_graph_immutable(self):
        self.h.import_ids(A, B)
        first, graph = self.inspect()
        self.h.http.records[A]['references'] = []
        self.h.http.records[B]['citations'] = []
        self.h.http.calls.clear()
        second, fresh = self.inspect()
        self.assertNotEqual(first['id'], second['id'])
        self.assertTrue(self.h.http.calls)
        self.assertEqual(fresh['edges'], [])
        self.assertEqual(self.h.service.inspection_graph(first['id']), graph)

    def test_final_selection_excludes_changed_metadata_and_empty_graph_is_exportable(self):
        self.h.http.records[A]['citationCount'] = 5
        self.h.import_ids(A)
        self.h.score_imported_for_export()
        self.h.http.records[A]['citationCount'] = 0
        task, graph = self.inspect(minCitations=1)
        self.assertEqual(graph['papers'], [])
        self.assertEqual(graph['edges'], [])
        exported = self.h.run('export', {'inspectionId':task['id']})
        self.assertEqual(exported['status'], 'completed', exported['error'])
        self.assertEqual(exported['stats']['papers'], 0)


if __name__ == '__main__':
    unittest.main()
