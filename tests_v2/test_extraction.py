"""Extraction scope, Codex output validation, retries and cancellation."""
from hashlib import sha256
import json
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import Mock, patch

from paper_atlas_v2.codex_agent import CodexAgent, INSTRUCTION_MAX_BYTES, instruction_metadata
from paper_atlas_v2.paper import Paper
from paper_atlas_v2.workflow import Service
from tests_v2.support import A, B, C, D, E, Harness, PDFResponse


def pdf_url(paper_id):
    return f'https://publisher.example/{paper_id[0]}.pdf'


class ExtractionTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.close)
        self.agent = Mock(spec=CodexAgent)
        self.agent.status.return_value = {'ready':True, 'message':'模拟 ChatGPT 登录'}
        self.h.service.agent = self.agent

    def prepare(self, *papers, with_pdf=()):
        for paper_id in with_pdf:
            self.h.http.records[paper_id]['openAccessPdf'] = {'url':pdf_url(paper_id)}
        self.h.import_ids(*papers)
        task = self.h.run('inspect')
        self.assertEqual(task['status'], 'completed', task['error'])
        return task, {'inspectionId':task['id'], 'instructions':'返回指定 JSON 字段'}

    def test_frozen_scope_and_manual_retry_preserve_successes(self):
        inspection, params = self.prepare(A, B, C, D, with_pdf=(A, B, D))
        self.h.import_ids(E)
        self.h.store.edit_paper(self.h.id, A, lambda p:p.update(title='Changed title', openAccessPdf=None))
        self.h.http.pdf_responses[pdf_url(D)] = PDFResponse(b'<html>Invalid PDF</html>')
        self.h.http.calls.clear()

        def first_pass(path, paper, settings, ctx, *, instruction_directory=None):
            self.assertTrue(path.read_bytes().startswith(b'%PDF-'))
            self.assertEqual(settings['model'], 'gpt-6.1-terra')
            self.assertEqual(settings['effort'], 'high')
            self.assertEqual(settings['concurrency'], 4)
            if paper.paper_id == B:
                raise ValueError('Codex 的最终回复不是有效 JSON。')
            return {'model':{'paperId':'response field'}, 'n':0, 'unknown':None}

        self.agent.extract.side_effect = first_pass
        task = self.h.run('extract', {**params, 'paperIds':[E]})
        self.assertEqual(task['status'], 'partial', task['error'])
        self.assertEqual(task['stats']['extracted'], 1)
        self.assertEqual(task['stats']['skipped'], 1)
        self.assertEqual(task['stats']['failed'], 2)
        self.assertEqual(self.h.http.calls, [])
        result = self.h.service.extraction_result(task['id'])
        self.assertEqual(result['params']['inspectionSha256'], inspection['snapshot']['sha256'])
        self.assertEqual([p['paperId'] for p in result['papers']], [A, B, C, D])
        self.assertEqual([p['status'] for p in result['papers']],
                         ['extracted', 'extractionFailed', 'noPdf', 'pdfDownloadFailed'])
        self.assertEqual(result['papers'][0]['title'], 'Paper A')
        self.assertEqual(result['papers'][0]['extraction'], {'model':{'paperId':'response field'}, 'n':0, 'unknown':None})

        self.h.store.delete_task(inspection['id'])
        self.agent.extract.reset_mock()
        self.agent.extract.side_effect = None
        self.agent.extract.return_value = ['valid array', 0, None]
        self.h.http.pdf_calls.clear()
        self.h.http.pdf_responses.clear()
        self.h.service = Service(self.h.store, self.h.client, self.h.root/'exports', agent=self.agent)
        retry = self.h.service.resume(task['id'], background=False)
        self.assertEqual(retry['status'], 'completed', retry['error'])
        self.assertEqual([request.full_url for request in self.h.http.pdf_calls], [pdf_url(D)])
        self.assertCountEqual([call.args[1].paper_id for call in self.agent.extract.call_args_list], [B, D])
        result = self.h.service.extraction_result(task['id'])
        self.assertEqual(result['papers'][1]['extraction'], ['valid array', 0, None])
        self.assertEqual(retry['warnings'], [])
        directory = self.h.service.export_pdf_dir(task['id'])
        self.assertTrue(directory.is_dir())
        self.h.service.delete_workspace(self.h.id)
        self.assertFalse(directory.exists())

    def test_parallelism_follows_requested_limit(self):
        _, params = self.prepare(A, B, C, D, with_pdf=(A, B, C, D))
        rendezvous = threading.Barrier(2, timeout=4)
        active, peak = 0, 0
        lock = threading.Lock()

        def run_at_same_time(path, paper, settings, ctx, *, instruction_directory=None):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            rendezvous.wait()
            with lock:
                active -= 1
            return None

        self.agent.extract.side_effect = run_at_same_time
        task = self.h.run('extract', {**params, 'model':'gpt-6.2-sol', 'effort':'medium', 'concurrency':2})
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual(peak, 2)
        self.assertEqual([p['extraction'] for p in self.h.service.extraction_result(task['id'])['papers']], [None]*4)

    def test_cancel_and_continue_do_not_repeat_completed_papers(self):
        _, params = self.prepare(A, B, C, with_pdf=(A, B, C))
        started = threading.Event()

        def wait_for_cancellation(path, paper, settings, ctx, *, instruction_directory=None):
            if paper.paper_id == B:
                started.set()
                ctx.wait(10)
            return {'paper':paper.paper_id}

        self.agent.extract.side_effect = wait_for_cancellation
        task = self.h.service.start(self.h.id, 'extract', {**params, 'concurrency':1})
        runtime = self.h.service.active[self.h.id]
        self.assertTrue(started.wait(5))
        self.h.service.cancel(task['id'])
        runtime['thread'].join(5)
        self.assertEqual(self.h.store.get_task(task['id'])['status'], 'cancelled')
        self.assertEqual([call.args[1].paper_id for call in self.agent.extract.call_args_list], [A, B])
        with self.assertRaises(ValueError):
            self.h.service.extraction_result(task['id'])
        self.agent.extract.reset_mock()
        self.agent.extract.side_effect = None
        self.agent.extract.return_value = {'continued':True}
        retry = self.h.service.resume(task['id'], background=False)
        self.assertEqual(retry['status'], 'completed', retry['error'])
        self.assertEqual([call.args[1].paper_id for call in self.agent.extract.call_args_list], [B, C])
        self.assertEqual(self.h.service.extraction_result(task['id'])['papers'][0]['extraction'], {'paper':A})

    def test_request_validation_precedes_download_or_agent_execution(self):
        _, params = self.prepare(A, with_pdf=(A,))
        other = self.h.store.create_workspace()['id']
        with self.assertRaisesRegex(ValueError, '当前工作区'):
            self.h.service.start(other, 'extract', params, background=False)
        for invalid in ({'instructions':' '}, {'instructions':'a'*20001}, {'model':'--bad'},
                        {'effort':[]}, {'concurrency':True}, {'concurrency':17},
                        {'inspectionId':None}, {'inspectionId':'missing'}):
            with self.subTest(invalid=next(iter(invalid))), self.assertRaises(ValueError):
                self.h.run('extract', {**params, **invalid})
        self.assertEqual(self.h.http.pdf_calls, [])
        self.agent.extract.assert_not_called()
        self.agent.status.return_value = {'ready':False, 'message':'请用 ChatGPT 登录'}
        task = self.h.run('extract', params)
        self.assertEqual(task['status'], 'failed')
        self.assertIn('ChatGPT', task['error'])
        self.assertEqual(self.h.http.pdf_calls, [])

    def test_uploaded_instructions_are_frozen_and_reused_after_restart(self):
        inspection, _ = self.prepare(A, B, with_pdf=(A, B))
        content = ('# 抽取说明\n' + '按照表格中的编码项逐项抽取。\n'*2000).encode()
        self.agent.prepare_instructions.side_effect = CodexAgent().prepare_instructions

        def extract_from_file(path, paper, settings, ctx, *, instruction_directory):
            self.assertEqual((instruction_directory/'instructions.md').read_bytes(), content)
            if paper.paper_id == B and self.agent.extract.call_count <= 2:
                raise ValueError('模拟失败')
            return {'code':paper.paper_id}

        self.agent.extract.side_effect = extract_from_file
        task = self.h.service.start(self.h.id, 'extract', {'inspectionId':inspection['id'], 'concurrency':1},
                                    background=False, instruction_upload=('抽取说明.md', content))
        self.assertEqual(task['status'], 'partial', task['error'])
        info = {'name':'抽取说明.md', 'format':'md', 'bytes':len(content), 'sha256':sha256(content).hexdigest()}
        self.assertEqual(task['params']['instructionFile'], info)
        self.assertNotIn('instructions', task['params'])
        self.assertEqual(self.h.store.extraction_file(task['id']), content)

        self.h.service = Service(self.h.store, self.h.client, self.h.root/'exports', agent=self.agent)
        retry = self.h.service.resume(task['id'], background=False)
        self.assertEqual(retry['status'], 'completed', retry['error'])
        self.assertEqual([call.args[1].paper_id for call in self.agent.extract.call_args_list], [A, B, B])
        self.assertFalse(self.agent.extract.call_args.kwargs['instruction_directory'].exists())
        self.assertEqual(self.h.service.extraction_result(task['id'])['params']['instructionFile'], info)
        self.h.service.delete_workspace(self.h.id)
        self.assertIsNone(self.h.store.extraction_file(task['id']))

    def test_invalid_instruction_files_fail_before_creating_a_task(self):
        inspection, _ = self.prepare(A, with_pdf=(A,))
        before = self.h.store.list_tasks(self.h.id)
        bad_files = [('file.docx', b'unsupported'), ('file.pdf', b'wrong signature'), ('file.md', b'\xff'),
                     ('empty.txt', b' \n'), ('large.pdf', b'a'*(INSTRUCTION_MAX_BYTES+1))]
        for filename, content in bad_files:
            with self.subTest(filename=filename), self.assertRaises(ValueError):
                self.h.service.start(self.h.id, 'extract', {'inspectionId':inspection['id']}, background=False,
                                     instruction_upload=(filename, content))
        self.assertEqual(self.h.store.list_tasks(self.h.id), before)
        self.assertEqual(self.h.http.pdf_calls, [])
        self.agent.status.assert_not_called()

    def test_legacy_error_replies_are_reclassified_and_only_failed_papers_retried(self):
        _, params = self.prepare(A, B, with_pdf=(A, B))
        self.agent.extract.return_value = {'sampleSize':12}
        task = self.h.run('extract', params)
        self.assertEqual(task['status'], 'completed', task['error'])
        task.pop('extractionResultVersion')
        self.h.store.save_task(task)
        old_reply = {'kind':'extraction', 'paperId':B, 'status':'extracted',
                     'extraction':{'error':'The files are in a directory this session is not permitted to read.', 'paperId':B}}
        self.h.store.save_result(task['id'], '__extraction__' + B, old_reply)

        details = self.h.service.task_details(task['id'])
        self.assertEqual(details['status'], 'partial')
        self.assertEqual(details['stats']['extracted'], 1)
        self.assertEqual(details['stats']['failed'], 1)
        self.assertEqual(self.h.service.task_list(self.h.id)[0], details)
        self.assertIn(old_reply, self.h.store.get_task(task['id'])['results'])
        summary = self.h.service.extraction_result(task['id'])
        self.assertEqual(summary['stats'], details['stats'])
        self.assertEqual(summary['papers'][1]['status'], 'extractionFailed')
        self.assertIn('无法读取', summary['papers'][1]['message'])
        self.assertNotIn('extraction', summary['papers'][1])

        self.agent.extract.reset_mock()
        self.h.http.pdf_calls.clear()
        retried = self.h.service.resume(task['id'], background=False)
        self.assertEqual(retried['status'], 'completed', retried['error'])
        self.assertEqual(retried['stats']['extracted'], 2)
        self.assertEqual(self.h.http.pdf_calls, [])
        self.assertEqual([call.args[1].paper_id for call in self.agent.extract.call_args_list], [B])

    def test_new_error_reply_is_saved_as_failed(self):
        _, params = self.prepare(A, with_pdf=(A,))
        self.agent.extract.return_value = {'error':'Unable to read the paper.'}
        task = self.h.run('extract', params)
        self.assertEqual(task['status'], 'partial', task['error'])
        result, = self.h.service.extraction_result(task['id'])['papers']
        self.assertEqual(result['status'], 'extractionFailed')
        self.assertIn('无法读取', result['message'])
        self.assertNotIn('extraction', result)


