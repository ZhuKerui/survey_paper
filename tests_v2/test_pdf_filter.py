"""PDF links and the PDF-provided criterion share one metadata-only definition."""
import csv
import io
import json
import os
import unittest
from unittest.mock import patch
import zipfile

from paper_atlas_v2 import Paper
from paper_atlas_v2.papers import prefilter_filters
from paper_atlas_v2.storage import Store
from tests_v2.support import Harness, A, B, C, D, E, F, record


class PdfFilterTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.close)
        environment = patch.dict(os.environ, {'OPENAI_API_KEY':'test-only'})
        environment.start()
        self.addCleanup(environment.stop)

    def prepare(self):
        self.h.http.records[A] = record(A, references=[B, C, D, E, F])
        for pid, pdf in ((B, {'url':'https://example.org/b.pdf'}), (C, None),
                         (D, {}), (E, {'url':'  '}), (F, {'url':'http://example.org/f.pdf?download=1'})):
            self.h.http.records[pid] = record(pid, openAccessPdf=pdf)
        self.assertEqual(self.h.import_ids(A)['status'], 'completed')
        self.assertEqual(self.h.run('discover')['status'], 'completed')

    def export_ids(self, task):
        self.assertEqual(task['status'], 'completed', task['error'])
        with zipfile.ZipFile(self.h.service.export_path(task['id'])) as archive:
            papers = list(csv.DictReader(io.StringIO(archive.read('papers.csv').decode('utf-8-sig'))))
            metadata = list(csv.DictReader(io.StringIO(archive.read('papers_meta.csv').decode('utf-8-sig'))))
            downloads = json.loads(archive.read('papers_download.json'))
        ids = [paper['paperId'] for paper in papers]
        self.assertEqual(ids, [paper['paperId'] for paper in metadata])
        self.assertEqual(ids, [paper['paperId'] for paper in downloads])
        return set(ids)

    def test_pdf_provided_requires_a_nonempty_http_url_and_does_not_query(self):
        criteria = prefilter_filters({'requirePdf':True})
        paper = Paper.from_sources(record(B))
        for value in (None, {}, [], '', {'url':None}, {'url':''}, {'url':' \n '}, {'url':12},
                      {'url':'javascript:alert(1)'}, {'url':'/paper.pdf'}, {'url':'https:///paper.pdf'},
                      {'url':'https://example.org:invalid/a.pdf'}, {'url':'https://exa mple.org/a.pdf'}):
            with self.subTest(value=value):
                paper.open_access_pdf = value
                self.assertFalse(paper.matches_prefilter(criteria))
                self.assertEqual(paper.prefilter_exclusions(criteria), ['未提供 PDF 链接或可推导的 PDF 候选'])
                self.assertTrue(paper.matches_prefilter(prefilter_filters({})))
        for url in ('https://example.org/paper.pdf', 'http://example.org/download?id=1',
                    '  https://example.org/paper.pdf?x=1&y=2  '):
            with self.subTest(url=url):
                paper.open_access_pdf = {'url':url, 'status':'GREEN'}
                self.assertEqual(paper.open_access_pdf_url, url.strip())
                self.assertTrue(paper.matches_prefilter(criteria))
        self.assertEqual(self.h.http.calls, [])

    def test_pdf_condition_is_and_with_its_group_and_or_between_groups(self):
        criteria = prefilter_filters({'groups':[
            {'requirePdf':True, 'venues':['ACL'], 'minCitations':5},
            {'venues':['ICLR'], 'requireAbstract':True}]})
        paper = Paper.from_sources(record(B, venue='ACL', citationCount=5))
        self.assertFalse(paper.matches_prefilter(criteria))
        paper.open_access_pdf = {'url':'https://example.org/b.pdf'}
        self.assertTrue(paper.matches_prefilter(criteria))
        paper.citation_count = 4
        self.assertFalse(paper.matches_prefilter(criteria))
        paper.venue = 'ICLR'
        paper.open_access_pdf = None
        self.assertTrue(paper.matches_prefilter(criteria), 'The unrestricted PDF branch can match independently')
        paper.abstract = '  '
        self.assertFalse(paper.matches_prefilter(criteria))
        self.assertTrue(any('条件组 1' in reason for reason in paper.prefilter_exclusions(criteria)))
        self.assertTrue(any('条件组 2' in reason for reason in paper.prefilter_exclusions(criteria)))

    def test_pdf_condition_is_saved_per_group_and_rejects_nonboolean_values(self):
        self.assertFalse(prefilter_filters({})['requirePdf'])
        self.assertFalse(prefilter_filters({'groups':[{}]})['groups'][0]['requirePdf'])
        saved = self.h.service.save_prefilter(self.h.id, {'groups':[{'requirePdf':True}, {}]})['prefilter']
        self.assertEqual([group['requirePdf'] for group in saved['groups']], [True, False])
        reopened = Store(self.h.store.path)
        self.assertEqual(reopened.get_workspace(self.h.id)['prefilter'], saved)
        self.assertFalse(reopened.create_workspace('Other')['prefilter']['requirePdf'])
        for value in (None, 0, 1, 'true', [], {}):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'PDF provided'):
                self.h.service.save_prefilter(self.h.id, {'groups':[{}, {'requirePdf':value}]})
            self.assertEqual(self.h.get()['prefilter'], saved)

    def test_import_discovery_ai_and_export_keep_the_pdf_metadata_and_scope(self):
        self.h.http.records[A]['openAccessPdf'] = {'url':'https://example.org/a.pdf'}
        self.assertEqual(self.h.import_ids(A)['status'], 'completed')
        self.assertEqual(self.h.get()['papers'][A].open_access_pdf_url, 'https://example.org/a.pdf')
        self.prepare()
        self.assertEqual(self.h.get()['papers'][B].open_access_pdf_url, 'https://example.org/b.pdf')
        self.h.service.save_prefilter(self.h.id, {'screeningScope':'expanded','groups':[{'requirePdf':True}]})
        task = self.h.filter(paperIds=[C, D, E], prefilter={})
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual(set(task['params']['paperIds']), {A, B, F})
        self.assertTrue(task['params']['prefilter']['groups'][0]['requirePdf'])
        self.assertEqual(len(self.h.http.judgments), 3)
        exported = self.h.run('export')
        self.assertEqual(self.export_ids(exported), {A, B, F})
        frozen = self.h.store.export_snapshot(exported['id'], final=True)
        self.assertTrue(frozen['params']['groups'][0]['requirePdf'])
        self.assertEqual(len(self.h.get()['papers']), 6, 'Filtering must retain excluded papers in the library')

    def test_global_imported_scope_applies_the_pdf_requirement_to_imported_papers(self):
        self.prepare()
        self.h.service.save_prefilter(self.h.id, {'includeImported':True, 'groups':[{'requirePdf':True}]})
        task = self.h.filter()
        self.assertEqual(set(task['params']['paperIds']), {B, F})
        self.assertEqual(self.export_ids(self.h.run('export')), {B, F})
        self.h.service.save_prefilter(self.h.id, {'includeImported':False})
        self.assertEqual(self.export_ids(self.h.run('export')), {A, B, F})

    def test_derived_pdf_candidates_control_actual_ai_and_export_without_extra_queries(self):
        self.h.http.records[A] = record(A, references=[B, C, D, E, F])
        self.h.http.records[B] = record(B, openAccessPdf={'url':'https://example.org/b.pdf'})
        self.h.http.records[C] = record(C, externalIds={'ArXiv':'2501.12345'}, openAccessPdf=None)
        self.h.http.records[D] = record(D, externalIds={'DOI':'10.1145/12345'}, openAccessPdf=None)
        self.h.http.records[E] = record(E, externalIds={'ACL':'W04-1013'}, openAccessPdf=None)
        self.h.http.records[F] = record(F, externalIds={'DOI':'10.48550/arXiv.2502.12345'}, openAccessPdf=None)
        self.h.http.judgment_votes['Paper C'] = [True]
        self.assertEqual(self.h.import_ids(A)['status'], 'completed')
        self.assertEqual(self.h.run('discover')['status'], 'completed')
        self.h.service.save_prefilter(self.h.id, {'screeningScope':'expanded','groups':[{'requirePdf':True}]})
        self.h.http.calls.clear()
        workspace = self.h.get()
        scope = self.h.service.candidates(workspace, workspace['prefilter'])
        self.assertEqual({paper.paper_id for paper in scope}, {B, C, E, F})
        self.assertEqual(self.h.http.calls, [], 'Local inference and prefiltering make no API requests')
        task = self.h.filter()
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual(set(task['params']['paperIds']), {B, C, E, F})
        self.assertTrue(all(call['path'] == '/v1/chat/completions' for call in self.h.http.calls))
        exported = self.h.run('export')
        self.assertEqual(self.export_ids(exported), {A, B, C, E, F})
        for pid in (C, E, F):
            self.assertIsNone(self.h.get()['papers'][pid].open_access_pdf)
            self.assertNotIn('pdfCandidates', self.h.get()['papers'][pid])
        frozen = self.h.store.export_snapshot(exported['id'], final=True)
        self.assertTrue(all('pdfCandidates' not in paper for paper in frozen['papers']))

    def test_refresh_before_export_can_recover_a_newly_provided_pdf(self):
        self.prepare()
        for pid in (B, C, F):
            self.h.store.edit_paper(self.h.id, pid, lambda paper:paper.set_assessment({'relevant':True}))
        self.h.service.save_prefilter(self.h.id, {'groups':[{'requirePdf':True}]})
        self.h.http.records[C]['openAccessPdf'] = {'url':'https://example.org/new-c.pdf'}
        task = self.h.run('export', {'refreshMetadata':True})
        self.assertEqual(self.export_ids(task), {A, B, C, F})
        frozen = self.h.store.export_snapshot(task['id'], final=True)
        self.assertIsNone(next(paper for paper in frozen['inputPapers'] if paper['paperId'] == C)['openAccessPdf'])
        self.assertEqual(next(paper for paper in frozen['papers'] if paper['paperId'] == C)['openAccessPdf']['url'],
                         'https://example.org/new-c.pdf')

    def test_resuming_export_keeps_the_frozen_pdf_condition(self):
        self.prepare()
        for pid in (B, C, F):
            self.h.store.edit_paper(self.h.id, pid, lambda paper:paper.set_assessment({'relevant':True}))
        self.h.service.save_prefilter(self.h.id, {'groups':[{'requirePdf':True}]})
        def cancel(call):
            if 'references.paperId' in call['params'].get('fields', ''):
                self.h.service.cancel(self.h.service.active[self.h.id]['task']['id'])
        self.h.http.hook = cancel
        task = self.h.run('export')
        self.assertEqual(task['status'], 'cancelled')
        self.h.service.save_prefilter(self.h.id, {'groups':[{'requirePdf':False}]})
        self.h.http.hook = None
        resumed = self.h.service.resume(task['id'], background=False)
        self.assertEqual(self.export_ids(resumed), {A, B, F})
        self.assertTrue(resumed['params']['groups'][0]['requirePdf'])
