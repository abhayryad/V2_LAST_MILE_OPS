"""Small SQL Server connection pool (pyodbc).

Connections are kept open and reused. Each request borrows one connection
for the length of its transaction and gives it back.

SQL in this app is written with %(name)s placeholders; run() turns them
into pyodbc's ? placeholders in the right order.
"""
import queue
import re
import threading
from contextlib import contextmanager

import pyodbc

from app.config import Settings, settings

# Current India time, used for every CREATED_AT / UPDATED_AT / ... column so
# the values don't depend on the server's own time zone.
NOW = "CAST(SYSDATETIMEOFFSET() AT TIME ZONE 'India Standard Time' AS DATETIME2(3))"

_PARAM = re.compile(r"%\((\w+)\)s")


def run(cur, sql: str, params: dict | None = None):
    """Execute SQL that uses %(name)s placeholders."""
    params = params or {}
    names = _PARAM.findall(sql)
    cur.execute(_PARAM.sub("?", sql), [params[n] for n in names])
    return cur


def dict_rows(cur) -> list[dict]:
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def connection_string(cfg: Settings) -> str:
    parts = [
        f"DRIVER={{{cfg.db_driver}}}",
        f"SERVER={cfg.db_server}",
        f"DATABASE={cfg.db_name}",
        "APP=V2Dispatch",
        "TrustServerCertificate=" + ("yes" if cfg.db_trust_cert else "no"),
    ]
    if cfg.db_user:
        parts += [f"UID={cfg.db_user}", "PWD={" + (cfg.db_password or "").replace("}", "}}") + "}"]
    else:
        parts.append("Trusted_Connection=yes")  # Windows login
    return ";".join(parts)


def _connect(cfg: Settings):
    return pyodbc.connect(connection_string(cfg), autocommit=True, timeout=15)


def _alive(conn) -> bool:
    try:
        conn.cursor().execute("SELECT 1").fetchall()
        return True
    except pyodbc.Error:
        return False


class SqlServerPool:
    def __init__(self, cfg: Settings = settings):
        self._cfg = cfg
        self._idle: "queue.LifoQueue" = queue.LifoQueue(maxsize=cfg.db_pool_size)
        self._slots = threading.BoundedSemaphore(cfg.db_pool_size)

    @contextmanager
    def connection(self):
        """Yields an autocommit connection. Use transaction() for all-or-nothing work."""
        self._slots.acquire()
        conn = None
        try:
            try:
                conn = self._idle.get_nowait()
                if not _alive(conn):
                    conn.close()
                    conn = None
            except queue.Empty:
                pass
            if conn is None:
                conn = _connect(self._cfg)
            yield conn
            conn.autocommit = True
            self._idle.put_nowait(conn)
        except BaseException:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
            raise
        finally:
            self._slots.release()

    @contextmanager
    def transaction(self):
        """Yields a cursor; commits at the end, rolls back on any error."""
        with self.connection() as conn:
            conn.autocommit = False
            cur = conn.cursor()
            try:
                yield cur
                conn.commit()
            except BaseException:
                try:
                    conn.rollback()
                except pyodbc.Error:
                    pass  # broken connection: connection() discards it
                raise

    def close_all(self):
        while True:
            try:
                self._idle.get_nowait().close()
            except queue.Empty:
                return
