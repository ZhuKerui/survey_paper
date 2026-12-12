import copy
import json
import os
import unittest
from unittest.mock import patch

from paper_atlas_v2.storage import Store
from tests_v2.support import A, B, C, Harness


class ResearchQuestionTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.close)
        environment = patch.dict(os.environ, {'OPENAI_API_KEY':'test-only'})
        environment.start()
        self.addCleanup(environment.stop)
        self.h.import_ids(A)
        self.h.run('discover')
        self.h.service.save_prefilter(self.h.id, {'screeningScope':'expanded'})
        self.question = {'title':'本地标签 UNIQUE_LABEL_不进入模型',
                         'summary':'GUI agents 如何通过长期记忆提升跨任务表现？',
                         'inclusionCriteria':'研究 GUI agents；提出跨任务记忆机制。',
                         'nonCoreCriteria':'不要求开源代码。',
                         'boundaryPrinciples':'仅单次任务内使用上下文窗口的工作不纳入。'}

    def test_structured_content_is_sent_without_label_or_client_query(self):
        supplied = {key:'  '+value+'\n' for key, value in self.question.items()}
        supplied['unknown'] = 'UNTRUSTED_EXTRA_FIELD'
        original = copy.deepcopy(supplied)
        task = self.h.filter(researchQuestion=supplied, query='FORGED_QUERY_DO_NOT_SEND')
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual(supplied, original)
        self.assertEqual(task['params']['researchQuestion'], self.question)
        self.assertCountEqual(task['params']['paperIds'], [A, B, C])
        self.assertEqual(len(self.h.http.judgments), 3)
        for payload in self.h.http.judgments:
            context = json.dumps(payload['messages'], ensure_ascii=False)
            for value in (self.question['title'], 'FORGED_QUERY_DO_NOT_SEND', 'UNTRUSTED_EXTRA_FIELD'):
                self.assertNotIn(value, context)
            requirement = json.loads(payload['messages'][1]['content'])['requirement']
            self.assertEqual(requirement, task['params']['query'])
            for key in ('summary', 'inclusionCriteria', 'nonCoreCriteria', 'boundaryPrinciples'):
                self.assertIn(self.question[key], requirement)
            self.assertIn('不得单独作为必须满足的门槛', requirement)
        restored = Store(self.h.store.path).get_task(task['id'])
        for result in restored['results']:
            self.assertEqual(result['assessment']['researchQuestion'], self.question)
            self.assertEqual(self.h.get()['papers'][result['paper'].paper_id].assessment,
                             result['assessment'])

    def test_questions_keep_separate_scores_and_export_freezes_restored_label(self):
        first = self.h.filter(researchQuestion=self.question)
        second_question = {**self.question, 'title':'第二个研究问题', 'summary':'如何评估记忆的可靠性？'}
        self.h.http.judgment_votes = {'Paper B':[False], 'Paper C':[True]}
        second = self.h.filter(researchQuestion=second_question)
        self.assertEqual(self.h.get()['papers'][B].ai_relevance, 0)
        self.assertEqual(self.h.get()['papers'][C].ai_relevance, 1)
        self.h.service.restore_filter(first['id'])
        self.assertEqual(self.h.get()['papers'][B].ai_relevance, 1)
        self.assertEqual(self.h.get()['papers'][C].ai_relevance, 0)
        self.assertEqual(self.h.get()['papers'][B].assessment['researchQuestion'], self.question)
        exported = self.h.run('export')
        self.assertEqual(exported['status'], 'completed', exported['error'])
        snapshot = self.h.store.export_snapshot(exported['id'], final=True)
        selected = {p['paperId']:p for p in snapshot['papers']}
        self.assertEqual(set(selected), {A, B})
        self.assertEqual(selected[B]['assessment']['researchQuestion'], self.question)
        self.h.service.restore_filter(second['id'])
        self.assertEqual(self.h.get()['papers'][B].assessment['researchQuestion'], second_question)
        self.assertEqual(self.h.store.export_snapshot(exported['id'], final=True), snapshot)
        self.assertEqual(self.h.store.get_task(first['id'])['params']['researchQuestion'], self.question)

    def test_cancel_resume_keeps_frozen_question_and_skips_finished_papers(self):
        def cancel_after_request(call):
            if call['path'] == '/v1/chat/completions':
                self.h.service.active[self.h.id]['cancel'].set()
        self.h.http.hook = cancel_after_request
        question = copy.deepcopy(self.question)
        task = self.h.filter(researchQuestion=question)
        self.assertEqual(task['status'], 'cancelled')
        self.assertEqual(len(self.h.store.get_task(task['id'])['results']), 1)
        question.update(title='已修改的草稿题目', summary='已修改的草稿内容')
        self.h.http.hook = None
        resumed = self.h.service.resume(task['id'], background=False)
        self.assertEqual(resumed['status'], 'completed', resumed['error'])
        self.assertEqual(resumed['params']['researchQuestion'], self.question)
        self.assertEqual(len(self.h.http.judgments), 3)
        for payload in self.h.http.judgments:
            self.assertEqual(json.loads(payload['messages'][1]['content'])['requirement'], task['params']['query'])

    def test_optional_fields_and_required_title(self):
        task = self.h.filter(researchQuestion={'summary':'  核心问题  ', 'title':' 标题 '})
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual(task['params']['researchQuestion'], {'summary':'核心问题', 'title':'标题',
            'inclusionCriteria':'', 'nonCoreCriteria':'', 'boundaryPrinciples':''})
        self.assertIn('（未设置）', task['params']['query'])
        for params in ({'query':'Q'}, {'researchQuestion':{'summary':'Q'}},
                       {'researchQuestion':{'title':'  ', 'summary':'Q'}}):
            with self.assertRaisesRegex(ValueError, '题目'):
                self.h.run('filter', {'model':'M', **params})

    def test_invalid_structured_fields_are_rejected_before_task_or_score_changes(self):
        self.h.filter()
        before = self.h.get()
        task_count = len(self.h.store.list_tasks(self.h.id))
        request_count = len(self.h.http.judgments)
        invalid = [None, [], '', {}, {'summary':'  '}, {'summary':1}, {'summary':'Q','title':None},
                   {'summary':'Q','title':'x'*201}, {'summary':'x'*20001},
                   {'summary':'x'*10001, 'inclusionCriteria':'y'*10000}]
        invalid.extend({'summary':'Q', key:[]} for key in ('inclusionCriteria','nonCoreCriteria','boundaryPrinciples'))
        for question in invalid:
            with self.subTest(question=str(question)[:100]), self.assertRaises(ValueError):
                self.h.filter(researchQuestion=question)
        self.assertEqual(self.h.get(), before)
        self.assertEqual(len(self.h.store.list_tasks(self.h.id)), task_count)
        self.assertEqual(len(self.h.http.judgments), request_count)


if __name__ == '__main__':
    unittest.main()
