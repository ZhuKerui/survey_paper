import csv
import io
import unittest
import zipfile

from tests_v2.support import A, B, C, record
from paper_atlas_v2.papers import HEADERS, accepted, canonical_paper, export_bundle, input_paper, parse_csv, relevance


class PaperSchemaTests(unittest.TestCase):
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

    def test_manual_move_preserves_real_ai_percentage(self):
        paper = canonical_paper(record(B))
        paper['assessment'] = {'relevant':False,'reviewAccepted':True,'votes':{'relevant':0,'valid':3,'failed':0}}
        self.assertTrue(accepted(paper))
        self.assertEqual(relevance(paper), 0)
        paper['assessment'] = {'relevant':True,'reviewAccepted':False,'votes':{'relevant':1,'valid':3,'failed':1}}
        self.assertFalse(accepted(paper))
        self.assertAlmostEqual(relevance(paper), 1/3)
        paper['assessment'] = {'relevant':None,'error':True,'votes':{'relevant':0,'valid':0,'failed':3}}
        self.assertIsNone(relevance(paper))
        self.assertFalse(accepted(paper))

    def test_csv_zip_round_trip_uses_paperids_for_edges_and_exactly_two_files(self):
        first = canonical_paper(record(A, 'Title, "quoted"\n第二行'), {'label':'Same'}, imported=True)
        second = canonical_paper(record(B), {'label':'Same'})
        second['assessment'] = {'relevant':False,'reviewAccepted':True,'votes':{'relevant':0,'valid':2,'failed':0}}
        first.update(references=[B,B,A,C], citations=[B])
        second.update(references=[A], citations=[A])
        bundle, edges = export_bundle([first,second])
        self.assertEqual(edges, 2)
        with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
            self.assertEqual(archive.namelist(), ['papers.csv','citations.csv'])
            self.assertTrue(archive.read('papers.csv').startswith(b'\xef\xbb\xbf'))
            text = archive.read('papers.csv').decode('utf-8-sig')
            rows = list(csv.DictReader(io.StringIO(text)))
            self.assertEqual(list(rows[0]), HEADERS)
            self.assertEqual(rows[0]['论文标题'], first['title'])
            self.assertEqual(rows[0]['relevance'], '100%')
            self.assertEqual(rows[1]['relevance'], '0%')
            self.assertEqual(rows[1]['简称'], rows[0]['简称'])
            self.assertEqual([p['paperId'] for p in parse_csv(text)], [A,B])
            graph = list(csv.DictReader(io.StringIO(archive.read('citations.csv').decode('utf-8-sig'))))
            self.assertEqual({(r['source'],r['target']) for r in graph}, {(A,B),(B,A)})
