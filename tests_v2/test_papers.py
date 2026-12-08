import csv
import io
import json
import unittest
import zipfile

from tests_v2.support import A, B, C, D, record
from paper_atlas_v2.papers import (accepted, canonical_paper, export_bundle, export_filters,
                                 input_paper, matches_export, merge_metadata, other_links, parse_csv, relevance)


class PaperSchemaTests(unittest.TestCase):
    def test_last_author_identity_order_zero_unknown_and_threshold(self):
        authors = [{'authorId':'first','name':'First'}, {'authorId':'last','name':'Last'}]
        paper = canonical_paper(record(A, authors=authors), imported=True)
        self.assertEqual(paper['lastAuthor']['authorId'], 'last')
        self.assertIsNone(paper['lastAuthor']['citationCount'])
        filters = export_filters({'minLastAuthorCitations':0})
        self.assertFalse(matches_export(paper, filters))
        paper['lastAuthor']['citationCount'] = 0
        self.assertTrue(matches_export(paper, filters))
        self.assertFalse(matches_export(paper, export_filters({'minLastAuthorCitations':1})))
        paper['lastAuthor']['citationCount'] = 100
        self.assertTrue(matches_export(paper, export_filters({'minLastAuthorCitations':100})))
        same = canonical_paper(record(A, authors=authors), existing=paper)
        self.assertEqual(same['lastAuthor']['citationCount'], 100)
        changed = canonical_paper(record(A, authors=list(reversed(authors))), existing=paper)
        self.assertEqual(changed['lastAuthor']['authorId'], 'first')
        self.assertIsNone(changed['lastAuthor']['citationCount'])
        for value in ([], None, [{'authorId':None, 'name':'Unknown'}]):
            updated = canonical_paper(record(A, authors=value), existing=paper)
            self.assertFalse(matches_export(updated, filters))
        merged = merge_metadata({'authors':authors}, {'authors':list(reversed(authors))})
        self.assertEqual(merged['authors'][-1]['authorId'], 'first')
        for value in (-1, 1.5, True, '100', float('nan'), float('inf'), 2**53):
            with self.subTest(value=value), self.assertRaises(ValueError):
                export_filters({'minLastAuthorCitations':value})

    def test_title_is_only_required_input_and_old_csv_remains_valid(self):
        self.assertEqual(input_paper({'论文标题':'Alpha'}), {'title':'Alpha'})
        for delimiter in (',',';','\t'):
            rows = parse_csv(f'简称{delimiter}论文标题{delimiter}论文链接\nA{delimiter}Alpha{delimiter}https://example.org/a')
            self.assertEqual(rows[0], {'label':'A','title':'Alpha','url':'https://example.org/a'})
        self.assertEqual(parse_csv('title\nAlpha\nBeta')[1]['title'], 'Beta')

    def test_all_optional_columns_aliases_zero_and_originals_ignore_relevance(self):
        rows = parse_csv('\ufeff简称,论文标题,论文链接,paperId,abstract,citation number,date,relevance\r\nA,Alpha,,'+A+',"摘要, 多行\n第二行",0,2025-01-02,0%\r\n')
        self.assertEqual(rows[0]['citationCount'], 0)
        self.assertEqual(rows[0]['abstract'], '摘要, 多行\n第二行')
        paper = canonical_paper({'paperId':A}, rows[0], imported=True)
        self.assertEqual(paper['relevance'], 1)
        self.assertTrue(accepted(paper))
        self.assertEqual(paper['label'], 'A')
        self.assertFalse(paper['metadataMissing'])

    def test_invalid_input_and_csv_report_field_or_row(self):
        for data in ({}, {'title':''}, {'title':'A','citation number':-1}, {'title':'A','citationCount':True},
                     {'title':'A','date':'2025-02-30'}, {'title':'A','url':'javascript:alert(1)'}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                input_paper(data)
        for text in ('', 'label\nA', 'title\n', 'title\n"unterminated', 'title\n'+'A\n'*1001):
            with self.subTest(text=text[:30]), self.assertRaises(ValueError):
                parse_csv(text)
        with self.assertRaisesRegex(ValueError, '第 2 行'):
            parse_csv('title,date\nA,2025-02-30')

    def test_missing_source_metadata_is_explicit_and_never_fabricated(self):
        paper = canonical_paper({'paperId':A,'title':'Alpha','abstract':None,'publicationDate':None,'citationCount':0}, imported=True)
        self.assertEqual(paper['abstract'], '')
        self.assertEqual(paper['date'], '')
        self.assertEqual(paper['citationCount'], 0)
        self.assertEqual(set(paper['metadataMissing']), {'abstract','date'})
        self.assertEqual(paper['references'], None)
        self.assertEqual(paper['citations'], None)
        self.assertEqual(paper['url'], 'https://www.semanticscholar.org/paper/'+A)

    def test_recorded_identifiers_and_open_pdf_become_other_links(self):
        ids = {'DOI':'10.1000/example', 'ArXiv':'1706.03762', 'PubMed':'12345678',
               'PubMedCentral':'PMC7654321', 'ACL':'2025.acl-long.1', 'DBLP':'conf/nips/VaswaniSPUJGKP17',
               'CorpusId':123, 'MAG':'456'}
        paper = canonical_paper(record(A, externalIds=ids,
            openAccessPdf={'url':'https://publisher.example/paper.pdf','status':'GOLD'}), imported=True)
        self.assertEqual(paper['externalIds'], ids)
        self.assertEqual(set(paper['otherLinks']), {'https://doi.org/10.1000/example',
            'https://arxiv.org/abs/1706.03762', 'https://pubmed.ncbi.nlm.nih.gov/12345678/',
            'https://pmc.ncbi.nlm.nih.gov/articles/PMC7654321/', 'https://aclanthology.org/2025.acl-long.1/',
            'https://dblp.org/rec/conf/nips/VaswaniSPUJGKP17', 'https://publisher.example/paper.pdf'})
        self.assertFalse(paper['metadataMissing'])
        self.assertEqual(other_links({'externalIds':{'ArXiv':'hep-th/9901001v2','PubMedCentral':7654321}}),
            ['https://arxiv.org/abs/hep-th/9901001v2','https://pmc.ncbi.nlm.nih.gov/articles/PMC7654321/'])

    def test_other_links_merge_partial_metadata_without_erasing_known_sources(self):
        old = canonical_paper(record(A, externalIds={'DOI':'10.1000/example'},
            openAccessPdf={'url':'https://publisher.example/first.pdf','status':'GOLD'}),
            {'url':'https://author.example/paper'})
        partial = {'paperId':A, 'externalIds':{'DOI':None,'ArXiv':'1706.03762'},
                   'openAccessPdf':{'url':None,'status':' '}}
        merged = merge_metadata(old, partial)
        self.assertEqual(merged['externalIds'], {'DOI':'10.1000/example','ArXiv':'1706.03762'})
        self.assertEqual(merged['openAccessPdf'], old['openAccessPdf'])
        updated = canonical_paper({**partial,'openAccessPdf':{'url':'https://publisher.example/second.pdf'}}, existing=old)
        self.assertTrue(set(old['otherLinks']).issubset(updated['otherLinks']))
        self.assertIn('https://arxiv.org/abs/1706.03762', updated['otherLinks'])
        self.assertIn('https://publisher.example/second.pdf', updated['otherLinks'])
        self.assertNotIn('ArXiv', old['externalIds'])

    def test_other_links_exclude_semantic_scholar_invalid_values_and_duplicates(self):
        links = other_links({'url':'https://doi.org/10.1000/Example',
            'externalIds':{'DOI':'10.1000/example','ArXiv':'invalid','PubMed':False},
            'openAccessPdf':{'url':'https://pdfs.semanticscholar.org/a/b.pdf'},
            'otherLinks':['http://dx.doi.org/10.1000/example/', 'https://SEMANTICSCHOLAR.ORG./paper/'+A,
                'https://api.semanticscholar.org/graph/v1', 'javascript:alert(1)', 'https://',
                'https://[invalid', 'https://example.org:bad/paper', 'https://example.org/with space',
                'https://example.org/paper.pdf', 'https://example.org/paper.pdf#page=2', None]})
        self.assertEqual(links, ['https://doi.org/10.1000/Example','https://example.org/paper.pdf'])
        for value in (None, {}, [], 'invalid'):
            paper = canonical_paper(record(A, externalIds=value, openAccessPdf=value), imported=True)
            self.assertEqual(paper['otherLinks'], [])
            self.assertFalse(paper['metadataMissing'], 'Optional links do not trigger metadata supplementation')

    def test_other_links_input_aliases_and_legacy_csv_round_trip(self):
        links = ['https://publisher.example/paper?x=a,b&y=%22quoted%22','https://arxiv.org/abs/1706.03762']
        for alias in ('其他链接','其它链接','otherLinks','other_links','other links'):
            for value in (links, '\n'.join(links)):
                self.assertEqual(input_paper({'title':'Paper A',alias:value})['otherLinks'], links)
        for value in (123, ['javascript:alert(1)'], ['https://semanticscholar.org/paper/'+A], [None], {}):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError,'其他链接'):
                input_paper({'title':'Paper A','otherLinks':value})
        paper = canonical_paper(record(A), {'otherLinks':links}, imported=True)
        buffer = io.StringIO(newline='')
        csv.writer(buffer).writerows([
            ['简称','论文标题','论文链接','paperId','abstract','citation number','date','relevance','其他链接'],
            [paper['label'],paper['title'],paper['url'],A,paper['abstract'],paper['citationCount'],paper['date'],'100%','\n'.join(links)]])
        text = buffer.getvalue()
        restored = canonical_paper({}, parse_csv(text)[0], imported=True)
        self.assertEqual(restored['otherLinks'], links)

    def test_identifier_links_preserve_supplied_alias_and_escape_doi(self):
        paper = canonical_paper(record(A), {'paperId':'ARXIV:1706.03762v2'})
        self.assertEqual(paper['paperId'], A)
        self.assertIn('https://arxiv.org/abs/1706.03762v2', paper['otherLinks'])
        self.assertEqual(other_links({'externalIds':{'DOI':'10.1000/example#part?x=1'}}),
            ['https://doi.org/10.1000/example%23part%3Fx%3D1'])

    def test_export_threshold_is_strict_and_ignores_legacy_manual_overrides(self):
        paper = canonical_paper(record(B))
        paper['assessment'] = {'relevant':False,'reviewAccepted':True,'votes':{'relevant':0,'valid':3,'failed':0}}
        self.assertFalse(accepted(paper, 0))
        self.assertEqual(relevance(paper), 0)
        paper['assessment'] = {'relevant':True,'reviewAccepted':False,'votes':{'relevant':1,'valid':3,'failed':1}}
        self.assertTrue(accepted(paper, 0))
        self.assertFalse(accepted(paper, 1/3))
        self.assertFalse(accepted(paper, .5))
        self.assertAlmostEqual(relevance(paper), 1/3)
        paper['assessment'] = {'relevant':None,'error':True,'votes':{'relevant':0,'valid':0,'failed':3}}
        self.assertIsNone(relevance(paper))
        self.assertFalse(accepted(paper))
        self.assertFalse(accepted(canonical_paper(record(A), imported=True), 1))
        paper['assessment'] = {'relevance':.75}
        self.assertEqual(relevance(paper), .75)
        self.assertTrue(accepted(paper, .5))
        paper['assessment'] = {'relevant':True}
        self.assertTrue(accepted(paper, .5))

    def test_split_exports_round_trip_use_paperids_for_edges(self):
        first = canonical_paper(record(A, 'Title, "quoted"\n第二行'), {'label':'Same'}, imported=True)
        first['abstract'] = '摘要, "引用"\n第二行'
        second = canonical_paper(record(B), {'label':'Same'})
        second['assessment'] = {'relevance':0,'votes':{'relevant':0,'valid':2,'failed':0}}
        first.update(references=[B,B,A,C], citations=[B])
        second.update(references=[A], citations=[A])
        bundle, edges = export_bundle([first,second])
        self.assertEqual(edges, 2)
        with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
            self.assertEqual(archive.namelist(), ['papers.csv','papers_meta.csv','papers_download.json','citations.csv','papers.bib'])
            for name in ('papers.csv','papers_meta.csv','citations.csv'):
                self.assertTrue(archive.read(name).startswith(b'\xef\xbb\xbf'))
            text = archive.read('papers.csv').decode('utf-8-sig')
            rows = list(csv.DictReader(io.StringIO(text)))
            self.assertEqual(list(rows[0]), ['简称','论文标题','paperId','abstract'])
            self.assertEqual(rows[0]['论文标题'], first['title'])
            self.assertEqual(rows[0]['abstract'], first['abstract'])
            self.assertEqual(rows[1]['简称'], rows[0]['简称'])
            self.assertEqual([p['paperId'] for p in parse_csv(text)], [A,B])
            meta_text = archive.read('papers_meta.csv').decode('utf-8-sig')
            meta = list(csv.DictReader(io.StringIO(meta_text)))
            self.assertEqual(list(meta[0]), ['简称','论文标题','论文链接','paperId','citation number','date','relevance'])
            self.assertEqual(meta[0], {'简称':'Same','论文标题':first['title'],'论文链接':first['url'],
                'paperId':A,'citation number':str(first['citationCount']),'date':first['date'],'relevance':'100%'})
            self.assertEqual(meta[1]['relevance'], '0%')
            self.assertEqual([p['paperId'] for p in parse_csv(meta_text)], [A,B])
            downloads = json.loads(archive.read('papers_download.json').decode('utf-8'))
            self.assertEqual(downloads, [{'简称':p['label'],'论文标题':p['title'],'论文链接':p['url'],
                'paperId':p['paperId'],'其他链接':{}} for p in (first,second)])
            graph = list(csv.DictReader(io.StringIO(archive.read('citations.csv').decode('utf-8-sig'))))
            self.assertEqual({(r['source'],r['target']) for r in graph}, {(A,B),(B,A)})

    def test_download_json_groups_all_links_by_source_without_losing_multiple_urls(self):
        paper = canonical_paper(record(A, externalIds={'DOI':'10.1000/example','ArXiv':'1706.03762',
            'PubMed':'12345678','PubMedCentral':'PMC7654321','ACL':'2025.acl-long.1',
            'DBLP':'conf/nips/VaswaniSPUJGKP17'}, openAccessPdf={'url':'https://publisher.example/download?id=1'}),
            {'label':'中文简称','otherLinks':['http://dx.doi.org/10.1000/Example/',
                'https://arxiv.org/pdf/1706.03762','https://publisher.example/second.pdf?x=a,b',
                'https://author.example/code','https://author.example/data','https://author.example/data#section']}, imported=True)
        bundle, _ = export_bundle([paper])
        with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
            data = archive.read('papers_download.json')
        self.assertFalse(data.startswith(b'\xef\xbb\xbf'))
        self.assertIn('中文简称'.encode('utf-8'), data)
        self.assertEqual(json.loads(data), [{'简称':'中文简称','论文标题':paper['title'],'论文链接':paper['url'],
            'paperId':A,'其他链接':{
                'DOI':['https://doi.org/10.1000/example'],
                'arXiv':['https://arxiv.org/abs/1706.03762','https://arxiv.org/pdf/1706.03762'],
                'PubMed':['https://pubmed.ncbi.nlm.nih.gov/12345678/'],
                'PMC':['https://pmc.ncbi.nlm.nih.gov/articles/PMC7654321/'],
                'ACL':['https://aclanthology.org/2025.acl-long.1/'],
                'DBLP':['https://dblp.org/rec/conf/nips/VaswaniSPUJGKP17'],
                'PDF':['https://publisher.example/download?id=1','https://publisher.example/second.pdf?x=a,b'],
                'author.example':['https://author.example/code','https://author.example/data']}}])

    def test_empty_export_has_three_csv_headers_and_empty_json_list(self):
        bundle, edges = export_bundle([])
        self.assertEqual(edges, 0)
        with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
            self.assertEqual(archive.namelist(), ['papers.csv','papers_meta.csv','papers_download.json','citations.csv','papers.bib'])
            for name, headers in (
                    ('papers.csv',['简称','论文标题','paperId','abstract']),
                    ('papers_meta.csv',['简称','论文标题','论文链接','paperId','citation number','date','relevance']),
                    ('citations.csv',['source','target'])):
                self.assertEqual(list(csv.reader(io.StringIO(archive.read(name).decode('utf-8-sig')))), [headers])
            self.assertEqual(json.loads(archive.read('papers_download.json')), [])
            self.assertEqual(archive.read('papers.bib'), b'')

    def test_bibtex_export_uses_unique_keys_and_keeps_recorded_entries(self):
        entries = ('@article{shared,\n title = {中文标题}\n}',
                   "@['JournalArticle', 'Conference']{Shared,\n title = {第二篇}\n}",
                   '@misc{shared-2,\n title = {第三篇}\n}', 'unavailable')
        papers = [canonical_paper(record(pid, citationStyles={'bibtex':entry}))
                  for pid, entry in zip((A,B,C,D), entries)]
        bundle, _ = export_bundle(papers)
        with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
            self.assertEqual(archive.read('papers.bib').decode('utf-8'),
                             entries[0]+'\n\n@misc{Shared-3,\n title = {第二篇}\n}\n\n'+entries[2]+'\n')
        self.assertEqual([paper.bibtex for paper in papers], list(entries))

    def test_split_exports_preserve_missing_metadata_and_zero_citation_count(self):
        missing = canonical_paper({'paperId':B,'title':'Unknown'})
        zero = canonical_paper({'paperId':A,'title':'Zero','citationCount':0}, imported=True)
        bundle, _ = export_bundle([missing,zero])
        with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
            papers = list(csv.DictReader(io.StringIO(archive.read('papers.csv').decode('utf-8-sig'))))
            meta = list(csv.DictReader(io.StringIO(archive.read('papers_meta.csv').decode('utf-8-sig'))))
            downloads = json.loads(archive.read('papers_download.json'))
        self.assertEqual([p['paperId'] for p in papers], [B,A])
        self.assertEqual([p['paperId'] for p in meta], [B,A])
        self.assertEqual([p['paperId'] for p in downloads], [B,A])
        self.assertEqual([p['abstract'] for p in papers], ['',''])
        self.assertEqual([p['citation number'] for p in meta], ['','0'])
        self.assertEqual([p['date'] for p in meta], ['',''])
        self.assertEqual([p['relevance'] for p in meta], ['','100%'])

    def test_export_filter_defaults_and_validation(self):
        self.assertEqual(export_filters({}), {'relevanceThreshold':0,'minCitations':None,'minLastAuthorCitations':None,
            'dateFrom':'','dateTo':'','allowEmptyDate':True,'requireAbstract':False,'requirePdf':False,'venues':[]})
        invalid = [{'minCitations':value} for value in (-1,1.5,True,'5',[],{})]
        invalid += [{key:value} for key in ('dateFrom','dateTo')
                    for value in (None,1,'20250201','2025-02-30','0000-01-01','2025-1-01')]
        invalid += [{key:value} for key in ('allowEmptyDate','requireAbstract','requirePdf') for value in (None,1,'true')]
        invalid += [{'dateFrom':'2026-01-01','dateTo':'2025-01-01'}]
        for params in invalid:
            with self.subTest(params=params), self.assertRaises(ValueError):
                export_filters(params)

    def test_export_filters_are_combined_with_inclusive_count_and_date_limits(self):
        paper = canonical_paper(record(A), imported=True)
        paper.update(citationCount=5,date='2025-01-02',abstract='摘要')
        filters = export_filters({'relevanceThreshold':.5,'minCitations':5,
            'dateFrom':'2025-01-02','dateTo':'2025-01-02','allowEmptyDate':False,'requireAbstract':True})
        self.assertTrue(matches_export(paper,filters))
        for change in ({'citationCount':4},{'date':'2025-01-01'},{'date':'2025-01-03'},
                       {'date':'2025-02-30'},{'abstract':''},{'abstract':' \n\t'},{'abstract':None}):
            with self.subTest(change=change):
                self.assertFalse(matches_export({**paper,**change},filters))
        self.assertFalse(matches_export(paper,{**filters,'relevanceThreshold':1}))
        self.assertTrue(matches_export(paper,export_filters({'dateFrom':'2025-01-02'})))
        self.assertTrue(matches_export(paper,export_filters({'dateTo':'2025-01-02'})))

    def test_export_empty_date_option_does_not_bypass_other_conditions(self):
        paper = canonical_paper(record(A), imported=True)
        filters = export_filters({'dateFrom':'2026-01-01','dateTo':'2026-12-31','requireAbstract':True})
        for value in (None,'',' \t'):
            with self.subTest(date=value):
                self.assertTrue(matches_export({**paper,'date':value},filters))
                self.assertFalse(matches_export({**paper,'date':value},{**filters,'allowEmptyDate':False}))
                self.assertFalse(matches_export({**paper,'date':value,'abstract':' '},filters))
        self.assertFalse(matches_export(paper,filters),'An out-of-range known date is still excluded')
        self.assertFalse(matches_export({**paper,'date':''}, {**filters,'relevanceThreshold':1}))
        self.assertFalse(matches_export({**paper,'date':''}, {**filters,'minCitations':100}))

    def test_export_unknown_citation_count_is_distinct_from_zero(self):
        paper = canonical_paper(record(A), imported=True)
        self.assertTrue(matches_export({**paper,'citationCount':None},export_filters({})))
        self.assertFalse(matches_export({**paper,'citationCount':None},export_filters({'minCitations':0})))
        self.assertTrue(matches_export({**paper,'citationCount':0},export_filters({'minCitations':0})))