class CodexOutputTests(unittest.TestCase):
    def test_pdf_instruction_text_and_pages_are_readable_in_each_turn(self):
        pdf = b'%PDF-1.4\nTest instructions'
        metadata = instruction_metadata('Instruction Figures.PDF', pdf)
        paper = Paper(paper_id=A, title='Study')
        agent = CodexAgent()

        def cli(command, ctx, cwd, timeout, message, log=None, input_file=None):
            if command[0] == 'pdftotext':
                Path(command[-1]).write_text('Text from figure instructions' if Path(command[-1]).name == 'instructions.txt' else 'Paper text')
            elif command[0] == 'pdftoppm':
                (cwd/'page-1.png').write_bytes(b'figure' if Path(command[-2]).name == 'uploaded.pdf' else b'paper page')
            else:
                self.assertEqual((cwd/'paper.txt').read_text(), 'Paper text')
                self.assertEqual((cwd/'instructions'/'instructions.txt').read_text(), 'Text from figure instructions')
                self.assertEqual((cwd/'instructions'/'page-1.png').read_bytes(), b'figure')
                self.assertIn('instructions/page-*.png', input_file.read().decode())
                prefix = 'permissions.paper-extraction.filesystem='
                rules = next(arg.removeprefix(prefix) for arg in command if arg.startswith(prefix))
                expected = [':minimal', str(cwd)]
                if sys.platform == 'linux':
                    expected.append(str(Path(command[0]).resolve()))
                expected_rules = [json.dumps(path, ensure_ascii=False) + '="read"' for path in expected]
                if sys.platform != 'linux':
                    expected_rules.append('":slash_tmp"="deny"')
                self.assertEqual(rules, '{' + ','.join(expected_rules) + '}')
                self.assertIn('permissions.paper-extraction.network.enabled=false', command)
                self.assertIn('approval_policy="never"', command)
                Path(command[command.index('--output-last-message')+1]).write_text(
                    '{"status":"extracted","extraction":{"verified":true}}')
            return 0

        context = Mock()
        with (patch.object(agent, '_cli', return_value='codex'),
              patch('paper_atlas_v2.codex_agent.shutil.which', side_effect=lambda name:name),
              patch.object(agent, '_run', side_effect=cli),
              agent.prepare_instructions(metadata, pdf, context) as instructions):
            params = {'model':'gpt-6.1-terra', 'effort':'high', 'instructionFile':metadata}
            for _ in range(2):
                self.assertEqual(agent.extract(Path('paper.pdf'), paper, params, context,
                                               instruction_directory=instructions), {'verified':True})
        self.assertFalse(instructions.exists())

    def test_session_permission_error_reports_a_safe_reason(self):
        agent = CodexAgent()
        paper = Paper(paper_id=A, title='Study')
        params = {'model':'gpt-6.1-terra', 'effort':'high', 'instructions':'抽取说明'}

        def cli(command, ctx, cwd, timeout, message, log=None, input_file=None):
            log.write(b'failed to load AGENTS.md instructions: Permission denied (os error 13) at /private/path')
            return 1

        with (patch.object(agent, '_cli', return_value='codex'), patch.object(agent, '_render_pdf'),
              patch.object(agent, '_run', side_effect=cli)):
            with self.assertRaises(ValueError) as raised:
                agent.extract(Path('fake.pdf'), paper, params, None)
        self.assertEqual(str(raised.exception), 'Codex 无法读取抽取工作目录，沙箱会话未启动。')

    def test_only_strict_json_final_messages_are_accepted(self):
        paper = Paper(paper_id=A, title='Study')
        params = {'model':'gpt-6.1-terra', 'effort':'high', 'instructions':'抽取说明'}
        agent = CodexAgent()
        valid = ('{"n":0,"missing":null}', 'false', 'null', '[1,"研究"]', '{"sampleSize":20,"error":0.001}')
        invalid = (chr(96)*3 + 'json\n{}\n' + chr(96)*3, '{} trailing',
                   '{"n":NaN}', '{"n":1e999}', '{"text":"\\ud800"}', '')
        replies = [('{"status":"extracted","extraction":' + data + '}', None) for data in valid]
        replies += [(raw, '有效 JSON') for raw in invalid]
        replies += [('{"status":"failed","error":"Access blocked by filesystem policy"}', '无法读取'),
                    ('{"error":"Unable to open file: permission denied","paperId":"x"}', '无法读取'),
                    ('{"status":"extracted","extraction":{"error":"Unable to read the PDF"}}', '无法读取'),
                    ('{"status":"extracted"}', '抽取状态或结果'), ('false', '抽取状态')]
        for raw, expected_error in replies:
            with self.subTest(raw=raw):
                def cli(command, ctx, cwd, timeout, message, log=None, input_file=None):
                    if command[0] == 'pdftotext':
                        Path(command[-1]).write_text('Extracted text')
                    elif command[0] == 'pdftoppm':
                        (cwd/'page-1.png').touch()
                    else:
                        self.assertEqual(command[command.index('-m')+1], 'gpt-6.1-terra')
                        self.assertIn('model_reasoning_effort="high"', command)
                        self.assertIn('forced_login_method="chatgpt"', command)
                        self.assertIn('抽取说明', input_file.read().decode('utf-8'))
                        Path(command[command.index('--output-last-message')+1]).write_text(raw, encoding='utf-8')
                    return 0

                with (patch.object(agent, '_cli', return_value='codex'),
                      patch('paper_atlas_v2.codex_agent.shutil.which', side_effect=lambda name:name),
                      patch.object(agent, '_run', side_effect=cli)):
                    if expected_error is None:
                        agent.extract(Path('fake.pdf'), paper, params, None)
                    else:
                        with self.assertRaisesRegex(ValueError, expected_error):
                            agent.extract(Path('fake.pdf'), paper, params, None)
