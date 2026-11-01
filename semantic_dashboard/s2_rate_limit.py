"""One shared Semantic Scholar request lane for dashboard threads and local scripts."""
from contextlib import contextmanager
from datetime import timezone
from email.utils import parsedate_to_datetime
import math
from pathlib import Path
import sqlite3
import threading
import time


MIN_INTERVAL = 1.1  # Safety margin above the user's one-request-per-second limit.


def retry_after_seconds(value, now=None):
    if value is None:
        return None
    try:
        seconds = float(value)
    except (ValueError, TypeError):
        try:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
            seconds = max(0, date.timestamp() - (time.time() if now is None else now))
        except (ValueError, TypeError, OverflowError, AttributeError):
            return None
    return seconds if math.isfinite(seconds) and seconds >= 0 else None


class RequestSlot:
    def __init__(self, connection, clock):
        self.connection, self.clock = connection, clock

    def defer(self, seconds):
        """Extend cooldown for every caller, including other processes."""
        self.connection.execute('UPDATE rate_limit SET ready=MAX(ready, ?) WHERE id=1',
                                (self.clock() + seconds,))


class SemanticScholarLimiter:
    def __init__(self, path, interval=MIN_INTERVAL, clock=None, sleep=None):
        if not math.isfinite(interval) or interval < 1:
            raise ValueError('Semantic Scholar 请求间隔不得小于 1 秒。')
        self.path, self.interval = Path(path), interval
        self.clock = clock or time.time
        self.sleep = sleep or time.sleep
        self.lock = threading.Lock()

    @contextmanager
    def request(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.lock:
            while True:
                # A separate database keeps rate-limit waiting independent of filter/history writes.
                connection = sqlite3.connect(self.path, timeout=60, isolation_level=None)
                try:
                    connection.execute('CREATE TABLE IF NOT EXISTS rate_limit (id INTEGER PRIMARY KEY, ready REAL NOT NULL)')
                    connection.execute('BEGIN IMMEDIATE')
                    row = connection.execute('SELECT ready FROM rate_limit WHERE id=1').fetchone()
                    now = self.clock()
                    delay = max(0, (row[0] if row else 0) - now)
                    if delay > 0:
                        connection.commit()
                    else:
                        connection.execute('INSERT OR REPLACE INTO rate_limit VALUES (1, ?)', (now + self.interval,))
                        try:
                            # Hold the cross-process lock through dispatch and response handling.
                            # Another caller cannot overtake a delayed thread immediately before urlopen.
                            yield RequestSlot(connection, self.clock)
                        finally:
                            # A failed HTTP request still consumes a slot and may set shared cooldown.
                            connection.commit()
                        return
                finally:
                    connection.close()
                # Release SQLite while waiting; recheck after sleep in case another process extended cooldown.
                self.sleep(min(delay, 1.0))


LIMITER = SemanticScholarLimiter(Path(__file__).resolve().parent / 'data' / 's2_rate_limit.sqlite3')
