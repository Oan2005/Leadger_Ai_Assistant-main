import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import psycopg2
from psycopg2 import extensions
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

DATABASE_URL = os.getenv("DATABASE_URL")

_MAX_CONNECTIONS = 10
# Connections opened in the background at startup (0 disables). Opening one costs ~2 s from the
# dev machine to the Supabase pooler, so warming spares the first requests after a (re)start.
_WARMUP_CONNECTIONS = max(0, min(_MAX_CONNECTIONS, int(os.getenv("DB_POOL_WARMUP", str(_MAX_CONNECTIONS)))))
_CONNECT_KWARGS = {"keepalives": 1, "keepalives_idle": 30, "keepalives_interval": 10, "keepalives_count": 3}


def _open_connection():
    return psycopg2.connect(dsn=DATABASE_URL, **_CONNECT_KWARGS)


class ConnectionPool:
    """Thread-safe pool of at most ``maxconn`` connections (idle + in use + being opened).

    psycopg2's ThreadedConnectionPool opened new connections while holding its lock, so requests
    that needed a new connection waited for each other: 5 concurrent requests on a cold pool took
    ~8.6 s each, against ~0.3 s once the pool was warm. Here connections open outside the lock, so
    a burst opens them in parallel. When every connection is in use, callers wait for one."""

    def __init__(self, connect, maxconn: int):
        self._connect = connect
        self._max = maxconn
        self._idle = []  # LIFO: the most recently used connection is the least likely to be stale
        self._open = 0
        self._cond = threading.Condition()

    def getconn(self):
        with self._cond:
            while True:
                while self._idle:
                    conn = self._idle.pop()
                    if not conn.closed:
                        return conn
                    self._open -= 1
                if self._open < self._max:
                    self._open += 1  # reserve the slot, then connect without holding the lock
                    break
                self._cond.wait()
        try:
            return self._connect()
        except BaseException:
            self._release_slot()
            raise

    def putconn(self, conn, close: bool = False) -> None:
        if not close and not conn.closed:
            status = conn.info.transaction_status
            if status == extensions.TRANSACTION_STATUS_UNKNOWN:
                close = True
            elif status != extensions.TRANSACTION_STATUS_IDLE:
                try:
                    conn.rollback()
                except Exception:
                    close = True
        if close or conn.closed:
            try:
                conn.close()
            except Exception:
                pass
            self._release_slot()
            return
        with self._cond:
            self._idle.append(conn)
            self._cond.notify()

    def _release_slot(self) -> None:
        with self._cond:
            self._open -= 1
            self._cond.notify()

    def warm(self, count: int) -> int:
        """Open up to ``count`` idle connections in parallel. Returns how many were opened; never
        raises, so an unreachable database only means requests open connections on demand."""
        def open_one(_):
            with self._cond:
                if self._open >= self._max or len(self._idle) >= count:
                    return None
                self._open += 1
            try:
                conn = self._connect()
            except Exception as exc:
                self._release_slot()
                return exc
            self.putconn(conn)
            return True

        with ThreadPoolExecutor(max_workers=max(1, count), thread_name_prefix="db-warmup") as pool:
            results = list(pool.map(open_one, range(count)))
        failures = [r for r in results if isinstance(r, Exception)]
        if failures:
            logger.warning("Database pool warm-up: %d of %d connections failed (%s)",
                           len(failures), count, type(failures[0]).__name__)
        return sum(r is True for r in results)

    def close_idle(self) -> None:
        with self._cond:
            idle, self._idle = self._idle, []
            self._open -= len(idle)
            self._cond.notify_all()
        for conn in idle:
            try:
                conn.close()
            except Exception:
                pass

    def stats(self) -> dict:
        with self._cond:
            return {"open": self._open, "idle": len(self._idle), "max": self._max}


_pool: ConnectionPool | None = None
_pool_lock = threading.Lock()


def _get_pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                if not DATABASE_URL:
                    raise ValueError("DATABASE_URL environment variable is not set")
                _pool = ConnectionPool(_open_connection, _MAX_CONNECTIONS)
    return _pool


def start_pool_warmup(count: int | None = None) -> threading.Thread | None:
    """Warm the pool in a background thread and return at once: startup never waits for the
    database, and a database outage is logged, not raised."""
    count = _WARMUP_CONNECTIONS if count is None else count
    if count <= 0 or not DATABASE_URL:
        return None

    def run():
        started = time.perf_counter()
        try:
            opened = _get_pool().warm(count)
        except Exception:
            logger.warning("Database pool warm-up failed", exc_info=True)
            return
        logger.info("Database pool warmed: %d connection(s) in %.1f s", opened, time.perf_counter() - started)

    thread = threading.Thread(target=run, name="db-pool-warmup", daemon=True)
    thread.start()
    return thread


def close_pool() -> None:
    """Close idle connections (at shutdown); connections still in use close when returned."""
    if _pool is not None:
        _pool.close_idle()


class _PooledConnection:
    """Borrows a pooled connection with the same semantics as ``with psycopg2.connect()``:
    commit on success, rollback on exception."""

    def __init__(self, autocommit: bool = False):
        self._conn = None
        self._autocommit = autocommit

    def __enter__(self):
        conn = _get_pool().getconn()
        if self._autocommit:
            conn.autocommit = True
        self._conn = conn
        return conn

    def __exit__(self, exc_type, exc_val, exc_tb):
        conn, self._conn = self._conn, None
        broken = False
        try:
            if not conn.closed:
                if conn.autocommit:
                    conn.autocommit = False
                elif exc_type is None:
                    conn.commit()
                else:
                    conn.rollback()
        except Exception:
            broken = True
            logger.exception("Failed to finalize pooled connection transaction")
            if exc_type is None:
                raise
        finally:
            _get_pool().putconn(conn, close=broken or bool(conn.closed))
        return False


def connect_to_database(autocommit: bool = False) -> _PooledConnection:
    """Use as ``with connect_to_database() as conn:``; the connection returns to the pool on exit.

    ``autocommit=True`` skips the BEGIN/COMMIT round trips; use it only for single statements."""
    return _PooledConnection(autocommit)
