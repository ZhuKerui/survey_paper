"""Task-local PDF downloads, safe ZIP names, fallback and export recovery."""
import hashlib
from http.client import IncompleteRead
import io
import os
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
import zipfile

from paper_atlas_v2 import Paper
from paper_atlas_v2.api import Cancelled
from paper_atlas_v2.papers import pdf_filenames
from paper_atlas_v2.workflow import Service
from tests_v2.support import Harness, PDFResponse, A, B, C, D, E, F


class PDFExportTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.close)

    def pdfs(self, task):
        self.assertEqual(task['status'], 'completed', task['error'])
        with zipfile.ZipFile(self.h.service.export_path(task['id'])) as archive:
            return {name:archive.read(name) for name in archive.namelist() if name.startswith('papers/')}

    def test_original_recorded_and_inferred_pdfs_use_aliases_and_preserve_metadata(self):
        self.h.http.records[A]['openAccessPdf'] = {'url':'https://publisher.example/download?id=1'}
        self.h.http.records[B]['otherLinks'] = ['https://publisher.example/b.pdf?download=1']
        self.h.http.records[C]['externalIds'] = {'ArXiv':'2501.12345v2'}
        self.h.http.records[D]['externalIds'] = {'DOI':'10.48550/arXiv.2502.12345'}
        self.h.http.records[E]['externalIds'] = {'ACL':'W04-1013'}
        self.h.http.records[F]['externalIds'] = {'DOI':'10.18653/v1/2024.acl-long.1'}
        aliases = ['原始链接', '已记录链接', 'arXiv 简称', 'arXiv DOI', 'ACL 简称', 'ACL DOI']
        self.h.run('import', {'papers':[{'title':self.h.http.records[pid]['title'], 'paperId':pid, 'label':label}
                                        for pid, label in zip((A, B, C, D, E, F), aliases)]})
        self.assertEqual(self.h.http.pdf_calls, [], 'Importing and PDF inference must stay offline')
        task = self.h.run('export')
        pdfs = self.pdfs(task)
        self.assertEqual(set(pdfs), {'papers/' + label + '.pdf' for label in aliases})
        self.assertTrue(all(data.startswith(b'%PDF-') for data in pdfs.values()))
        self.assertEqual([r.full_url for r in self.h.http.pdf_calls], [
            'https://publisher.example/download?id=1', 'https://publisher.example/b.pdf?download=1',
            'https://arxiv.org/pdf/2501.12345v2', 'https://arxiv.org/pdf/2502.12345',
            'https://aclanthology.org/W04-1013.pdf', 'https://aclanthology.org/2024.acl-long.1.pdf'])
        self.assertEqual(task['stats']['pdf'], {'available':6, 'downloaded':6, 'failed':0})
        frozen = self.h.store.export_snapshot(task['id'], final=True)
        self.assertEqual(task['stats'], frozen['stats'])
        for result in frozen['pdfDownloads']:
            data = pdfs['papers/' + result['filename']]
            self.assertEqual(result['sha256'], hashlib.sha256(data).hexdigest())
            self.assertEqual(result['bytes'], len(data))
        self.assertTrue(all('pdfCandidates' not in p for p in frozen['papers']))
        self.assertIsNone(self.h.get()['papers'][C].open_access_pdf)

    def test_fallback_tries_candidates_in_order_and_stops_at_first_pdf(self):
        original = 'https://publisher.example/blocked'
        recorded = 'https://publisher.example/paper.pdf'
        self.h.http.records[A].update(openAccessPdf={'url':original}, otherLinks=[recorded],
                                      externalIds={'ArXiv':'2501.12345'})
        self.h.http.pdf_responses[original] = PDFResponse(b'<html>Sign in</html>', {'Content-Type':'text/html'})
        self.h.import_ids(A)
        task = self.h.run('export')
        self.assertEqual(list(self.pdfs(task)), ['papers/Paper A.pdf'])
        self.assertEqual([r.full_url for r in self.h.http.pdf_calls], [original, recorded])
        self.assertFalse(any(w['kind'] == 'pdf' for w in task['warnings']))
        frozen = self.h.store.export_snapshot(task['id'], final=True)
        self.assertEqual(frozen['pdfDownloads'][0]['url'], recorded)

    def test_all_candidates_fail_with_warning_but_lists_and_snapshot_still_export(self):
        original = 'https://publisher.example/missing.pdf'
        inferred = 'https://arxiv.org/pdf/2501.12345'
        self.h.http.records[A].update(openAccessPdf={'url':original}, externalIds={'ArXiv':'2501.12345'})
        self.h.http.pdf_responses[original] = HTTPError(original, 404, 'Missing', {}, io.BytesIO())
        self.h.http.pdf_responses[inferred] = URLError('unreachable')
        self.h.import_ids(A, B)
        task = self.h.run('export')
        self.assertEqual(self.pdfs(task), {})
        self.assertEqual(task['stats']['papers'], 2)
        self.assertEqual(task['stats']['pdf'], {'available':1, 'downloaded':0, 'failed':1})
        warnings = [w for w in task['warnings'] if w['kind'] == 'pdf']
        self.assertEqual(len(warnings), 1)
        self.assertEqual(warnings[0]['paperId'], A)
        self.assertIn('HTTP 404', warnings[0]['message'])
        frozen = self.h.store.export_snapshot(task['id'], final=True)
        self.assertEqual(frozen['warnings'], task['warnings'])
        self.assertEqual(frozen['pdfDownloads'][0]['status'], 'failed')
        self.assertEqual(list(self.h.service.export_pdf_dir(task['id']).iterdir()), [])

    def test_download_only_uses_final_selection_after_graph_recheck(self):
        for pid in (A, B):
            self.h.http.records[pid].update(citationCount=3, openAccessPdf={'url':f'https://example.org/{pid}.pdf'})
        self.h.import_ids(A, B)
        self.h.score_imported_for_export()
        self.h.http.records[A]['citationCount'] = 0
        task = self.h.run('export', {'minCitations':1})
        self.assertEqual(list(self.pdfs(task)), ['papers/Paper B.pdf'])
        self.assertEqual([r.full_url for r in self.h.http.pdf_calls], [f'https://example.org/{B}.pdf'])

    def test_no_candidates_makes_no_download_requests_and_reexport_downloads_afresh(self):
        self.h.http.records[A].update(openAccessPdf={'url':'javascript:alert(1)'},
                                      externalIds={'DOI':'10.1145/ordinary'},
                                      pdfCandidates=[{'url':'https://example.org/forged.pdf'}])
        self.h.import_ids(A)
        first = self.h.run('export')
        self.assertEqual(self.pdfs(first), {})
        self.assertEqual(self.h.http.pdf_calls, [])
        self.h.http.records[A]['openAccessPdf'] = {'url':'https://example.org/a.pdf'}
        second = self.h.run('export')
        third = self.h.run('export')
        self.assertEqual(len(self.pdfs(second)), 1)
        self.assertEqual(len(self.pdfs(third)), 1)
        self.assertEqual(len(self.h.http.pdf_calls), 2, 'New tasks never share downloaded PDF data')

    def test_cancel_during_download_cleans_partial_and_resume_reuses_completed_pdf(self):
        for pid in (A, B):
            self.h.http.records[pid]['openAccessPdf'] = {'url':f'https://example.org/{pid}.pdf'}
        self.h.import_ids(A, B)
        harness = self.h
        class CancellingPDF(PDFResponse):
            def read(self, size=-1):
                chunk = super().read(size)
                harness.service.cancel(harness.service.active[harness.id]['task']['id'])
                return chunk
        self.h.http.pdf_responses[f'https://example.org/{B}.pdf'] = CancellingPDF()
        task = self.h.run('export')
        self.assertEqual(task['status'], 'cancelled', task['error'])
        self.assertFalse(self.h.service.export_path(task['id']).exists())
        directory = self.h.service.export_pdf_dir(task['id'])
        self.assertEqual([p.name for p in directory.iterdir()], ['Paper A.pdf'])
        self.assertIsNone(self.h.store.export_snapshot(task['id'], final=True))
        self.h.http.pdf_responses.clear()
        # Reopen both storage/service state as on application restart.
        self.h.service = Service(self.h.store, self.h.client, self.h.root/'exports')
        resumed = self.h.service.resume(task['id'], background=False)
        self.assertEqual(set(self.pdfs(resumed)), {'papers/Paper A.pdf', 'papers/Paper B.pdf'})
        self.assertEqual([r.full_url for r in self.h.http.pdf_calls].count(f'https://example.org/{A}.pdf'), 1)
        self.assertEqual([r.full_url for r in self.h.http.pdf_calls].count(f'https://example.org/{B}.pdf'), 2)

    def test_packaging_failure_resume_uses_frozen_pdfs_without_network_and_keeps_snapshot(self):
        self.h.http.records[A]['externalIds'] = {'ArXiv':'2501.12345'}
        self.h.import_ids(A)
        with patch('paper_atlas_v2.export_files.export_bundle', side_effect=OSError('disk error')):
            failed = self.h.run('export')
        self.assertEqual(failed['status'], 'failed')
        frozen = self.h.store.export_snapshot(failed['id'], final=True)
        self.assertIsNotNone(frozen)
        self.assertFalse(self.h.service.export_path(failed['id']).exists())
        with patch.object(self.h.client, 'opener', side_effect=AssertionError('No network after freeze')):
            resumed = self.h.service.resume(failed['id'], background=False)
        self.assertEqual(list(self.pdfs(resumed)), ['papers/Paper A.pdf'])
        self.assertEqual(self.h.store.export_snapshot(failed['id'], final=True), frozen)

    def test_corrupt_frozen_pdf_is_reported_without_rewriting_snapshot_or_redownloading(self):
        self.h.http.records[A]['openAccessPdf'] = {'url':'https://example.org/a.pdf'}
        self.h.import_ids(A)
        with patch('paper_atlas_v2.export_files.export_bundle', side_effect=OSError('disk error')):
            failed = self.h.run('export')
        frozen = self.h.store.export_snapshot(failed['id'], final=True)
        path = self.h.service.export_pdf_dir(failed['id']) / 'Paper A.pdf'
        original = path.read_bytes()
        path.write_bytes(b'X' + original[1:])
        resumed = self.h.service.resume(failed['id'], background=False)
        self.assertEqual(resumed['status'], 'failed')
        self.assertIn('缺失或损坏', resumed['error'])
        self.assertEqual(len(self.h.http.pdf_calls), 1)
        self.assertEqual(self.h.store.export_snapshot(failed['id'], final=True), frozen)

    def test_workspace_deletion_cleans_task_pdfs_including_deleted_history(self):
        self.h.http.records[A]['openAccessPdf'] = {'url':'https://example.org/a.pdf'}
        self.h.import_ids(A)
        task = self.h.run('export')
        directory = self.h.service.export_pdf_dir(task['id'])
        self.assertTrue(directory.exists())
        self.h.store.delete_task(task['id'])
        self.h.service.delete_workspace(self.h.id)
        self.assertFalse(directory.exists())
        self.assertFalse(self.h.service.export_path(task['id']).exists())

    def test_pdf_filenames_preserve_aliases_and_handle_unsafe_duplicate_empty_and_long_names(self):
        labels = ['简称', '简称', '简称 (2)', '../bad\\name:*?"<>|\x00\n.pdf', 'CON', '', '名'*200, 'Case', 'case']
        papers = [Paper.from_dict({'paperId':str(i), 'label':label}) for i, label in enumerate(labels)]
        names = list(pdf_filenames(papers).values())
        self.assertEqual(names[:3], ['简称.pdf', '简称 (2).pdf', '简称 (2) (2).pdf'])
        self.assertEqual(names[4:6], ['_CON.pdf', '5.pdf'])
        self.assertEqual(names[-2:], ['Case.pdf', 'case (2).pdf'])
        self.assertEqual(len({name.casefold() for name in names}), len(names))
        for name in names:
            self.assertNotRegex(name, r'[/\\:*?"<>|\x00-\x1f]')
            self.assertFalse(name.startswith('.'))
            self.assertLess(len(name.encode('utf-8')), 255)


class PDFDownloadTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.close)
        self.url = 'https://example.org/paper.pdf'
        self.target = self.h.root / 'paper.pdf'

    def test_streaming_download_checks_signature_length_and_does_not_forward_api_keys(self):
        data = b'%PDF-1.7\n' + b'content' * 20000
        self.h.http.pdf_responses[self.url] = PDFResponse(data, {'Content-Type':'application/octet-stream'})
        with patch.dict(os.environ, {'OPENAI_API_KEY':'secret-ai', 'SEMANTIC_SCHOLAR_API_KEY':'secret-s2'}):
            result = self.h.client.download_pdf(self.url, self.target)
        self.assertEqual(self.target.read_bytes(), data)
        self.assertEqual(result, {'bytes':len(data), 'sha256':hashlib.sha256(data).hexdigest()})
        headers = dict(self.h.http.pdf_calls[0].header_items())
        self.assertNotIn('Authorization', headers)
        self.assertNotIn('X-api-key', headers)
        self.assertEqual(self.h.http.calls, [], 'PDF download must bypass the Semantic Scholar API')

    def test_unicode_urls_are_encoded_without_changing_existing_query_escapes(self):
        self.h.client.download_pdf('https://例子.example/论文.pdf?key=%2F&名称=文献#page=2', self.target)
        self.assertEqual(self.h.http.pdf_calls[0].full_url,
                         'https://xn--fsqu00a.example/%E8%AE%BA%E6%96%87.pdf?key=%2F&%E5%90%8D%E7%A7%B0=%E6%96%87%E7%8C%AE')
        self.assertTrue(self.target.read_bytes().startswith(b'%PDF-'))

    def test_bad_empty_truncated_and_oversized_responses_remove_partial_files(self):
        for data, headers in ((b'<html>blocked</html>', {}), (b'', {}),
                              (b'%PDF-1.7\ntruncated', {'Content-Length':'100'}),
                              (b'%PDF-1.7\n', {'Content-Length':str(101*1024*1024)})):
            with self.subTest(headers=headers, data=data):
                self.h.http.pdf_responses[self.url] = PDFResponse(data, headers)
                with self.assertRaises(ValueError):
                    self.h.client.download_pdf(self.url, self.target)
                self.assertFalse(self.target.exists())
                self.assertFalse(self.target.with_suffix('.part').exists())
        self.h.http.pdf_responses[self.url] = PDFResponse(b'%PDF-1.7\n' + b'x'*100, {'Content-Length':''})
        with patch('paper_atlas_v2.api.PDF_MAX_BYTES', 32), self.assertRaisesRegex(ValueError, '超过'):
            self.h.client.download_pdf(self.url, self.target)
        self.assertFalse(self.target.with_suffix('.part').exists())

    def test_broken_stream_is_recoverable_and_local_disk_failures_propagate(self):
        class BrokenPDF(PDFResponse):
            def read(self, size=-1):
                raise IncompleteRead(b'%PDF-', 100)
        self.h.http.pdf_responses[self.url] = BrokenPDF()
        with self.assertRaisesRegex(ValueError, '下载中断'):
            self.h.client.download_pdf(self.url, self.target)
        self.assertFalse(self.target.with_suffix('.part').exists())
        self.h.http.pdf_responses.clear()
        with self.assertRaises(OSError):
            self.h.client.download_pdf(self.url, self.h.root / 'missing' / 'paper.pdf')

    def test_cancel_before_download_never_opens_connection(self):
        class Context:
            def check(self):
                raise Cancelled()
        with self.assertRaises(Cancelled):
            self.h.client.download_pdf(self.url, self.target, Context())
        self.assertEqual(self.h.http.pdf_calls, [])


if __name__ == '__main__':
    unittest.main()
