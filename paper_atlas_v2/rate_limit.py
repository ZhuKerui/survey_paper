"""Process-shared Semantic Scholar request pacing for Paper Atlas v3."""
from contextlib import contextmanager
from datetime import timezone
from email.utils import parsedate_to_datetime
import math
from pathlib import Path
import sqlite3
import threading
import time


DEFAULT_INTERVAL = 1.1
MIN_INTERVAL = 1.0


def validate_interval(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < MIN_INTERVAL:
        raise ValueError('Semantic Scholar 请求后等待时间必须是至少 1 秒的有限数值。')
    return float(value)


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
    def __init__(self, path, interval=DEFAULT_INTERVAL, clock=None, sleep=None):
        self.path, self.interval = Path(path), validate_interval(interval)
        self.clock = clock or time.time
        self.sleep = sleep or time.sleep
        self.lock = threading.Lock()

    @contextmanager
    def _database(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=60, isolation_level=None)
        try:
            connection.execute('CREATE TABLE IF NOT EXISTS rate_limit (id INTEGER PRIMARY KEY, ready REAL NOT NULL)')
            connection.execute('CREATE TABLE IF NOT EXISTS rate_settings (id INTEGER PRIMARY KEY, interval_seconds REAL NOT NULL)')
            connection.execute('INSERT OR IGNORE INTO rate_settings VALUES (1, ?)', (self.interval,))
            yield connection
        finally:
            connection.close()

    def get_interval(self):
        with self._database() as connection:
            return connection.execute('SELECT interval_seconds FROM rate_settings WHERE id=1').fetchone()[0]

    def set_interval(self, value):
        interval = validate_interval(value)
        # Do not acquire self.lock: a request may be waiting through a long cooldown.
        with self._database() as connection:
            connection.execute('BEGIN IMMEDIATE')
            connection.execute('UPDATE rate_settings SET interval_seconds=? WHERE id=1', (interval,))
            # A larger setting also delays the next request; never shorten Retry-After.
            connection.execute('UPDATE rate_limit SET ready=MAX(ready, ?) WHERE id=1', (self.clock() + interval,))
            connection.commit()
        return interval

    @contextmanager
    def request(self):
        with self.lock:
            while True:
                # A separate database keeps rate-limit waiting independent of filter/history writes.
                with self._database() as connection:
                    connection.execute('BEGIN IMMEDIATE')
                    interval = connection.execute('SELECT interval_seconds FROM rate_settings WHERE id=1').fetchone()[0]
                    row = connection.execute('SELECT ready FROM rate_limit WHERE id=1').fetchone()
                    now = self.clock()
                    delay = max(0, (row[0] if row else 0) - now)
                    if delay > 0:
                        connection.commit()
                    else:
                        connection.execute('INSERT OR REPLACE INTO rate_limit VALUES (1, ?)', (now + interval,))
                        slot = RequestSlot(connection, self.clock)
                        try:
                            # Hold the cross-process lock through dispatch and response handling.
                            # Another caller cannot overtake a delayed thread immediately before urlopen.
                            yield slot
                        finally:
                            # Wait a full interval AFTER the response, even if the request was slow.
                            # Failure and any longer shared cooldown still count.
                            slot.defer(interval)
                            connection.commit()
                        return
                # Release SQLite while waiting; recheck after sleep in case another process extended cooldown.
                self.sleep(min(delay, 1.0))
