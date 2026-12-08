"""Set up the PostgreSQL databases and copy the existing data from SQL Server.

    python -m tools.pg_migrate                 migrations + store master + orders, in every database
    python -m tools.pg_migrate --schema-only   only apply the migrations (same as tools.db_migrate)
    python -m tools.pg_migrate --stores-only   only refresh master.store_plant_master

Where things go comes from .env:
    DATABASE_URL   PostgreSQL login (its database part is replaced per env)
    ENV_SCHEMAS    dev=main.ecom;test=test.ecom   -> database.schema per env

What is copied (SQL Server 192.168.151.28 / DataV2 -> PostgreSQL):
    dbo.ORDER_*              -> main.ecom.order_*      (env dev)
    ECOM_TEST.ORDER_*        -> test.ecom.order_*      (env test)
    dbo.STORE_PLANT_MASTER   -> <each db>.master.store_plant_master

SQL Server login: DB_SERVER / DB_NAME / DB_DRIVER / DB_USER / DB_PASSWORD in .env.
Empty DB_USER: the MPOS SQL login (SQL28_USER / SQL28_PWD) if set, else the
Windows login running this script.

Safe to re-run: tables are only created when missing, and rows that already
exist in PostgreSQL (same key) are left alone. Ends with a row-count check.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg.conninfo import make_conninfo

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

from app.config import settings  # noqa: E402  (after load_dotenv)
from app.db import split_target  # noqa: E402
from tools.db_migrate import migrate  # noqa: E402

# env -> SQL Server schema the old order tables were in
SQLSERVER_SCHEMA = {"dev": "dbo", "test": "ECOM_TEST", "prd": "ECOM"}
SQLSERVER_STORES = "dbo.STORE_PLANT_MASTER"

# copy order: parents before children; key used for ON CONFLICT
TABLES = [
    ("ORDER_HEAD", "sales_order_code"),
    ("ORDER_ITEM", "sales_order_code, item_no"),
    ("ORDER_ADDRESS", "sales_order_code"),
    ("ORDER_RAW", "load_id"),
    ("ORDER_STATUS_LOG", "log_id"),
]


def say(msg: str) -> None:
    print(msg, flush=True)


def targets() -> list[tuple[str, str, str]]:
    """[(env, database, schema)] from ENV_SCHEMAS."""
    out = []
    for env, target in settings.env_schemas.items():
        db, schema = split_target(target)
        out.append((env, db or psycopg.conninfo.conninfo_to_dict(settings.database_url).get("dbname"), schema.lower()))
    return out


def sqlserver():
    import pyodbc

    parts = [
        f"DRIVER={{{os.getenv('DB_DRIVER') or 'ODBC Driver 18 for SQL Server'}}}",
        f"SERVER={os.getenv('DB_SERVER') or '192.168.151.28'}",
        f"DATABASE={os.getenv('DB_NAME') or 'DataV2'}",
        "APP=V2Dispatch-pg-migrate",
        "TrustServerCertificate=yes",
    ]
    user, pwd = os.getenv("DB_USER"), os.getenv("DB_PASSWORD")
    if not user and os.getenv("SQL28_PWD"):
        # the MPOS side's SQL login (mpos/config.py) - works from a local Administrator too
        user, pwd = os.getenv("SQL28_USER") or "ssis_new", os.getenv("SQL28_PWD")
    if user:
        parts += [f"UID={user}", "PWD={" + (pwd or "").replace("}", "}}") + "}"]
    else:
        parts.append("Trusted_Connection=yes")
    return pyodbc.connect(";".join(parts), timeout=15)


def pg(db: str):
    if not settings.database_url:
        sys.exit("DATABASE_URL is not set in .env")
    return psycopg.connect(make_conninfo(settings.database_url, dbname=db), autocommit=True)


def create_tables(pc, db: str) -> None:
    say(f"[{db}] applying sql/migrations ...")
    if not migrate(db):
        sys.exit(f"migrations failed in {db}")
    for (s, n) in pc.execute(
            "SELECT table_schema, count(*) FROM information_schema.tables "
            "WHERE table_schema IN ('ecom', 'sales_raw', 'master') GROUP BY 1 ORDER BY 1").fetchall():
        say(f"  [{db}] schema {s}: {n} tables")


def pg_columns(pc, schema: str, table: str) -> list[str]:
    return [r[0] for r in pc.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = %s AND table_name = %s "
        "ORDER BY ordinal_position", (schema, table.lower())).fetchall()]


def ss_columns(sc, schema: str, table: str) -> list[str]:
    cur = sc.cursor()
    cur.execute("SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ? "
                "ORDER BY ORDINAL_POSITION", schema, table)
    return [r[0] for r in cur.fetchall()]


def copy_orders(sc, pc, db: str, ss_schema: str, pg_schema: str) -> None:
    for table, key in TABLES:
        src_cols = ss_columns(sc, ss_schema, table)
        if not src_cols:
            say(f"  {ss_schema}.{table}: not in SQL Server - skipped")
            continue
        dst = set(pg_columns(pc, pg_schema, table))
        cols = [c for c in src_cols if c.lower() in dst]
        cur = sc.cursor()
        cur.execute(f"SELECT {', '.join('[' + c + ']' for c in cols)} FROM [{ss_schema}].[{table}]")
        sql = (f"INSERT INTO {pg_schema}.{table.lower()} ({', '.join(c.lower() for c in cols)}) "
               f"VALUES ({', '.join(['%s'] * len(cols))}) ON CONFLICT ({key}) DO NOTHING")
        read = 0
        with pc.cursor() as pcur:
            while True:
                batch = cur.fetchmany(1000)
                if not batch:
                    break
                rows = [tuple(v.replace("\x00", "") if isinstance(v, str) else v for v in r) for r in batch]
                pcur.executemany(sql, rows)
                read += len(rows)
        say(f"  DataV2 {ss_schema}.{table} -> {db}.{pg_schema}.{table.lower()}: {read} rows read")
    # identity must continue after the copied LOG_IDs
    pc.execute(f"SELECT setval(pg_get_serial_sequence('{pg_schema}.order_status_log', 'log_id'), "
               f"GREATEST((SELECT max(log_id) FROM {pg_schema}.order_status_log), 1))")


def copy_stores(rows, pc, db: str) -> None:
    dst = settings.store_master  # master.STORE_PLANT_MASTER
    with pc.transaction():
        pc.execute(f"TRUNCATE {dst}")
        with pc.cursor() as pcur:
            pcur.executemany(f"INSERT INTO {dst} (st_cd, st_full_nm, state) VALUES (%s, %s, %s)", rows)
    say(f"  [{db}] {dst.lower()}: {len(rows)} store rows")


def check(sc, pc, db: str, ss_schema: str, pg_schema: str) -> bool:
    ok = True
    for table, _ in TABLES:
        if not ss_columns(sc, ss_schema, table):
            continue
        cur = sc.cursor()
        cur.execute(f"SELECT COUNT(*) FROM [{ss_schema}].[{table}]")
        a = cur.fetchone()[0]
        b = pc.execute(f"SELECT count(*) FROM {pg_schema}.{table.lower()}").fetchone()[0]
        ok &= b >= a
        say(f"  {ss_schema + '.' + table:<26} {a:>8} -> {db}.{pg_schema}.{table.lower():<17} {b:>8}  "
            f"{'ok' if b >= a else 'MISSING ROWS'}")
    return ok


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--schema-only", action="store_true", help="only create the PostgreSQL tables")
    ap.add_argument("--stores-only", action="store_true", help="only refresh the store master copies")
    a = ap.parse_args()

    tg = targets()
    say("targets: " + ", ".join(f"{env} -> {db}.{schema}" for env, db, schema in tg))
    conns = {db: pg(db) for _, db, _ in tg}
    for db, pc in conns.items():
        say(f"PostgreSQL {pc.info.host}:{pc.info.port}/{db} as {pc.info.user}")
        if not a.stores_only:
            create_tables(pc, db)
    if a.schema_only:
        return

    sc = sqlserver()
    cur = sc.cursor()
    cur.execute("SELECT @@SERVERNAME, DB_NAME(), SUSER_SNAME()")
    say("SQL Server: " + " | ".join(str(v) for v in cur.fetchone()))

    say("copying store master ...")
    cur.execute(f"SELECT ST_CD, ST_FULL_NM, STATE FROM {SQLSERVER_STORES} WHERE ST_CD IS NOT NULL")
    stores = [tuple(r) for r in cur.fetchall()]
    for db, pc in conns.items():
        copy_stores(stores, pc, db)
    if a.stores_only:
        return

    say("copying orders ...")
    for env, db, schema in tg:
        if env in SQLSERVER_SCHEMA:
            copy_orders(sc, conns[db], db, SQLSERVER_SCHEMA[env], schema)
    say("row counts (SQL Server -> PostgreSQL):")
    ok = all([check(sc, conns[db], db, SQLSERVER_SCHEMA[env], schema) for env, db, schema in tg if env in SQLSERVER_SCHEMA])
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
