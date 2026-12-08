"""Dummy store portal: stores see their orders, accept, bill (MPOS) and deliver.

Page:  GET /portal
Data:  /portal/api/...   (test env only, see PORTAL_ENVS)

Order flow in the portal:
    NEW --accept--> ACCEPTED --bill--> BILLED --deliver--> DELIVERED
    NEW / ACCEPTED --reject--> REJECTED

This is a prototype: there is no store login yet. Anyone who can open
the page can act for any store, so it must only run against test data.
"""
from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal, Protocol

from fastapi import APIRouter, Depends, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

import psycopg

from app.db import NOW, dict_rows, run, schema_of

log = logging.getLogger("v2dispatch.portal")

PAGE = Path(__file__).parent / "static" / "portal.html"

# action -> (statuses it can start from, status it moves to)
TRANSITIONS: dict[str, tuple[tuple[str, ...], str]] = {
    "ACCEPT": (("NEW",), "ACCEPTED"),
    "REJECT": (("NEW", "ACCEPTED"), "REJECTED"),
    "BILL": (("ACCEPTED",), "BILLED"),
    "DELIVER": (("BILLED",), "DELIVERED"),
}
STATUSES = ("NEW", "ACCEPTED", "BILLED", "DELIVERED", "REJECTED")


class PortalAction(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    action: Literal["ACCEPT", "REJECT", "BILL", "DELIVER"]
    staff: str = Field(min_length=1, max_length=100)
    remarks: str | None = Field(default=None, max_length=500)
    bill_no: str | None = Field(default=None, min_length=1, max_length=50)
    bill_date: date | None = None
    bill_amount: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)

    @model_validator(mode="after")
    def _needs(self) -> "PortalAction":
        if self.action == "REJECT" and not self.remarks:
            raise ValueError("a reason is required to reject an order")
        if self.action == "BILL":
            missing = [n for n in ("bill_no", "bill_date", "bill_amount") if getattr(self, n) is None]
            if missing:
                raise ValueError(f"MPOS bill needs: {', '.join(missing)}")
            if self.bill_date > date.today():
                raise ValueError("bill date can't be in the future")
        return self


class PortalError(Exception):
    def __init__(self, http_status: int, code: str, message: str):
        super().__init__(message)
        self.http_status, self.code, self.message = http_status, code, message


class PortalRepository(Protocol):
    def billing_ready(self, schema: str) -> bool: ...
    def stores(self, schema: str) -> list[dict]: ...
    def orders(self, schema: str, store: str | None, status: str | None) -> list[dict]: ...
    def order(self, schema: str, code: str) -> dict | None: ...
    def apply(self, schema: str, code: str, act: PortalAction) -> dict: ...


# ---------------------------------------------------------------------------
# PostgreSQL implementation
# ---------------------------------------------------------------------------

STORE_EXPR = "COALESCE(h.ASSIGNED_STORE, h.ST_CD)"


def store_master_sql(table: str) -> str:
    """One row per store code (the master has a few duplicate codes)."""
    return (f"(SELECT ST_CD AS WERKS, MAX(ST_FULL_NM) AS NAME1, MAX(STATE) AS ORT01 "
            f"FROM {table} GROUP BY ST_CD)")


