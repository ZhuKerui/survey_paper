"""Local PDF inference, provenance, deduplication, and metadata preservation."""
import copy
import json
import unittest

from paper_atlas_v2 import Paper
from paper_atlas_v2.links import pdf_candidates
from paper_atlas_v2.papers import prefilter_filters
from tests_v2.support import A


class PdfCandidateTests(unittest.TestCase):
    def test_original_pdf_is_first_and_all_metadata_is_unchanged(self):
        raw = {'paperId':A, 'openAccessPdf':{'url':'https://publisher.example/a.pdf', 'status':'GREEN'},
               'otherLinks':['https://publisher.example/a.pdf#page=2', 'https://other.example/a.pdf'],
               'externalIds':{'ArXiv':'2501.12345', 'DOI':'10.48550/arXiv.2501.12345', 'ACL':'2024.acl-long.1'}}
        before = copy.deepcopy(raw)
        candidates = pdf_candidates(raw)
        self.assertEqual(candidates, [
            {'url':'https://publisher.example/a.pdf', 'source':'semanticScholar', 'inferred':False},
            {'url':'https://other.example/a.pdf', 'source':'otherLinks', 'inferred':False},
            {'url':'https://arxiv.org/pdf/2501.12345', 'source':'arxiv', 'inferred':True},
            {'url':'https://aclanthology.org/2024.acl-long.1.pdf', 'source':'acl', 'inferred':True}])
        self.assertEqual(raw, before)
        paper = Paper.from_dict(raw)
        self.assertEqual(paper.pdf_candidates, candidates)
        self.assertEqual(paper.to_dict(), raw)
        candidates.clear()
        self.assertEqual(len(paper.pdf_candidates), 4, 'Candidates are recomputed, without a stored result')
        paper.external_ids['ArXiv'] = '2501.54321'
        self.assertEqual(paper.pdf_candidates[2]['url'], 'https://arxiv.org/pdf/2501.54321')
        self.assertNotIn('pdfCandidates', json.loads(json.dumps(paper)))

    def test_recorded_pdf_routes_keep_provenance_and_query_parameters(self):
        paper = {'openAccessPdf':None, 'otherLinks':[
            ' https://example.org/paper.PDF?download=1&token=abc#page=3 ',
            'https://arxiv.org/pdf/2501.12345v2',
            'https://export.arxiv.org/pdf/2501.12345v2.pdf',
            'https://arxiv.org/abs/2501.12345v2',
            'https://doi.org/10.48550/arXiv.2501.12345v2'],
            'externalIds':{'ArXiv':'2501.12345v2'}}
        candidates = pdf_candidates(paper)
        self.assertEqual(len(candidates), 2)
        self.assertEqual(candidates[0]['url'], 'https://example.org/paper.PDF?download=1&token=abc#page=3')
        self.assertTrue(all(candidate['source'] == 'otherLinks' and not candidate['inferred'] for candidate in candidates))
        paper['otherLinks'].append('https://arxiv.org/pdf/2501.12345v1')
        self.assertEqual(len(pdf_candidates(paper)), 3, 'Distinct arXiv versions must remain distinct')

    def test_arxiv_ids_and_landing_pages_support_old_identifiers_and_versions(self):
        for raw in ({'externalIds':{'ArXiv':'hep-th/9901001v2'}},
                    {'otherLinks':['https://arxiv.org/abs/hep-th/9901001v2']},
                    {'url':'https://export.arxiv.org/abs/hep-th/9901001v2'}):
            with self.subTest(raw=raw):
                self.assertEqual(pdf_candidates(raw), [
                    {'url':'https://arxiv.org/pdf/hep-th/9901001v2', 'source':'arxiv', 'inferred':True}])
        self.assertEqual(pdf_candidates({'externalIds':{'arxiv':'arXiv:2501.12345'}})[0]['url'],
                         'https://arxiv.org/pdf/2501.12345')

    def test_only_recognized_doi_patterns_generate_candidates(self):
        for raw in ({'externalIds':{'DOI':'10.48550/ARXIV.2501.12345'}},
                    {'externalIds':{'doi':'doi:10.48550/arXiv.2501.12345'}},
                    {'otherLinks':['https://doi.org/10.48550/arXiv.2501.12345']},
                    {'otherLinks':['https://dx.doi.org/10.48550%2FarXiv.2501.12345']}):
            with self.subTest(raw=raw):
                self.assertEqual(pdf_candidates(raw), [
                    {'url':'https://arxiv.org/pdf/2501.12345', 'source':'arxivDoi', 'inferred':True}])
        candidates = pdf_candidates({'externalIds':{'DOI':'10.18653/v1/2024.acl-long.1'}})
        self.assertEqual(candidates, [
            {'url':'https://aclanthology.org/2024.acl-long.1.pdf', 'source':'aclDoi', 'inferred':True}])
        self.assertEqual(pdf_candidates({'externalIds':{'DOI':'10.1145/1234567'}}), [])

    def test_acl_ids_and_paper_pages_generate_pdf_links(self):
        for identifier in ('2024.naacl-long.29', 'W04-1013'):
            for raw in ({'externalIds':{'ACL':identifier}},
                        {'otherLinks':['https://aclanthology.org/'+identifier+'/']}):
                with self.subTest(raw=raw):
                    self.assertEqual(pdf_candidates(raw), [
                        {'url':'https://aclanthology.org/'+identifier+'.pdf', 'source':'acl', 'inferred':True}])
        self.assertEqual(pdf_candidates({'externalIds':{'ACL':'W04-1013'},
            'otherLinks':['https://aclanthology.org/W04-1013.pdf']}), [
            {'url':'https://aclanthology.org/W04-1013.pdf', 'source':'otherLinks', 'inferred':False}])

    def test_invalid_urls_identifiers_and_generic_landing_pages_do_not_qualify(self):
        raw = {'openAccessPdf':{'url':'javascript:alert(1)'}, 'otherLinks':[
            'javascript:alert(1)', 'ftp://example.org/paper.pdf', 'https://exa mple.org/a.pdf',
            'https://example.org:invalid/a.pdf', 'https://user:password@example.org/a.pdf',
            'https://arxiv.org.evil.example/abs/2501.12345', 'https://aclanthology.org/people/a/',
            'https://doi.org/10.1145/12345', 'https://example.org/download', None, {}, 1],
            'externalIds':{'ArXiv':'../../bad', 'ACL':'2024.acl-long', 'DOI':'10.48550/arXiv.bad',
                           'DBLP':'journals/corr/abs-2501-12345', 'PubMed':'12345', 'CorpusId':12345}}
        self.assertEqual(pdf_candidates(raw), [])
        paper = Paper.from_dict({'paperId':A, **raw, 'pdfCandidates':[{'url':'https://example.org/forged.pdf'}]})
        self.assertFalse(paper.matches_prefilter(prefilter_filters({'requirePdf':True})),
                         'Stored or client-supplied candidate arrays must not override source metadata')
        for value in (None, [], 12, True):
            with self.subTest(value=value):
                self.assertEqual(pdf_candidates({'otherLinks':value, 'externalIds':value}), [])

    def test_pdf_filter_accepts_derived_candidates_without_replacing_original_pdf(self):
        raw = {'paperId':A, 'openAccessPdf':None, 'externalIds':{'ArXiv':'2501.12345'}}
        paper = Paper.from_dict(raw)
        self.assertIsNone(paper.open_access_pdf_url)
        self.assertTrue(paper.matches_prefilter(prefilter_filters({'requirePdf':True})))
        self.assertIsNone(paper.open_access_pdf)
        self.assertEqual({key:paper[key] for key in raw}, raw)
        self.assertNotIn('pdfCandidates', paper, 'Filtering must not store its computed result')
