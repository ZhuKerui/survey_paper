"""Verify actual dispatch spacing across endpoints, retries, threads and processes; no network."""
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import app
import test_semantic_scholar as smoke
from s2_rate_limit import SemanticScholarLimiter, retry_after_seconds


class FakeClock:
    def __init__(self):
        self.now = 1000.0
        self.lock = threading.Lock()

    def time(self):
        with self.lock:
            return self.now

    def sleep(self, seconds):
        with self.lock:
            self.now += seconds


class Response(io.BytesIO):
    status = 200


class LimiterTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'rate.sqlite3'
        self.clock = FakeClock()

    def limiter(self):
        return SemanticScholarLimiter(self.path, clock=self.clock.time, sleep=self.clock.sleep)

    def test_independent_instances_and_concurrent_threads_share_spacing(self):
        limiters = [self.limiter(), self.limiter()]
        barrier = threading.Barrier(6)
        starts, failures = [], []
        def run(index):
            try:
                barrier.wait(timeout=3)
                with limiters[index % 2].request():
                    starts.append(self.clock.time())
                    self.clock.sleep(.2)
            except Exception as exc:
                failures.append(exc)
        threads = [threading.Thread(target=run, args=(i,)) for i in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(5)
        self.assertFalse(failures, failures)
        self.assertTrue(all(not t.is_alive() for t in threads))
        self.assertEqual(len(starts), 6)
        self.assertTrue(all(b - a >= 1.1 - 1e-8 for a, b in zip(starts, starts[1:])), starts)

    def test_failed_request_commits_cooldown_for_other_instance(self):
        with self.assertRaisesRegex(ValueError, 'upstream'):
            with self.limiter().request() as slot:
                slot.defer(7)
                raise ValueError('upstream failure')
        with self.limiter().request():
            self.assertEqual(self.clock.time(), 1007)

    def test_shared_file_enforces_real_cross_process_spacing(self):
        program = ('import sys,time;sys.path.insert(0,sys.argv[1]);'
                   'from s2_rate_limit import SemanticScholarLimiter;'
                   'limiter=SemanticScholarLimiter(sys.argv[2]);'
                   '\nwith limiter.request(): print(time.monotonic(),flush=True)')
        args = [sys.executable, '-c', program, str(Path(__file__).resolve().parent), str(self.path)]
        processes = [subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
        try:
            starts = []
            for process in processes:
                out, err = process.communicate(timeout=10)
                self.assertEqual(process.returncode, 0, err)
                starts.append(float(out.strip()))
            self.assertGreaterEqual(abs(starts[1] - starts[0]), 1.0)
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                    process.wait()

    def test_retry_after_numeric_date_and_invalid_values(self):
        self.assertEqual(retry_after_seconds('5'), 5)
        self.assertEqual(retry_after_seconds('Thu, 01 Jan 1970 00:02:00 GMT', now=100), 20)
        self.assertEqual(retry_after_seconds('Thu, 01 Jan 1970 00:02:00 GMT', now=200), 0)
        for value in (None, 'invalid', '-1', 'NaN', 'Infinity'):
            self.assertIsNone(retry_after_seconds(value))
        with self.assertRaises(ValueError):
            SemanticScholarLimiter(self.path, interval=.5)


class RequestPacingTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.clock = FakeClock()
        self.limiter = SemanticScholarLimiter(self.root / 'rate.sqlite3', clock=self.clock.time, sleep=self.clock.sleep)
        for target, attribute, value in ((app, 'S2_LIMITER', self.limiter), (app, 'DB', self.root / 'dashboard.sqlite3')):
            edit = patch.object(target, attribute, value)
            edit.start()
            self.addCleanup(edit.stop)

    def test_all_endpoints_and_automatic_host_detection_share_one_limit(self):
        starts = []
        def request(*args, **kwargs):
            starts.append(self.clock.time())
            return Response(b'{"data":[]}')
        with patch.object(app, 'urlopen', side_effect=request):
            app.s2('/paper/search', {'query': 'x'})
            app.s2('/paper/p', {'fields': 'paperId'})
            app.relations('p', 'references', 0)
            app.relations('p', 'citations', 0)
            app.reference_ids('p', 0)
            app.remote(app.S2 + '/paper/direct')  # No paced flag: host detection must still apply.
            app.s2('/paper/search', {'query': 'x'})  # Cache hit consumes no request slot.
        self.assertEqual(len(starts), 6)
        self.assertTrue(all(b - a >= 1.1 - 1e-8 for a, b in zip(starts, starts[1:])), starts)

    def test_retry_and_next_request_respect_shared_retry_after(self):
        starts = []
        def request(*args, **kwargs):
            starts.append(self.clock.time())
            if len(starts) == 1:
                raise HTTPError(app.S2, 429, 'limited', {'Retry-After': '5'}, io.BytesIO(b'{}'))
            return Response(b'{}')
        with patch.object(app, 'urlopen', side_effect=request):
            app.remote(app.S2 + '/paper/first')
            app.remote(app.S2 + '/paper/other')
        self.assertEqual(starts[:2], [1000, 1005])
        self.assertGreaterEqual(starts[2] - starts[1], 1.1 - 1e-8)

    def test_long_cooldown_applies_to_following_request_without_early_retry(self):
        starts = []
        def request(*args, **kwargs):
            starts.append(self.clock.time())
            if len(starts) == 1:
                raise HTTPError(app.S2, 429, 'limited', {'Retry-After': '120'}, io.BytesIO(b'{}'))
            return Response(b'{}')
        with patch.object(app, 'urlopen', side_effect=request):
            with self.assertRaises(app.UpstreamAPIError):
                app.remote(app.S2 + '/paper/first')
            self.assertEqual(self.clock.time(), 1000)
            app.remote(app.S2 + '/paper/other')
        self.assertEqual(starts, [1000, 1120])

    def test_independent_smoke_script_uses_the_same_dispatch_lane(self):
        starts = []
        def request(*args, **kwargs):
            starts.append(self.clock.time())
            return Response(b'{"data":[]}')
        separate_instance = SemanticScholarLimiter(self.root / 'rate.sqlite3', clock=self.clock.time, sleep=self.clock.sleep)
        with patch.object(app, 'urlopen', side_effect=request), patch.object(smoke, 'urlopen', side_effect=request), patch.object(smoke, 'LIMITER', separate_instance), patch.object(sys, 'argv', ['test_semantic_scholar.py']), redirect_stdout(io.StringIO()):
            app.remote(app.S2 + '/paper/first')
            self.assertEqual(smoke.main(), 0)
            app.remote(app.S2 + '/paper/last')
        self.assertEqual(len(starts), 3)
        self.assertTrue(all(b - a >= 1.1 - 1e-8 for a, b in zip(starts, starts[1:])), starts)

    def test_smoke_429_cooldown_is_shared_with_dashboard(self):
        error = HTTPError(app.S2, 429, 'limited', {'Retry-After': '7'}, io.BytesIO(b'{}'))
        with patch.object(smoke, 'urlopen', side_effect=error), patch.object(smoke, 'LIMITER', self.limiter), patch.object(sys, 'argv', ['test_semantic_scholar.py']), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(smoke.main(), 1)
        starts = []
        def request(*args, **kwargs):
            starts.append(self.clock.time())
            return Response(b'{}')
        with patch.object(app, 'urlopen', side_effect=request):
            app.remote(app.S2 + '/paper/next')
        self.assertEqual(starts, [1007])

    def test_other_api_requests_do_not_use_semantic_scholar_limit(self):
        with patch.object(self.limiter, 'request', side_effect=AssertionError('Wrong API limiter')), patch.object(app, 'urlopen', return_value=Response(b'{}')):
            self.assertEqual(app.remote('https://api.openai.com/v1/models'), {})


if __name__ == '__main__':
    unittest.main()
