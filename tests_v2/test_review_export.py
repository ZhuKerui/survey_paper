"""A ZIP can only contain a completed review for this workspace, scope and paper list."""
import json
import os
import unittest
from unittest.mock import Mock, patch
import zipfile

from paper_atlas_v2.api import Cancelled
from paper_atlas_v2.codex_agent import CodexAgent
from paper_atlas_v2.workflow import Service
from tests_v2.support import A, B, C, Harness


class ReviewExportTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.close)
        self.agent = Mock(spec=CodexAgent)
        self.agent.status.return_value = {'ready':True}
        self.agent.extract.return_value = {'研究对象':'样本', 'missing':None}
        self.h.service.agent = self.agent
        self.h.http.records[A]['openAccessPdf'] = {'url':'https://publisher.example/a.pdf'}
        self.h.import_ids(A, B)
        self.options = {'filterLevel':'none'}

    def inspect(self, **extra):
        task = self.h.run('inspect', {**self.options, **extra})
        self.assertEqual(task['status'], 'completed', task['error'])
        return {'inspectionId':task['id']}

    def review(self, params, status='completed'):
        task = self.h.run('extract', {**params, 'instructions':'返回结果'})
        self.assertEqual(task['status'], status, task['error'])
        return task

    def check_zip(self, params, expected=None, *, resumed=None):
        calls = self.agent.extract.call_count
        task = resumed or self.h.run('export', params)
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual(self.agent.extract.call_count, calls)
        snapshot = self.h.store.export_snapshot(task['id'], final=True)
        name = 'paper-atlas-extraction.json'
        with zipfile.ZipFile(self.h.service.export_path(task['id'])) as archive:
            if expected is None:
                self.assertNotIn(name, archive.namelist())
                self.assertNotIn('extraction', snapshot)
                self.assertNotIn('extractionId', task)
            else:
                self.assertEqual(task['extractionId'], expected['taskId'])
                self.assertEqual(archive.namelist().count(name), 1)
                self.assertEqual(json.loads(archive.read(name)), expected)
                self.assertEqual(snapshot['extraction'], expected)
                self.assertEqual({p['paperId'] for p in snapshot['papers']},
                                 {p['paperId'] for p in expected['papers']})
        return task

    def test_direct_review_and_new_inspection_match_even_when_graph_options_change(self):
        direct = self.review(self.options)
        report = self.h.service.extraction_result(direct['id'])
        self.assertEqual(report['stats']['extracted'], 1)
        self.assertEqual(report['stats']['skipped'], 1)
        graph = self.inspect(strictPagination=True, refreshMetadata=True)
        loaded = self.h.service.inspection_graph(graph['inspectionId'])
        self.assertEqual(loaded['selectionKey'], direct['selectionKey'])
        self.check_zip(graph, report)
        self.check_zip(self.options, report)
        self.check_zip(self.inspect(includeDiscovered=True))
        self.check_zip(self.inspect(forceIncludeImported=True))
        self.check_zip(self.inspect(filterLevel='prefilter'))
        self.h.import_ids(C)
        self.check_zip(self.inspect())
        self.check_zip(graph, report)

    def test_only_latest_completed_match_is_used_and_foreign_task_cannot_be_injected(self):
        graph = self.inspect()
        self.agent.extract.side_effect = ValueError('模拟失败')
        self.review(graph, 'partial')
        self.check_zip(graph)
        self.agent.extract.side_effect = None
        first = self.review(graph)
        latest = self.review(self.options)
        self.agent.extract.side_effect = ValueError('模拟失败')
        self.review(graph, 'partial')
        self.agent.extract.side_effect = None
        self.review({**self.options, 'forceIncludeImported':True})
        report = self.h.service.extraction_result(latest['id'])
        self.check_zip({**graph, 'extractionId':first['id']}, report)
        self.h.id = self.h.store.create_workspace('Other')['id']
        self.h.import_ids(A, B)
        self.check_zip({**self.inspect(), 'extractionId':latest['id']})

    def test_prefilter_and_ai_settings_are_checked_even_when_ids_are_identical(self):
        self.h.service.save_prefilter(self.h.id, {'groups':[{'requireAbstract':True}]})
        rules = {'filterLevel':'prefilter'}
        review = self.review(rules)
        self.check_zip(self.inspect(**rules), self.h.service.extraction_result(review['id']))
        self.h.service.save_prefilter(self.h.id, {'groups':[{}]})
        self.check_zip(self.inspect(**rules))
        with patch.dict(os.environ, {'OPENAI_API_KEY':'test-only'}):
            first, second = self.h.filter(), self.h.filter()
        ai = {'filterLevel':'ai','filterTaskId':first['id'],'relevanceThreshold':0}
        task = self.review(ai)
        self.check_zip(self.inspect(**ai), self.h.service.extraction_result(task['id']))
        self.check_zip(self.inspect(**{**ai,'relevanceThreshold':.1}))
        self.check_zip(self.inspect(**{**ai,'filterTaskId':second['id']}))

    def test_resume_export_keeps_original_report_before_and_after_finalization(self):
        graph = self.inspect()
        original = self.review(graph)
        expected = self.h.service.extraction_result(original['id'])
        with patch.object(self.h.service.export_files, 'download', side_effect=Cancelled('中断')):
            export = self.h.run('export', graph)
        self.assertEqual(export['status'], 'cancelled')
        self.h.store.delete_task(original['id'])
        new = self.review(graph)
        self.h.service = Service(self.h.store, self.h.client, self.h.root/'exports', agent=self.agent)
        with patch.object(self.h.service.export_files, 'package', side_effect=Cancelled('打包中断')):
            interrupted = self.h.service.resume(export['id'], background=False)
        self.assertEqual(interrupted['status'], 'cancelled')
        frozen = self.h.store.export_snapshot(export['id'], final=True)
        self.assertEqual(frozen['extraction'], expected)
        resumed = self.h.service.resume(export['id'], background=False)
        self.check_zip(graph, expected, resumed=resumed)
        self.assertEqual(frozen, self.h.store.export_snapshot(export['id'], final=True))
        self.check_zip(graph, self.h.service.extraction_result(new['id']))
