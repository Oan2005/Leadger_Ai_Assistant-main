"""O1: the database connection pool. Fake connections; no database needed.

    python -m unittest tests.test_db_pool -v
"""
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from tests import support  # noqa: F401  (must run before any `app` import)

from psycopg2 import extensions  # noqa: E402

from app.database import db_connection  # noqa: E402
from app.database.db_connection import ConnectionPool  # noqa: E402


class FakeConn:
    def __init__(self):
        self.closed = 0
        self.autocommit = False
        self.info = SimpleNamespace(transaction_status=extensions.TRANSACTION_STATUS_IDLE)
        self.commits = self.rollbacks = 0

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1
        self.info.transaction_status = extensions.TRANSACTION_STATUS_IDLE

    def close(self):
        self.closed = 1


class SlowConnector:
    """Opening a connection takes `delay` seconds; records peak concurrency and every connection."""

    def __init__(self, delay=0.0, fail=0):
        self.delay, self.fail = delay, fail
        self.lock = threading.Lock()
        self.active = self.peak = 0
        self.made = []

    def __call__(self):
        with self.lock:
            if self.fail:
                self.fail -= 1
                raise OSError("database unreachable")
            self.active += 1
            self.peak = max(self.peak, self.active)
        time.sleep(self.delay)
        with self.lock:
            self.active -= 1
            conn = FakeConn()
            self.made.append(conn)
            return conn


def in_threads(fn, n):
    out, threads = [None] * n, []
    for i in range(n):
        threads.append(threading.Thread(target=lambda i=i: out.__setitem__(i, fn(i))))
    start = time.perf_counter()
    [t.start() for t in threads]
    [t.join() for t in threads]
    return out, time.perf_counter() - start


class ConnectionPoolTests(unittest.TestCase):
    def test_new_connections_open_in_parallel_not_one_by_one(self):
        connect = SlowConnector(delay=0.3)
        pool = ConnectionPool(connect, maxconn=10)
        conns, wall = in_threads(lambda i: pool.getconn(), 5)
        self.assertLess(wall, 0.9)  # serially this took >= 1.5 s
        self.assertEqual(connect.peak, 5)
        self.assertEqual(len({id(c) for c in conns}), 5)

    def test_never_exceeds_max_connections_and_waiters_get_one(self):
        connect = SlowConnector(delay=0.02)
        pool = ConnectionPool(connect, maxconn=2)
        peak = {"in_use": 0, "max": 0}
        lock = threading.Lock()

        def borrow(_):
            conn = pool.getconn()
            with lock:
                peak["in_use"] += 1
                peak["max"] = max(peak["max"], peak["in_use"])
            time.sleep(0.03)
            with lock:
                peak["in_use"] -= 1
            pool.putconn(conn)
            return True

        results, _ = in_threads(borrow, 8)
        self.assertTrue(all(results))
        self.assertEqual(len(connect.made), 2)
        self.assertEqual(peak["max"], 2)
        self.assertEqual(pool.stats(), {"open": 2, "idle": 2, "max": 2})

    def test_idle_connections_are_reused_most_recent_first(self):
        pool = ConnectionPool(SlowConnector(), maxconn=5)
        a, b = pool.getconn(), pool.getconn()
        pool.putconn(a)
        pool.putconn(b)
        self.assertIs(pool.getconn(), b)

    def test_a_closed_idle_connection_is_discarded(self):
        connect = SlowConnector()
        pool = ConnectionPool(connect, maxconn=1)
        conn = pool.getconn()
        pool.putconn(conn)
        conn.closed = 2  # the server dropped it while idle
        fresh = pool.getconn()
        self.assertIsNot(fresh, conn)
        self.assertEqual(pool.stats()["open"], 1)

    def test_returned_connection_in_a_transaction_is_rolled_back(self):
        pool = ConnectionPool(SlowConnector(), maxconn=1)
        conn = pool.getconn()
        conn.info.transaction_status = extensions.TRANSACTION_STATUS_INERROR
        pool.putconn(conn)
        self.assertEqual(conn.rollbacks, 1)
        self.assertIs(pool.getconn(), conn)

    def test_connection_in_unknown_state_is_closed(self):
        pool = ConnectionPool(SlowConnector(), maxconn=1)
        conn = pool.getconn()
        conn.info.transaction_status = extensions.TRANSACTION_STATUS_UNKNOWN
        pool.putconn(conn)
        self.assertTrue(conn.closed)
        self.assertEqual(pool.stats(), {"open": 0, "idle": 0, "max": 1})

    def test_failed_connect_frees_its_slot(self):
        pool = ConnectionPool(SlowConnector(fail=1), maxconn=1)
        with self.assertRaises(OSError):
            pool.getconn()
        self.assertEqual(pool.stats()["open"], 0)
        self.assertIsNotNone(pool.getconn())


class WarmUpTests(unittest.TestCase):
    def test_warm_opens_connections_in_parallel_within_the_limit(self):
        connect = SlowConnector(delay=0.2)
        pool = ConnectionPool(connect, maxconn=4)
        start = time.perf_counter()
        self.assertEqual(pool.warm(10), 4)
        self.assertLess(time.perf_counter() - start, 0.6)
        self.assertEqual(pool.stats(), {"open": 4, "idle": 4, "max": 4})

    def test_warm_with_the_database_down_neither_raises_nor_breaks_the_pool(self):
        connect = SlowConnector(fail=3)
        pool = ConnectionPool(connect, maxconn=3)
        with self.assertLogs(db_connection.logger, "WARNING"):
            self.assertEqual(pool.warm(3), 0)
        self.assertEqual(pool.stats()["open"], 0)
        self.assertIsNotNone(pool.getconn())  # the database is back

    def test_startup_warm_up_returns_immediately(self):
        pool = ConnectionPool(SlowConnector(delay=0.5), maxconn=3)
        with mock.patch.object(db_connection, "_get_pool", return_value=pool), \
                mock.patch.object(db_connection, "DATABASE_URL", "postgresql://test"):
            start = time.perf_counter()
            thread = db_connection.start_pool_warmup(3)
            self.assertLess(time.perf_counter() - start, 0.1)
            thread.join(5)
        self.assertEqual(pool.stats()["idle"], 3)

    def test_startup_warm_up_is_skipped_without_a_database_url_or_when_disabled(self):
        with mock.patch.object(db_connection, "DATABASE_URL", None):
            self.assertIsNone(db_connection.start_pool_warmup(3))
        self.assertIsNone(db_connection.start_pool_warmup(0))


class PooledConnectionTests(unittest.TestCase):
    def setUp(self):
        self.pool = ConnectionPool(SlowConnector(), maxconn=2)
        p = mock.patch.object(db_connection, "_get_pool", return_value=self.pool)
        p.start()
        self.addCleanup(p.stop)

    def test_commits_on_success_and_returns_the_connection(self):
        with db_connection.connect_to_database() as conn:
            pass
        self.assertEqual(conn.commits, 1)
        self.assertEqual(self.pool.stats()["idle"], 1)

    def test_rolls_back_on_error(self):
        with self.assertRaises(ValueError):
            with db_connection.connect_to_database() as conn:
                raise ValueError("boom")
        self.assertEqual(conn.rollbacks, 1)

    def test_autocommit_is_reset_before_reuse(self):
        with db_connection.connect_to_database(autocommit=True) as conn:
            self.assertTrue(conn.autocommit)
        self.assertFalse(conn.autocommit)
        self.assertEqual(conn.commits, 0)


if __name__ == "__main__":
    unittest.main()
