from contextlib import contextmanager
import io
import json
import threading
import unittest
from urllib.error import HTTPError, URLError

from tests_v2.support import Harness, A, B, C, D, record
from paper_atlas_v2.api import APIClient, Cancelled, UpstreamError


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
    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.close)

    def test_metadata_batching_and_per_paper_cache_across_different_id_sets(self):
        ids = [str(n).zfill(40) for n in range(53)]
        self.h.http.records.update({pid:record(pid) for pid in ids})
        result = self.h.client.metadata(ids)
        self.assertEqual(len(result), 53)
        batches = [c['payload']['ids'] for c in self.h.http.calls]
        self.assertEqual(list(map(len,batches)), [50,3])
        before = len(self.h.http.calls)
        self.h.client.metadata([ids[50],ids[2],ids[0]])
        self.assertEqual(len(self.h.http.calls), before)

    def test_metadata_resolves_alias_ids_and_missing_papers(self):
        result = self.h.client.metadata(['DOI:10.1/a','not-found'])
        self.assertEqual(result['DOI:10.1/a']['paperId'], A)
        self.assertIsNone(result['not-found'])
        self.assertEqual(self.h.client.metadata([A])[A]['title'], 'Paper A')
        self.assertEqual(len(self.h.http.calls), 1)

    def test_fresh_supplement_bypasses_both_metadata_and_request_caches(self):
        self.h.http.records[B]['abstract'] = None
        self.h.client.metadata([B])
        self.h.http.records[B]['abstract'] = 'New abstract'
        self.assertIsNone(self.h.client.metadata([B])[B]['abstract'])
        fresh = self.h.client.metadata([B],refresh=True)
        self.assertEqual(fresh[B]['abstract'],'New abstract')
        self.assertEqual(len(self.h.http.calls),2)

    def test_discovery_upgrades_id_only_cache_and_keeps_rich_neighbors_cached(self):
        self.h.client.graphs([record(A)],True)
        rich = self.h.client.graphs([record(A)],True,include_metadata=True)
        self.assertEqual(len(self.h.http.calls),2)
        fields = self.h.http.calls[-1]['params']['fields']
        self.assertIn('references.abstract',fields)
        self.assertIn('citations.publicationDate',fields)
        self.assertNotIn('references.references',fields)
        graph = rich[A]['graphs']['references']
        self.assertEqual(graph['records'][B]['abstract'],'Abstract for b')
        self.assertNotIn('references',graph['records'][B])
        self.h.client.graphs([record(A)],True,include_metadata=True)
        self.h.client.graphs([record(A)],True)
        self.assertEqual(len(self.h.http.calls),2)

    def test_discovery_pagination_collects_metadata_on_every_page(self):
        self.h.http.records[A] = record(A,references=[B,C,D])
        self.h.http.truncate[(A,'references')] = 1
        self.h.http.page_size = 2
        result = self.h.client.graphs([record(A)],False,include_metadata=True)
        pages = [c for c in self.h.http.calls if c['path'].endswith('/references')]
        self.assertEqual([int(c['params']['offset']) for c in pages],[0,2])
        self.assertTrue(all('abstract' in c['params']['fields'] for c in pages))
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
        self.h.store.clear_cache()
        def cancel(call):
            ctx.cancelled = True
            raise error(429)
        self.h.http.hook = cancel
        before = len(self.h.http.calls)
        with self.assertRaises(Cancelled):
            self.h.client.metadata([B],ctx)
        self.assertEqual(len(self.h.http.calls)-before,1)

    def test_export_graphs_include_both_directions_and_reuse_full_neighbors(self):
        output = self.h.client.graphs([record(A)], True)
        self.assertEqual(output[A]['graphs']['references']['ids'],[B])
        self.assertEqual(output[A]['graphs']['citations']['ids'],[C])
        call = self.h.http.calls[0]
        self.assertEqual(call['path'],'/paper/batch')
        self.assertIn('references.paperId',call['params']['fields'])
        self.assertIn('citations.paperId',call['params']['fields'])
        before = len(self.h.http.calls)
        self.h.client.graphs([record(A)],True)
        self.assertEqual(len(self.h.http.calls),before)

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

    def test_strict_mode_upgrades_partial_cache_without_another_batch(self):
        self.h.http.truncate[(A,'references')] = 0
        self.h.client.graphs([record(A)],True,strict_pagination=False)
        metrics={'requests':0,'elapsedSeconds':0}
        output=self.h.client.graphs([record(A)],True,strict_pagination=True,metrics=metrics)
        self.assertEqual([call['path'] for call in self.h.http.calls],['/paper/batch','/paper/'+A+'/references'])
        self.assertEqual(output[A]['graphs']['references']['ids'],[B])
        self.assertTrue(output[A]['graphs']['references']['terminal'])
        self.assertEqual(metrics['requests'],1)
        self.assertAlmostEqual(metrics['elapsedSeconds'],1.1)
        self.h.client.graphs([record(A)],True,strict_pagination=True,metrics=metrics)
        self.assertEqual(metrics['requests'],1,'Reusing a completed graph makes no HTTP request')

    def test_pagination_metrics_include_retry_and_wait_but_not_cached_pages(self):
        self.h.http.truncate[(A,'references')] = 0
        self.h.client.graphs([record(A)],True,strict_pagination=False)
        count=0
        def hook(call):
            nonlocal count
            if call['path'].endswith('/references'):
                count+=1
                if count==1:raise error(429)
                self.h.clock.sleep(5)
        self.h.http.hook=hook
        metrics={'requests':0,'elapsedSeconds':0}
        self.h.client.graphs([record(A)],True,Context(self.h.clock),strict_pagination=True,metrics=metrics)
        self.assertEqual(metrics['requests'],2)
        self.assertAlmostEqual(metrics['elapsedSeconds'],16.1)
        # Retain raw request cache, discard only the full-neighbor cache.
        with self.h.store.connection() as connection:
            connection.execute('DELETE FROM cache WHERE kind=?',('graph',))
        cached={'requests':0,'elapsedSeconds':0}
        self.h.client.graphs([record(A)],True,strict_pagination=True,metrics=cached)
        self.assertEqual(cached['requests'],0)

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
        self.h.store.clear_cache()
        self.h.http.unavailable.clear()
        self.h.http.truncate[(A,'references')] = 0
        self.h.http.hook = lambda call:{'data':[],'next':0} if call['path'].endswith('/references') else None
        with self.assertRaisesRegex(ValueError,'分页游标'):
            self.h.client.graphs([record(A)],True)

    def test_clear_cache_does_not_get_repopulated_by_inflight_old_request(self):
        def clear(call):
            self.h.store.clear_cache()
        self.h.http.hook = clear
        self.h.client.metadata([A])
        self.assertIsNone(self.h.store.cache_get('metadata',A))
        with self.h.store.connection() as connection:
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM cache').fetchone()[0],0)

    def test_malformed_batch_response_is_not_silently_accepted(self):
        for payload in ({'data':[]}, [], [{'title':'no ID'}]):
            with self.subTest(payload=payload):
                self.h.store.clear_cache()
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