class PgPortalRepository:
    def __init__(self, pool, store_master: str = "dbo.STORE_PLANT_MASTER"):
        self._pool = pool
        self._stores = store_master_sql(store_master)
        self._ready: dict[str, tuple[float, bool]] = {}

    @staticmethod
    def _t(schema, table):
        return f"{schema_of(schema)}.{table}"  # schema = target "database.schema"; unquoted -> lower case

    def _query(self, target, sql, params=None) -> list[dict]:
        with self._pool.connection(target) as conn:
            return dict_rows(run(conn.cursor(), sql, params))

    def billing_ready(self, schema):
        """True once the MPOS bill columns and ORDER_STATUS_LOG exist (checked every 60 s)."""
        import time

        hit = self._ready.get(schema)
        if hit and time.monotonic() - hit[0] < 60:
            return hit[1]
        rows = self._query(schema, 
            """SELECT COUNT(*) AS N FROM information_schema.columns
                WHERE table_schema = lower(%(s)s) AND (
                      (table_name = 'order_head' AND column_name = 'mpos_bill_no')
                   OR (table_name = 'order_status_log' AND column_name = 'log_id'))""",
            {"s": schema_of(schema)},
        )
        ready = rows[0]["N"] == 2
        self._ready[schema] = (time.monotonic(), ready)
        return ready

    def stores(self, schema):
        return self._query(schema, 
            f"""SELECT {STORE_EXPR} AS STORE_CODE, MAX(w.NAME1) AS STORE_NAME, MAX(w.ORT01) AS STORE_CITY,
                       COUNT(*) AS ORDERS,
                       SUM(CASE WHEN h.ORDER_STATUS = 'NEW' THEN 1 ELSE 0 END) AS NEW_ORDERS
                FROM {self._t(schema, 'ORDER_HEAD')} h
                LEFT JOIN {self._stores} w ON w.WERKS = {STORE_EXPR}
                GROUP BY {STORE_EXPR} ORDER BY STORE_CODE"""
        )

    def orders(self, schema, store, status):
        where, params = [], {}
        if store:
            where.append(f"{STORE_EXPR} = %(store)s")
            params["store"] = store
        if status:
            where.append("h.ORDER_STATUS = %(status)s")
            params["status"] = status
        cond = ("WHERE " + " AND ".join(where)) if where else ""
        return self._query(schema, 
            f"""SELECT h.SALES_ORDER_CODE, h.DISPLAY_ORDER_CODE, h.VENDOR_NAME, {STORE_EXPR} AS STORE_CODE,
                       h.DISPLAY_ORDER_DATE, h.DISPLAY_ORDER_TIME, h.CUSTOMER_NAME, h.IS_COD,
                       h.PAYMENT_INSTRUMENT, h.ORDER_STATUS, h.CREATED_AT, h.UPDATED_AT,
                       {"h.MPOS_BILL_NO" if self.billing_ready(schema) else "NULL"} AS MPOS_BILL_NO,
                       a.SHIP_TO_CITY, a.SHIP_TO_PINCODE,
                       i.LINES, i.ORDER_VALUE
                FROM {self._t(schema, 'ORDER_HEAD')} h
                LEFT JOIN {self._t(schema, 'ORDER_ADDRESS')} a ON a.SALES_ORDER_CODE = h.SALES_ORDER_CODE
                LEFT JOIN (SELECT SALES_ORDER_CODE, COUNT(*) AS LINES,
                                  SUM(COALESCE(SALE_VALUE,0) + COALESCE(CGST_VALUE,0)
                                      + COALESCE(SGST_VALUE,0) + COALESCE(IGST_VALUE,0)) AS ORDER_VALUE
                           FROM {self._t(schema, 'ORDER_ITEM')} GROUP BY SALES_ORDER_CODE) i
                       ON i.SALES_ORDER_CODE = h.SALES_ORDER_CODE
                {cond}
                ORDER BY h.CREATED_AT DESC
                LIMIT 500""",
            params,
        )

    def order(self, schema, code):
        p = {"c": code}
        head = self._query(schema, 
            f"""SELECT h.*, {STORE_EXPR} AS STORE_CODE, w.NAME1 AS STORE_NAME
                FROM {self._t(schema, 'ORDER_HEAD')} h
                LEFT JOIN {self._stores} w ON w.WERKS = {STORE_EXPR}
                WHERE h.SALES_ORDER_CODE = %(c)s""", p)
        if not head:
            return None
        items = self._query(schema, 
            f"SELECT * FROM {self._t(schema, 'ORDER_ITEM')} WHERE SALES_ORDER_CODE = %(c)s ORDER BY ITEM_NO", p)
        addr = self._query(schema, 
            f"SELECT * FROM {self._t(schema, 'ORDER_ADDRESS')} WHERE SALES_ORDER_CODE = %(c)s", p)
        ready = self.billing_ready(schema)
        history = self._query(schema, 
            f"""SELECT FROM_STATUS, TO_STATUS, REMARKS, CHANGED_BY, CHANGED_AT, ST_CD
                FROM {self._t(schema, 'ORDER_STATUS_LOG')} WHERE SALES_ORDER_CODE = %(c)s
                ORDER BY CHANGED_AT, LOG_ID""", p) if ready else []
        raw = self._query(schema, 
            f"""SELECT LOAD_ID, PROCESS_STATUS, ERROR_MESSAGE, RECEIVED_AT
                FROM {self._t(schema, 'ORDER_RAW')} WHERE SALES_ORDER_CODE = %(c)s
                ORDER BY RECEIVED_AT DESC LIMIT 20""", p)
        return {"head": head[0], "items": items, "address": addr[0] if addr else None,
                "history": history, "received": raw, "billing_ready": ready}

    def apply(self, schema, code, act):
        head_t = self._t(schema, "ORDER_HEAD")
        log_t = self._t(schema, "ORDER_STATUS_LOG")
        allowed_from, to_status = TRANSITIONS[act.action]
        if not self.billing_ready(schema):
            raise PortalError(409, "BILLING_NOT_SET_UP",
                              "store actions need the database migrations: python -m tools.db_migrate")

        with self._pool.transaction(schema) as cur:
            row = run(
                cur,
                f"SELECT ORDER_STATUS, COALESCE(ASSIGNED_STORE, ST_CD) FROM {head_t} "
                "WHERE SALES_ORDER_CODE = %(c)s FOR UPDATE",
                {"c": code},
            ).fetchone()
            if row is None:
                raise PortalError(404, "NOT_FOUND", f"order {code} not found")
            current, store = row
            if current not in allowed_from:
                raise PortalError(
                    409, "WRONG_STATUS",
                    f"order is {current}; {act.action.lower()} needs {' or '.join(allowed_from)}",
                )

            params = {"c": code, "cur": current, "to": to_status, "r": act.remarks}
            sets = [
                "ORDER_STATUS = %(to)s",
                f"STATUS_UPDATED_AT = {NOW}",
                f"UPDATED_AT = {NOW}",
                "STORE_REMARKS = COALESCE(%(r)s, STORE_REMARKS)",
            ]
            if act.action == "ACCEPT":
                sets.append("ASSIGNED_STORE = COALESCE(ASSIGNED_STORE, ST_CD)")
            elif act.action == "BILL":
                other = run(
                    cur,
                    f"SELECT SALES_ORDER_CODE FROM {head_t} WHERE MPOS_BILL_NO = %(b)s "
                    "AND COALESCE(ASSIGNED_STORE, ST_CD) = %(s)s AND SALES_ORDER_CODE <> %(c)s LIMIT 1",
                    {"b": act.bill_no, "s": store, "c": code},
                ).fetchone()
                if other:
                    raise PortalError(409, "BILL_NO_USED",
                                      f"bill {act.bill_no} is already used for order {other[0]}")
                sets += [
                    "MPOS_BILL_NO = %(bn)s", "MPOS_BILL_DATE = CAST(%(bd)s AS DATE)",
                    "MPOS_BILL_AMOUNT = CAST(%(ba)s AS DECIMAL(12,2))",
                    "BILLED_BY = %(staff)s", f"BILLED_AT = {NOW}",
                ]
                params.update(bn=act.bill_no, bd=act.bill_date, ba=act.bill_amount, staff=act.staff)
            elif act.action == "DELIVER":
                sets.append(f"DELIVERED_AT = {NOW}")

            run(cur,
                f"UPDATE {head_t} SET {', '.join(sets)} "
                "WHERE SALES_ORDER_CODE = %(c)s AND ORDER_STATUS = %(cur)s",
                params)
            if cur.rowcount != 1:
                raise PortalError(409, "CHANGED_MEANWHILE",
                                  "someone else changed this order just now; reload and try again")

            note = act.remarks
            if act.action == "BILL":
                note = f"MPOS bill {act.bill_no}, Rs {act.bill_amount}" + (f" - {act.remarks}" if act.remarks else "")
            run(cur,
                f"INSERT INTO {log_t} (SALES_ORDER_CODE, ST_CD, FROM_STATUS, TO_STATUS, REMARKS, CHANGED_BY) "
                "VALUES (%(c)s, %(s)s, %(f)s, %(t)s, %(r)s, %(by)s)",
                {"c": code, "s": store, "f": current, "t": to_status, "r": note, "by": act.staff})
            return {"sales_order_code": code, "from_status": current, "status": to_status}


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

