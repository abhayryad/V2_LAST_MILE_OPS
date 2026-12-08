"""Small PostgreSQL connection pool (psycopg 3), one set of connections per database.

Where the order tables are is a *target*: "database.schema", e.g. "main.ecom"
(env dev) or "test.ecom" (env test), from ENV_SCHEMAS in .env. A target
without a database ("ecom") uses the database in DATABASE_URL. The pool picks
the database from the target; the SQL only ever sees the schema (schema_of).

Connections are kept open and reused. Each request borrows one connection
for the length of its transaction and gives it back.

SQL in this app is written with %(name)s placeholders, which psycopg takes
as they are. Table and column names are left unquoted, so PostgreSQL stores
them in lower case; dict_rows() hands them back in upper case, so the JSON
the API returns keeps the same keys it had on SQL Server (SALES_ORDER_CODE ...).
"""
import queue
import threading
from contextlib import contextmanager

import psycopg
from psycopg.conninfo import make_conninfo

from app.config import Settings, settings

# Current India time, used for every CREATED_AT / UPDATED_AT / ... column so
# the values don't depend on the server's own time zone.
NOW = "(now() AT TIME ZONE 'Asia/Kolkata')::timestamp(3)"


def split_target(target: str | None) -> tuple[str | None, str | None]:
    """"test.ecom" -> ("test", "ecom");  "ecom" -> (None, "ecom")."""
    if target and "." in target:
        db, schema = target.split(".", 1)
        return db, schema
    return None, target


def schema_of(target: str) -> str:
    return split_target(target)[1]


def run(cur, sql: str, params: dict | None = None):
    """Execute SQL that uses %(name)s placeholders."""
    cur.execute(sql, params or None)
    return cur


def dict_rows(cur) -> list[dict]:
    cols = [c.name.upper() for c in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def _alive(conn) -> bool:
    if conn.closed:
        return False
    try:
        conn.execute("SELECT 1").fetchall()
        return True
    except psycopg.Error:
        return False


class _OneDatabase:
    """Reused connections to one database."""

    def __init__(self, conninfo: str, size: int):
        self._conninfo = conninfo
        self._idle: "queue.LifoQueue" = queue.LifoQueue(maxsize=size)
        self._slots = threading.BoundedSemaphore(size)

    @contextmanager
    def connection(self):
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
                conn = psycopg.connect(self._conninfo, autocommit=True, connect_timeout=15,
                                       application_name="V2Dispatch")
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

    def close_all(self):
        while True:
            try:
                self._idle.get_nowait().close()
            except queue.Empty:
                return


class PgPool:
    def __init__(self, cfg: Settings = settings):
        self._cfg = cfg
        self._dbs: dict[str, _OneDatabase] = {}
        self._lock = threading.Lock()

    def _db(self, target: str | None) -> _OneDatabase:
        if not self._cfg.database_url:
            raise RuntimeError("DATABASE_URL is not set in .env")
        name = split_target(target)[0] or ""
        with self._lock:
            if name not in self._dbs:
                info = make_conninfo(self._cfg.database_url, dbname=name) if name else self._cfg.database_url
                self._dbs[name] = _OneDatabase(info, self._cfg.db_pool_size)
            return self._dbs[name]

    @contextmanager
    def connection(self, target: str | None = None):
        """Yields an autocommit connection to the target's database."""
        with self._db(target).connection() as conn:
            yield conn

    @contextmanager
    def transaction(self, target: str | None = None):
        """Yields a cursor; commits at the end, rolls back on any error."""
        with self.connection(target) as conn:
            conn.autocommit = False
            cur = conn.cursor()
            try:
                yield cur
                conn.commit()
            except BaseException:
                try:
                    conn.rollback()
                except psycopg.Error:
                    pass  # broken connection: connection() discards it
                raise

    def close_all(self):
        with self._lock:
            for db in self._dbs.values():
                db.close_all()
