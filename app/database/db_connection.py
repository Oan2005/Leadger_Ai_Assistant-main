import logging
import os
import threading

from psycopg2 import pool
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

DATABASE_URL = os.getenv("DATABASE_URL")

_MAX_CONNECTIONS = 10

_pool: pool.ThreadedConnectionPool | None = None
_pool_lock = threading.Lock()
# ThreadedConnectionPool raises when exhausted; the semaphore makes callers wait instead.
_slots = threading.BoundedSemaphore(_MAX_CONNECTIONS)


def _get_pool() -> pool.ThreadedConnectionPool:
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                if not DATABASE_URL:
                    raise ValueError("DATABASE_URL environment variable is not set")
                _pool = pool.ThreadedConnectionPool(
                    minconn=1,
                    maxconn=_MAX_CONNECTIONS,
                    dsn=DATABASE_URL,
                    keepalives=1,
                    keepalives_idle=30,
                    keepalives_interval=10,
                    keepalives_count=3,
                )
    return _pool


class _PooledConnection:
    """Borrows a pooled connection with the same semantics as ``with psycopg2.connect()``:
    commit on success, rollback on exception."""

    def __init__(self):
        self._conn = None

    def __enter__(self):
        _slots.acquire()
        try:
            conn = _get_pool().getconn()
            if conn.closed:
                _get_pool().putconn(conn, close=True)
                conn = _get_pool().getconn()
        except Exception:
            _slots.release()
            raise
        self._conn = conn
        return conn

    def __exit__(self, exc_type, exc_val, exc_tb):
        conn, self._conn = self._conn, None
        broken = False
        try:
            if not conn.closed:
                if exc_type is None:
                    conn.commit()
                else:
                    conn.rollback()
        except Exception:
            broken = True
            logger.exception("Failed to finalize pooled connection transaction")
            if exc_type is None:
                raise
        finally:
            try:
                _get_pool().putconn(conn, close=broken or bool(conn.closed))
            finally:
                _slots.release()
        return False


def connect_to_database() -> _PooledConnection:
    """Use as ``with connect_to_database() as conn:``; the connection returns to the pool on exit."""
    return _PooledConnection()