def build_router(get_repo, get_settings, error_cls, get_order_repo, ingest) -> APIRouter:
    """get_order_repo / ingest: the vendor order intake, reused by the
    portal's 'new order' form so test orders take exactly the same path."""
    router = APIRouter(tags=["store portal (dummy)"])

    def vendors_for(env: str, cfg) -> list[str]:
        found = sorted({v for v, e in cfg.vendor_keys.values() if e == env.lower()})
        return found or ["GH", "UT"]

    def schema_for(env: str, cfg) -> str:
        env = env.lower()
        if env not in cfg.portal_envs or env not in cfg.env_schemas:
            raise error_cls(400, "UNKNOWN_ENV", f"portal is only open for: {', '.join(sorted(cfg.portal_envs))}")
        return cfg.env_schemas[env]

    async def call(fn, *args):
        try:
            return await run_in_threadpool(fn, *args)
        except PortalError as e:
            raise error_cls(e.http_status, e.code, e.message)
        except error_cls:
            raise
        except Exception as e:
            log.exception("portal database call failed")
            text = str(e)
            if isinstance(e, (psycopg.errors.UndefinedTable, psycopg.errors.UndefinedColumn,
                              psycopg.errors.InvalidSchemaName)):
                raise error_cls(500, "RUN_SQL_SETUP", "tables missing: run python -m tools.db_migrate")
            raise error_cls(503, "DB_UNAVAILABLE", "database problem, please retry")

    @router.get("/portal", include_in_schema=False)
    def page():
        return FileResponse(PAGE, media_type="text/html")

    @router.get("/portal/api/info")
    async def info(env: str = Query("dev"), repo=Depends(get_repo), cfg=Depends(get_settings)):
        schema = schema_for(env, cfg)
        ready = await call(repo.billing_ready, schema)
        envs = [{"env": e, "schema": cfg.env_schemas[e]} for e in sorted(cfg.portal_envs) if e in cfg.env_schemas]
        return {"env": env.lower(), "schema": schema, "vendors": vendors_for(env, cfg), "billing_ready": ready,
                "envs": envs}

    @router.post("/portal/api/orders")
    async def create_order(request: Request, env: str = Query("dev"), vendor: str = Query(...),
                           order_repo=Depends(get_order_repo), cfg=Depends(get_settings)):
        """Acts as the client: the JSON goes through the same code as
        POST /ECOMM_ORDER_POST_{vendor}, into the same tables."""
        schema = schema_for(env, cfg)
        vendor = vendor.upper()
        if vendor not in vendors_for(env, cfg):
            raise error_cls(400, "UNKNOWN_VENDOR", f"vendor must be one of {', '.join(vendors_for(env, cfg))}")
        body = await request.body()
        if len(body) > cfg.max_body_bytes:
            raise error_cls(413, "TOO_LARGE", f"body is larger than {cfg.max_body_bytes} bytes")
        return await ingest(vendor, env.lower(), schema, body.decode("utf-8", errors="replace"), order_repo)

    @router.get("/portal/api/stores")
    async def stores(env: str = Query("dev"), repo=Depends(get_repo), cfg=Depends(get_settings)):
        return await call(repo.stores, schema_for(env, cfg))

    @router.get("/portal/api/orders")
    async def orders(env: str = Query("dev"), store: str | None = None, status: str | None = None,
                     repo=Depends(get_repo), cfg=Depends(get_settings)):
        if status and status.upper() not in STATUSES:
            raise error_cls(400, "BAD_STATUS", f"status must be one of {', '.join(STATUSES)}")
        return await call(repo.orders, schema_for(env, cfg), store or None, status.upper() if status else None)

    @router.get("/portal/api/orders/{code}")
    async def order(code: str, env: str = Query("dev"), repo=Depends(get_repo), cfg=Depends(get_settings)):
        found = await call(repo.order, schema_for(env, cfg), code)
        if found is None:
            raise error_cls(404, "NOT_FOUND", f"order {code} not found")
        return found

    @router.post("/portal/api/orders/{code}/action")
    async def action(code: str, act: PortalAction, env: str = Query("dev"),
                     repo=Depends(get_repo), cfg=Depends(get_settings)):
        result = await call(repo.apply, schema_for(env, cfg), code, act)
        log.info("portal %s %s -> %s by %s", code, result["from_status"], result["status"], act.staff)
        return {"status": "SUCCESS", **result}

    return router
