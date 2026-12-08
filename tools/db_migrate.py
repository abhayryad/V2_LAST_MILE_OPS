"""Apply database changes (sql/migrations/NNN_name.sql) that a database hasn't had yet.

    python -m tools.db_migrate              databases this folder's .env uses (ENV_SCHEMAS)
    python -m tools.db_migrate --db test    one database
    python -m tools.db_migrate --status     list what is applied / pending, change nothing

How it works
  * Every file in sql/migrations/ is one change, run in order of its number:
    001_initial.sql, 002_add_delivery_slot.sql, ...
  * Each database keeps a list of the files it has run in public.schema_migrations
    (version, name, checksum, applied_at). A file runs once per database, inside a
    transaction: it is all applied or not at all.
  * Release order: the test copy runs a new file against the `test` database when
    `develop` is deployed; the production copy runs it against `main` when the same
    file reaches `main`. Same file, same result, test first.

Rules for writing a migration
  * Never edit a file after it has run anywhere - add a new one. (An edited file is
    reported as CHANGED and stops the run.)
  * Write it so it can run on a table that already has data (ADD COLUMN ... NULL or
    with a DEFAULT, CREATE INDEX IF NOT EXISTS ...).
  * Nothing that can't run in a transaction (e.g. CREATE INDEX CONCURRENTLY).
Exit code 0 = all applied (or nothing to do).
"""
from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg.conninfo import conninfo_to_dict, make_conninfo

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

from app.config import settings  # noqa: E402  (after load_dotenv)
from app.db import split_target  # noqa: E402

MIGRATIONS = ROOT / "sql" / "migrations"
FILE = re.compile(r"^(\d{3,})_([A-Za-z0-9_]+)\.sql$")

TRACKING = """
CREATE TABLE IF NOT EXISTS public.schema_migrations (
    version     VARCHAR(20)   PRIMARY KEY,
    name        VARCHAR(200)  NOT NULL,
    checksum    CHAR(64)      NOT NULL,
    applied_at  TIMESTAMP(3)  NOT NULL DEFAULT (now() AT TIME ZONE 'Asia/Kolkata')::timestamp(3),
    applied_by  VARCHAR(100)  NOT NULL DEFAULT current_user
)"""


def say(msg: str) -> None:
    print(msg, flush=True)


def files() -> list[tuple[str, str, Path, str]]:
    """[(version, name, path, sha256)] sorted by version."""
    out = []
    for p in sorted(MIGRATIONS.glob("*.sql")):
        m = FILE.match(p.name)
        if not m:
            raise SystemExit(f"bad migration file name {p.name}: use NNN_what_it_does.sql")
        text = p.read_bytes().replace(b"\r\n", b"\n")  # same checksum whatever git did to line ends
        out.append((m.group(1), m.group(2), p, hashlib.sha256(text).hexdigest()))
    versions = [v for v, *_ in out]
    if len(versions) != len(set(versions)):
        raise SystemExit("two migration files have the same number")
    return out


def default_databases() -> list[str]:
    dbs = []
    for target in settings.env_schemas.values():
        db = split_target(target)[0] or conninfo_to_dict(settings.database_url).get("dbname")
        if db not in dbs:
            dbs.append(db)
    return dbs


def migrate(db: str, status_only: bool = False) -> bool:
    """Apply pending files to one database. Returns True when nothing is wrong."""
    if not settings.database_url:
        raise SystemExit("DATABASE_URL is not set in .env")
    with psycopg.connect(make_conninfo(settings.database_url, dbname=db), autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(hashtext('v2.schema_migrations'))")  # one run at a time
        try:
            conn.execute(TRACKING)
            done = {v: (n, c) for v, n, c in conn.execute(
                "SELECT version, name, checksum FROM public.schema_migrations").fetchall()}
            ok, pending = True, []
            for version, name, path, checksum in files():
                if version in done:
                    if done[version][1] != checksum:
                        say(f"  [{db}] {path.name}: CHANGED after it was applied - put the change in a new file")
                        ok = False
                    elif status_only:
                        say(f"  [{db}] {path.name}: applied")
                else:
                    pending.append((version, name, path, checksum))
            if not ok:
                return False
            if status_only:
                for _, _, path, _ in pending:
                    say(f"  [{db}] {path.name}: PENDING")
                return True
            if not pending:
                say(f"  [{db}] up to date ({len(done)} applied)")
            for version, name, path, checksum in pending:
                say(f"  [{db}] applying {path.name} ...")
                try:
                    with conn.transaction():
                        conn.execute(path.read_text(encoding="utf-8"))
                        conn.execute("INSERT INTO public.schema_migrations (version, name, checksum) VALUES (%s, %s, %s)",
                                     (version, name, checksum))
                except psycopg.Error as e:
                    say(f"  [{db}] {path.name} FAILED, nothing from it was kept: {e}")
                    return False
                say(f"  [{db}] applied {path.name}")
            return True
        finally:
            conn.execute("SELECT pg_advisory_unlock(hashtext('v2.schema_migrations'))")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", action="append", help="database name (repeatable); default: the ones in ENV_SCHEMAS")
    ap.add_argument("--status", action="store_true", help="only show applied / pending files")
    a = ap.parse_args()
    dbs = a.db or default_databases()
    say(f"migrations in {MIGRATIONS.relative_to(ROOT)}: {len(files())} file(s); databases: {', '.join(dbs)}")
    ok = all([migrate(db, a.status) for db in dbs])
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
