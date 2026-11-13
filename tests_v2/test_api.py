import io
import json
import os
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from tests_v2.support import Harness, A, B, C, D, chat_response, record
from paper_atlas_v2.api import Cancelled, UpstreamError


class Context:
    def __init__(self, clock):
        self.clock, self.waits, self.messages = clock, [], []
        self.cancelled = False
    def check(self):
        if self.cancelled:
            raise Cancelled()
    def wait(self, seconds):
        self.check()
        self.waits.append(seconds)
        self.clock.sleep(seconds)
    def status(self, text, **changes):
        self.messages.append((text,changes))


def error(status, body=None, headers=None):
    return HTTPError('https://api.semanticscholar.org/test', status, 'upstream failure', headers or {},
                     io.BytesIO(json.dumps(body or {}).encode()))


class APITests(unittest.TestCase):
    def test_author_batches_deduplicate_zero_unknown_and_always_query(self):
        ids = [str(index) for index in range(1001)]
        self.h.http.authors = {identifier:{'authorId':identifier,'name':'Author '+identifier,'citationCount':0}
                               for identifier in ids[:-1]}
        result = self.h.client.author_metrics(ids + ids)
        self.assertEqual(len(result), 1001)
        self.assertEqual(result['0']['citationCount'], 0)
        self.assertIsNone(result['1000']['citationCount'])
        calls = [c for c in self.h.http.calls if c['path']=='/author/batch']
        self.assertEqual([len(c['payload']['ids']) for c in calls], [1000, 1])
        self.assertEqual(calls[0]['params']['fields'], 'authorId,name,citationCount')
        self.h.client.author_metrics(ids)
        self.assertEqual(len(self.h.http.calls), 4)
        self.h.http.authors['0']['citationCount'] = 9
        self.assertEqual(self.h.client.author_metrics(['0'])['0']['citationCount'], 9)

    def test_invalid_author_response_fails_instead_of_using_wrong_identity_or_count(self):
        for value in ({}, [], [None, None], [{'authorId':'wrong','citationCount':100}],
                      [{'authorId':'1','citationCount':True}], [{'authorId':'1','citationCount':-1}],
                      [{'authorId':'1','citationCount':'100'}]):
            self.h.http.hook = lambda call, value=value: value if call['path']=='/author/batch' else None
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.h.client.author_metrics(['1'])

    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.close)

    def test_metadata_batching_and_fresh_queries_across_different_id_sets(self):
        ids = [str(n).zfill(40) for n in range(53)]
        self.h.http.records.update({pid:record(pid) for pid in ids})
        result = self.h.client.metadata(ids)
        self.assertEqual(len(result), 53)
        batches = [c['payload']['ids'] for c in self.h.http.calls]
        self.assertEqual(list(map(len,batches)), [50,3])
        before = len(self.h.http.calls)
        self.h.client.metadata([ids[50],ids[2],ids[0]])
        self.assertEqual(len(self.h.http.calls), before+1)

    def test_metadata_resolves_alias_ids_and_missing_papers(self):
        result = self.h.client.metadata(['DOI:10.1/a','not-found'])
        self.assertEqual(result['DOI:10.1/a']['paperId'], A)
        self.assertIsNone(result['not-found'])
        self.assertEqual(self.h.client.metadata([A])[A]['title'], 'Paper A')
        self.assertEqual(len(self.h.http.calls), 2)

    def test_title_search_observes_updates_and_absence_immediately(self):
        self.assertEqual(self.h.client.search_title('Paper A')[0]['abstract'], 'Abstract for a')
        self.h.http.records[A]['abstract'] = 'Updated abstract'
        self.assertEqual(self.h.client.search_title('Paper A')[0]['abstract'], 'Updated abstract')
        self.h.http.search_results['Paper A'] = []
        self.assertEqual(self.h.client.search_title('Paper A'), [])
        self.assertEqual(len(self.h.http.calls), 3)

    def test_metadata_immediately_observes_upstream_changes(self):
        self.h.http.records[B]['abstract'] = None
        self.assertIsNone(self.h.client.metadata([B])[B]['abstract'])
        self.h.http.records[B]['abstract'] = 'New abstract'
        self.assertEqual(self.h.client.metadata([B])[B]['abstract'], 'New abstract')
        self.h.http.records[B]['abstract'] = None
        self.assertIsNone(self.h.client.metadata([B])[B]['abstract'])
        self.assertEqual(len(self.h.http.calls), 3)

    def test_discovery_queries_rich_neighbors_on_every_call(self):
        self.h.client.graphs([record(A)],True)
        rich = self.h.client.graphs([record(A)],True,include_metadata=True)
        self.assertEqual(len(self.h.http.calls),2)
        fields = self.h.http.calls[-1]['params']['fields']
        self.assertIn('references.abstract',fields)
        self.assertIn('citations.publicationDate',fields)
        self.assertIn('openAccessPdf',fields.split(','))
        self.assertIn('references.openAccessPdf',fields.split(','))
        self.assertIn('citations.openAccessPdf',fields.split(','))
        self.assertIn('references.externalIds',fields.split(','))
        self.assertNotIn('references.references',fields)
        graph = rich[A]['graphs']['references']
        self.assertEqual(graph['records'][B]['abstract'],'Abstract for b')
        self.assertNotIn('references',graph['records'][B])
        self.h.client.graphs([record(A)],True,include_metadata=True)
        self.h.client.graphs([record(A)],True)
        self.assertEqual(len(self.h.http.calls),4)

    def test_discovery_pagination_collects_metadata_on_every_page(self):
        self.h.http.records[A] = record(A,references=[B,C,D])
        self.h.http.truncate[(A,'references')] = 1
        self.h.http.page_size = 2
        result = self.h.client.graphs([record(A)],False,include_metadata=True)
        pages = [c for c in self.h.http.calls if c['path'].endswith('/references')]
        self.assertEqual([int(c['params']['offset']) for c in pages],[0,2])
        self.assertTrue(all('abstract' in c['params']['fields'] for c in pages))
        self.assertTrue(all('openAccessPdf' in c['params']['fields'].split(',') for c in pages))
        self.assertEqual(result[A]['graphs']['references']['records'][D]['title'],'Paper D')

    def test_429_waits_10_seconds_and_exactly_six_retries_then_last_error(self):
        ctx = Context(self.h.clock)
        self.h.http.hook = lambda call:(_ for _ in ()).throw(error(429))
        with self.assertRaises(UpstreamError) as caught:
            self.h.client.metadata([A],ctx)
        self.assertEqual(caught.exception.status,429)
        self.assertEqual(len(self.h.http.calls),7)
        self.assertEqual(ctx.waits,[10]*6)
        self.assertEqual(len(ctx.messages),13)  # one batch status plus wait/retry pairs

    def test_success_resets_retry_budget_for_following_requests(self):
        ctx = Context(self.h.clock)
        counts = {}
        def hook(call):
            key = call['payload']['ids'][0]
            counts[key] = counts.get(key,0)+1
            if counts[key] <= 6:
                raise error(429)
        self.h.http.hook = hook
        self.h.client.metadata([A],ctx)
        self.h.client.metadata([B],ctx)
        self.assertEqual(counts,{A:7,B:7})
        self.assertEqual(ctx.waits,[10]*12)

    def test_non_429_or_network_error_stops_immediately(self):
        for status in (400,401,403,404,500,503):
            with self.subTest(status=status):
                self.h.http.calls.clear()
                self.h.http.hook = lambda call:(_ for _ in ()).throw(error(status))
                with self.assertRaises(UpstreamError):
                    self.h.client.metadata([A],Context(self.h.clock))
                self.assertEqual(len(self.h.http.calls),1)
        self.h.http.hook = lambda call:(_ for _ in ()).throw(URLError('offline'))
        with self.assertRaisesRegex(ValueError,'无法连接'):
            self.h.client.metadata([A])

    def test_retry_after_and_cancellation_are_respected(self):
        ctx = Context(self.h.clock)
        count = 0
        def hook(call):
            nonlocal count
            count += 1
            if count == 1:
                raise error(429,headers={'Retry-After':'30'})
        self.h.http.hook = hook
        self.h.client.metadata([A],ctx)
        self.assertEqual(ctx.waits,[30])
        def cancel(call):
            ctx.cancelled = True
            raise error(429)
        self.h.http.hook = cancel
        before = len(self.h.http.calls)
        with self.assertRaises(Cancelled):
            self.h.client.metadata([B],ctx)
        self.assertEqual(len(self.h.http.calls)-before,1)

    def test_export_graphs_fetch_both_directions_on_each_call(self):
        output = self.h.client.graphs([record(A)], True)
        self.assertEqual(output[A]['graphs']['references']['ids'],[B])
        self.assertEqual(output[A]['graphs']['citations']['ids'],[C])
        call = self.h.http.calls[0]
        self.assertEqual(call['path'],'/paper/batch')
        self.assertIn('references.paperId',call['params']['fields'])
        self.assertIn('citations.paperId',call['params']['fields'])
        before = len(self.h.http.calls)
        self.h.client.graphs([record(A)],True)
        self.assertEqual(len(self.h.http.calls),before+1)

    def test_batch_only_keeps_partial_lists_without_null_unknown_or_mismatch_pagination(self):
        self.h.http.unavailable.add((A,'references'))
        self.h.http.records[A]['citationCount'] = None
        self.h.http.truncate[(B,'references')] = 0
        output = self.h.client.graphs([record(A),record(B)],True,strict_pagination=False)
        self.assertEqual(len(self.h.http.calls),1)
        self.assertEqual(output[A]['graphs']['references']['status'],'unavailable')
        self.assertEqual(output[A]['graphs']['citations']['ids'],[C])
        self.assertEqual(output[A]['graphs']['citations']['status'],'limited')
        self.assertFalse(output[B]['graphs']['references']['terminal'])
        self.assertTrue(output[B]['graphs']['references']['warnings'])

    def test_strict_mode_uses_only_the_current_tasks_graph_checkpoint(self):
        self.h.http.truncate[(A,'references')] = 0
        ctx = Context(self.h.clock)
        ctx.task = {'id':'current-task'}
        self.h.client.graphs([record(A)], True, ctx, strict_pagination=False)
        metrics = {'requests':0,'elapsedSeconds':0}
        output = self.h.client.graphs([record(A)], True, ctx, strict_pagination=True, metrics=metrics)
        self.assertEqual([call['path'] for call in self.h.http.calls], ['/paper/batch','/paper/'+A+'/references'])
        self.assertEqual(output[A]['graphs']['references']['ids'], [B])
        self.assertTrue(output[A]['graphs']['references']['terminal'])
        self.assertEqual(metrics['requests'], 1)
        self.assertAlmostEqual(metrics['elapsedSeconds'], 1.1)
        self.h.client.graphs([record(A)], True, ctx, strict_pagination=True, metrics=metrics)
        self.assertEqual(metrics['requests'], 1)
        ctx.task = {'id':'new-task'}
        self.h.client.graphs([record(A)], True, ctx, strict_pagination=False)
        self.assertEqual(self.h.http.calls[-1]['path'], '/paper/batch')
        self.assertEqual(len(self.h.http.calls), 3)

    def test_pagination_metrics_include_retries_and_each_new_query(self):
        self.h.http.truncate[(A,'references')] = 0
        count = 0
        def hook(call):
            nonlocal count
            if call['path'].endswith('/references'):
                count += 1
                if count == 1:
                    raise error(429)
                self.h.clock.sleep(5)
        self.h.http.hook = hook
        metrics = {'requests':0,'elapsedSeconds':0}
        self.h.client.graphs([record(A)], True, Context(self.h.clock), strict_pagination=True, metrics=metrics)
        self.assertEqual(metrics['requests'], 2)
        self.assertAlmostEqual(metrics['elapsedSeconds'], 16.1)
        fresh = {'requests':0,'elapsedSeconds':0}
        self.h.client.graphs([record(A)], True, strict_pagination=True, metrics=fresh)
        self.assertEqual(fresh['requests'], 1)
        self.assertAlmostEqual(fresh['elapsedSeconds'], 6.1)

    def test_strict_null_page_preserves_relations_already_seen_in_batch(self):
        self.h.http.records[A]['referenceCount'] = 2
        self.h.http.hook=lambda call:{'data':None} if call['path'].endswith('/references') else None
        output=self.h.client.graphs([record(A)],True,strict_pagination=True)
        graph=output[A]['graphs']['references']
        self.assertEqual(graph['ids'],[B])
        self.assertEqual(graph['status'],'unavailable')
        self.assertTrue(graph['terminal'])

    def test_truncated_nested_arrays_fall_back_to_all_pages(self):
        self.h.http.records[A] = record(A,references=[B,C,None,D],citations=[])
        self.h.http.truncate[(A,'references')] = 1
        self.h.http.page_size = 2
        output = self.h.client.graphs([record(A)],True)
        pages = [c for c in self.h.http.calls if c['path'].endswith('/references')]
        self.assertEqual([int(c['params']['offset']) for c in pages],[0,2])
        self.assertTrue(all(c['params']['limit']=='1000' for c in pages))
        graph = output[A]['graphs']['references']
        self.assertEqual(graph['ids'],[B,C,D])
        self.assertEqual(graph['rawCount'],4)
        self.assertEqual(graph['missingIds'],1)
        self.assertEqual(graph['status'],'limited')
        self.assertTrue(graph['terminal'])

    def test_unavailable_is_not_zero_and_invalid_cursors_are_rejected(self):
        self.h.http.unavailable.add((A,'references'))
        output = self.h.client.graphs([record(A)],True)
        self.assertEqual(output[A]['graphs']['references']['status'],'unavailable')
        self.assertIn('不能视为零引用',output[A]['graphs']['references']['warnings'][0])
        self.h.http.unavailable.clear()
        self.h.http.truncate[(A,'references')] = 0
        self.h.http.hook = lambda call:{'data':[],'next':0} if call['path'].endswith('/references') else None
        with self.assertRaisesRegex(ValueError,'分页游标'):
            self.h.client.graphs([record(A)],True)

    def test_api_queries_do_not_create_persistent_response_storage(self):
        self.h.client.metadata([A])
        self.h.client.author_metrics(['unknown'])
        self.h.client.graphs([record(A)], True, include_metadata=True)
        with self.h.store.connection() as connection:
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertFalse({'cache', 'cache_state', 'field_queries'} & tables)
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM graph_checkpoints').fetchone()[0], 0)

    def test_malformed_batch_response_is_not_silently_accepted(self):
        for payload in ({'data':[]}, [], [{'title':'no ID'}]):
            with self.subTest(payload=payload):
                self.h.http.hook = lambda call:payload
                with self.assertRaisesRegex(ValueError,'批量响应'):
                    self.h.client.metadata([A])

    def test_saved_post_response_delay_still_applies_to_v2_batch_requests(self):
        self.h.limiter.set_interval(2.5)
        starts = []
        def slow(call):
            starts.append(self.h.clock.time())
            self.h.clock.sleep(3)
        self.h.http.hook = slow
        self.h.client.metadata([A])
        self.h.client.metadata([B])
        self.assertEqual(starts,[1000,1005.5])

    def test_ai_quota_error_is_not_retried_or_exposed_verbatim(self):
        self.h.http.hook = lambda call:(_ for _ in ()).throw(error(429,{'error':{'code':'insufficient_quota','message':'SECRET'}}))
        import os
        from unittest.mock import patch
        with patch.dict(os.environ, {'OPENAI_API_KEY':'test-only'}):
            with self.assertRaises(UpstreamError) as caught:
                self.h.client.judge(record(A),'Q','M')
        self.assertEqual(len(self.h.http.calls),1)
        self.assertNotIn('SECRET',str(caught.exception))

    def test_chat_candidates_use_one_request_with_n_and_chat_specific_parameters(self):
        self.h.http.judgment_votes['Paper A'] = [True, False, True]
        with patch.dict(os.environ, {'OPENAI_API_KEY':'test-only'}):
            answers = self.h.client.judge(record(A), '研究要求', 'M', 'high', n=3)
        self.assertEqual([a['relevant'] for a in answers], [True, False, True])
        self.assertEqual(len(self.h.http.calls), 1)
        call = self.h.http.calls[0]
        self.assertEqual(call['path'], '/v1/chat/completions')
        payload = call['payload']
        self.assertEqual(payload['n'], 3)
        self.assertEqual(payload['model'], 'M')
        self.assertFalse(payload['store'])
        self.assertEqual(payload['reasoning_effort'], 'high')
        self.assertEqual([m['role'] for m in payload['messages']], ['system', 'user'])
        self.assertEqual(json.loads(payload['messages'][1]['content']), {
            'requirement':'研究要求','title':'Paper A','abstract':'Abstract for a'})
        self.assertTrue(payload['response_format']['json_schema']['strict'])
        self.assertEqual(payload['response_format']['type'], 'json_schema')
        self.assertEqual(set(payload['response_format']['json_schema']['schema']['required']), {'relevant', 'reason'})
        self.assertFalse(set(payload) & {'input', 'instructions', 'text', 'reasoning'})

    def test_chat_default_effort_and_n_one_still_use_chat_completions(self):
        with patch.dict(os.environ, {'OPENAI_API_KEY':'test-only'}):
            answers = self.h.client.judge(record(A), 'Q', 'M')
        self.assertEqual(len(answers), 1)
        self.assertTrue(answers[0]['relevant'])
        self.assertEqual(self.h.http.calls[0]['path'], '/v1/chat/completions')
        self.assertEqual(self.h.http.judgments[0]['n'], 1)
        self.assertNotIn('reasoning_effort', self.h.http.judgments[0])

    def test_chat_invalid_candidates_fail_individually_without_extra_requests(self):
        valid = chat_response([True, False])['choices']
        invalid = [
            {**valid[1], 'message':{'content':'not json'}},
            {**valid[1], 'message':{'content':'{"relevant": 1, "reason": "wrong type"}'}},
            {**valid[1], 'message':{'content':'{"relevant": false}'}},
            {**valid[1], 'message':{'content':'[]'}},
            {**valid[1], 'message':{'content':'{"relevant": false, "reason": "No", "extra": true}'}},
            {**valid[1], 'message':{'content':None}},
            {**valid[1], 'message':{'refusal':'Cannot answer', 'content':None}},
            {**valid[1], 'finish_reason':'length'},
            {**valid[1], 'finish_reason':'content_filter'},
            {'index':1, 'finish_reason':'stop'},
        ]
        with patch.dict(os.environ, {'OPENAI_API_KEY':'test-only'}):
            for candidate in invalid:
                with self.subTest(candidate=candidate):
                    self.h.http.calls.clear()
                    self.h.http.hook = lambda call:{'choices':[valid[0],candidate]}
                    answers = self.h.client.judge(record(A), 'Q', 'M', n=2)
                    self.assertEqual(len(self.h.http.calls), 1)
                    self.assertEqual(answers[0], {'relevant':True, 'reason':'模拟判断'})
                    self.assertIsNone(answers[1]['relevant'])
                    self.assertTrue(answers[1]['error'])
                    self.assertTrue(answers[1]['reason'])

    def test_chat_missing_duplicate_and_unordered_candidates_preserve_slot_counts(self):
        choices = chat_response([True, False, False])['choices']
        with patch.dict(os.environ, {'OPENAI_API_KEY':'test-only'}):
            self.h.http.hook = lambda call:{'choices':[choices[2],choices[0]]}
            answers = self.h.client.judge(record(A), 'Q', 'M', n=3)
            self.assertTrue(answers[0]['relevant'])
            self.assertTrue(answers[1]['error'])
            self.assertFalse(answers[2]['relevant'])
            self.h.http.hook = lambda call:{'choices':[choices[0],choices[1],choices[0]]}
            answers = self.h.client.judge(record(A), 'Q', 'M', n=3)
            self.assertTrue(answers[0]['error'], 'Duplicate index cannot count as two positive votes')
            self.assertFalse(answers[1]['relevant'])
            self.assertTrue(answers[2]['error'])
            self.h.http.hook = lambda call:{'choices':[]}
            self.assertTrue(all(v['error'] for v in self.h.client.judge(record(A),'Q','M',n=3)))

    def test_chat_malformed_envelopes_or_indices_are_not_treated_as_valid_votes(self):
        for result in ({}, {'choices':None}, [], {'choices':[None]}, {'choices':[{'index':True}]},
                       {'choices':[{'index':-1}]}, {'choices':[{'index':3}]}):
            with self.subTest(result=result), patch.dict(os.environ, {'OPENAI_API_KEY':'test-only'}):
                self.h.http.hook = lambda call:result
                with self.assertRaisesRegex(ValueError, 'Chat Completions'):
                    self.h.client.judge(record(A), 'Q', 'M', n=3)

    def test_chat_unsupported_n_fails_without_switching_endpoints_or_splitting_requests(self):
        self.h.http.hook = lambda call:(_ for _ in ()).throw(error(400))
        with patch.dict(os.environ, {'OPENAI_API_KEY':'test-only'}):
            with self.assertRaisesRegex(ValueError, 'HTTP 400.*n 多候选'):
                self.h.client.judge(record(A), 'Q', 'M', n=3)
        self.assertEqual(len(self.h.http.calls), 1)
        self.assertEqual(self.h.http.calls[0]['path'], '/v1/chat/completions')

    def test_chat_rejects_invalid_candidate_count_before_request(self):
        for n in (None, True, '3', 0, 17, 2.5):
            with self.subTest(n=n), self.assertRaises(ValueError):
                self.h.client.judge(record(A), 'Q', 'M', n=n)
        self.assertFalse(self.h.http.calls)
