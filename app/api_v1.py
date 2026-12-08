"""REST API v1 over the order tables (ORDER_RAW / HEAD / ITEM / ADDRESS / STATUS_LOG).

Every call needs the vendor's X-API-Key. The key decides both the vendor
(UT / GH) and the tables (dev -> dbo, test -> ECOM_TEST), so there is no
?env= here, and a vendor only ever sees its own orders. An order of the
other vendor answers 404, the same as an order that doesn't exist.

    GET  /api/v1/me                          who the key belongs to
    POST /api/v1/orders                      send an order (same JSON as ECOMM_ORDER_POST_*)
    GET  /api/v1/orders                      list orders (filters + paging)
    GET  /api/v1/orders/{code}               one order: head, items, address, status log
    GET  /api/v1/orders/{code}/items
    GET  /api/v1/orders/{code}/address
    GET  /api/v1/orders/{code}/status-log
    GET  /api/v1/orders/{code}/loads         every time the order was received (ORDER_RAW)
    GET  /api/v1/loads                       received payloads, e.g. ?status=REJECTED
    GET  /api/v1/loads/{load_id}             one payload with its full JSON
"""
from __future__ import annotations

import hmac
from datetime import date
from typing import Literal, Protocol

from fastapi import APIRouter, Depends, Header, Path, Query, Request
from fastapi.concurrency import run_in_threadpool

from app.db import dict_rows, run, schema_of

ORDER_STATUSES = ("NEW", "ACCEPTED", "BILLED", "DELIVERED", "REJECTED")
LOAD_STATUSES = ("RECEIVED", "LOADED", "REJECTED", "FAILED")


class ReadRepository(Protocol):
    def list_orders(self, schema: str, vendor: str, status: str | None, store: str | None,
                    date_from: date | None, date_to: date | None, limit: int, offset: int) -> tuple[list[dict], int]: ...
    def head(self, schema: str, vendor: str, code: str) -> dict | None: ...
    def items(self, schema: str, code: str) -> list[dict]: ...
    def address(self, schema: str, code: str) -> dict | None: ...
    def status_log(self, schema: str, code: str) -> list[dict]: ...
    def loads(self, schema: str, vendor: str, code: str | None, status: str | None,
              limit: int, offset: int) -> tuple[list[dict], int]: ...
    def load(self, schema: str, vendor: str, load_id: str) -> dict | None: ...


# ---------------------------------------------------------------------------
# PostgreSQL implementation
# ---------------------------------------------------------------------------

STORE = "COALESCE(h.ASSIGNED_STORE, h.ST_CD)"
ORDER_SUMMARY = f"""h.SALES_ORDER_CODE, h.DISPLAY_ORDER_CODE, h.VENDOR_NAME, {STORE} AS STORE_CODE,
    h.DISPLAY_ORDER_DATE, h.DISPLAY_ORDER_TIME, h.CUSTOMER_NAME, h.PAYMENT_INSTRUMENT, h.IS_COD,
    h.ORDER_STATUS, h.STATUS_UPDATED_AT, h.MPOS_BILL_NO, h.CREATED_AT, h.UPDATED_AT,
    i.LINES, i.ORDER_VALUE"""
LOAD_COLS = "LOAD_ID, SALES_ORDER_CODE, VENDOR_NAME, RECEIVED_AT, PROCESS_STATUS, ERROR_MESSAGE"


class PgReadRepository:
    def __init__(self, pool):
        self._pool = pool

    @staticmethod
    def _t(schema, table):
        return f"{schema_of(schema)}.{table}"  # schema = target "database.schema"; unquoted -> lower case

    def _rows(self, target, sql, params=None) -> list[dict]:
        with self._pool.connection(target) as conn:
            return dict_rows(run(conn.cursor(), sql, params))

    def list_orders(self, schema, vendor, status, store, date_from, date_to, limit, offset):
        where, p = ["h.VENDOR_NAME = %(v)s"], {"v": vendor, "lim": limit, "off": offset}
        if status:
            where.append("h.ORDER_STATUS = %(st)s"); p["st"] = status
        if store:
            where.append(f"{STORE} = %(store)s"); p["store"] = store
        if date_from:
            where.append("h.DISPLAY_ORDER_DATE >= %(df)s"); p["df"] = date_from
        if date_to:
            where.append("h.DISPLAY_ORDER_DATE <= %(dt)s"); p["dt"] = date_to
        cond = " AND ".join(where)
        rows = self._rows(schema, 
            f"""SELECT {ORDER_SUMMARY}, COUNT(*) OVER () AS TOTAL_ROWS
                FROM {self._t(schema, 'ORDER_HEAD')} h
                LEFT JOIN (SELECT SALES_ORDER_CODE, COUNT(*) AS LINES,
                                  SUM(COALESCE(SALE_VALUE,0) + COALESCE(CGST_VALUE,0)
                                      + COALESCE(SGST_VALUE,0) + COALESCE(IGST_VALUE,0)) AS ORDER_VALUE
                           FROM {self._t(schema, 'ORDER_ITEM')} GROUP BY SALES_ORDER_CODE) i
                       ON i.SALES_ORDER_CODE = h.SALES_ORDER_CODE
                WHERE {cond}
                ORDER BY h.CREATED_AT DESC, h.SALES_ORDER_CODE
                LIMIT %(lim)s OFFSET %(off)s""", p)
        total = rows[0].pop("TOTAL_ROWS") if rows else self._count(schema, cond, p)
        for r in rows[1:]:
            r.pop("TOTAL_ROWS", None)
        return rows, total

    def _count(self, schema, cond, p):
        # page past the end: still report how many there are
        return self._rows(schema, f"SELECT COUNT(*) AS N FROM {self._t(schema, 'ORDER_HEAD')} h WHERE {cond}", p)[0]["N"]

    def head(self, schema, vendor, code):
        rows = self._rows(schema, 
            f"SELECT h.*, {STORE} AS STORE_CODE FROM {self._t(schema, 'ORDER_HEAD')} h "
            "WHERE h.SALES_ORDER_CODE = %(c)s AND h.VENDOR_NAME = %(v)s", {"c": code, "v": vendor})
        return rows[0] if rows else None

    def items(self, schema, code):
        return self._rows(schema, f"SELECT * FROM {self._t(schema, 'ORDER_ITEM')} WHERE SALES_ORDER_CODE = %(c)s "
                          "ORDER BY ITEM_NO", {"c": code})

    def address(self, schema, code):
        rows = self._rows(schema, f"SELECT * FROM {self._t(schema, 'ORDER_ADDRESS')} WHERE SALES_ORDER_CODE = %(c)s",
                          {"c": code})
        return rows[0] if rows else None

    def status_log(self, schema, code):
        return self._rows(schema, f"SELECT * FROM {self._t(schema, 'ORDER_STATUS_LOG')} WHERE SALES_ORDER_CODE = %(c)s "
                          "ORDER BY CHANGED_AT, LOG_ID", {"c": code})

    def loads(self, schema, vendor, code, status, limit, offset):
        where, p = ["VENDOR_NAME = %(v)s"], {"v": vendor, "lim": limit, "off": offset}
        if code:
            where.append("SALES_ORDER_CODE = %(c)s"); p["c"] = code
        if status:
            where.append("PROCESS_STATUS = %(st)s"); p["st"] = status
        cond = " AND ".join(where)
        rows = self._rows(schema, 
            f"""SELECT {LOAD_COLS}, COUNT(*) OVER () AS TOTAL_ROWS FROM {self._t(schema, 'ORDER_RAW')}
                WHERE {cond} ORDER BY RECEIVED_AT DESC, LOAD_ID
                LIMIT %(lim)s OFFSET %(off)s""", p)
        if rows:
            total = rows[0]["TOTAL_ROWS"]
        else:
            total = self._rows(schema, f"SELECT COUNT(*) AS N FROM {self._t(schema, 'ORDER_RAW')} WHERE {cond}", p)[0]["N"]
        for r in rows:
            r.pop("TOTAL_ROWS", None)
        return rows, total

    def load(self, schema, vendor, load_id):
        rows = self._rows(schema, f"SELECT {LOAD_COLS}, PAYLOAD FROM {self._t(schema, 'ORDER_RAW')} "
                          "WHERE LOAD_ID = %(l)s AND VENDOR_NAME = %(v)s", {"l": load_id, "v": vendor})
        return rows[0] if rows else None


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

def key_owner(api_key: str | None, cfg) -> tuple[str, str] | None:
    """(vendor, env) the key belongs to, or None."""
    if not api_key:
        return None
    match = None
    for key, owner in cfg.vendor_keys.items():
        if hmac.compare_digest(key.encode(), api_key.encode()):
            match = owner
    return match


def build_router(get_read_repo, get_settings, error_cls, get_order_repo, ingest) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["api v1"])

    class Caller:
        def __init__(self, vendor: str, env: str, schema: str):
            self.vendor, self.env, self.schema = vendor, env, schema

    def caller(x_api_key: str | None = Header(default=None, alias="X-API-Key"), cfg=Depends(get_settings)) -> Caller:
        if not x_api_key:
            raise error_cls(401, "UNAUTHORIZED", "missing X-API-Key header")
        owner = key_owner(x_api_key, cfg)
        if owner is None:
            raise error_cls(401, "UNAUTHORIZED", "API key is not valid")
        vendor, env = owner
        schema = cfg.env_schemas.get(env)
        if schema is None:
            raise error_cls(403, "ENV_CLOSED", f"env '{env}' of this key is not switched on")
        return Caller(vendor, env, schema)

    async def call(fn, *args):
        try:
            return await run_in_threadpool(fn, *args)
        except error_cls:
            raise
        except Exception:
            import logging
            logging.getLogger("v2dispatch.api_v1").exception("api v1 database call failed")
            raise error_cls(503, "DB_UNAVAILABLE", "database problem, please retry")

    async def own_order(repo, who: Caller, code: str) -> dict:
        head = await call(repo.head, who.schema, who.vendor, code)
        if head is None:
            raise error_cls(404, "NOT_FOUND", f"order {code} not found")
        return head

    Code = Path(..., min_length=1, max_length=50, description="SALES_ORDER_CODE")

    @router.get("/me", summary="Who this API key belongs to")
    def me(who: Caller = Depends(caller)):
        return {"vendor": who.vendor, "env": who.env, "schema": who.schema}

    @router.post("/orders", status_code=201, summary="Send one order (vendor and tables come from the key)",
                 openapi_extra={"requestBody": {"required": True, "content": {"application/json": {
                     "schema": {"type": "object", "description": "Same body as POST /ECOMM_ORDER_POST_{vendor}: "
                                "ET_HEAD, ET_ADD, ET_ITEM"}}}}})
    async def create_order(request: Request, who: Caller = Depends(caller),
                           order_repo=Depends(get_order_repo), cfg=Depends(get_settings)):
        body = await request.body()
        if len(body) > cfg.max_body_bytes:
            raise error_cls(413, "TOO_LARGE", f"body is larger than {cfg.max_body_bytes} bytes")
        return await ingest(who.vendor, who.env, who.schema, body.decode("utf-8", errors="replace"), order_repo)

    @router.get("/orders", summary="List your orders, newest first")
    async def list_orders(
        who: Caller = Depends(caller), repo=Depends(get_read_repo),
        status: Literal["NEW", "ACCEPTED", "BILLED", "DELIVERED", "REJECTED"] | None = None,
        store: str | None = Query(None, max_length=10, description="assigned store, else ST_CD"),
        date_from: date | None = Query(None, description="DISPLAY_ORDER_DATE from (YYYY-MM-DD)"),
        date_to: date | None = Query(None, description="DISPLAY_ORDER_DATE to (YYYY-MM-DD)"),
        limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
    ):
        rows, total = await call(repo.list_orders, who.schema, who.vendor, status, store,
                                 date_from, date_to, limit, offset)
        return {"total": total, "limit": limit, "offset": offset, "orders": rows}

    @router.get("/orders/{code}", summary="One order with items, address and status history")
    async def get_order(code: str = Code, who: Caller = Depends(caller), repo=Depends(get_read_repo)):
        head = await own_order(repo, who, code)
        return {
            "head": head,
            "items": await call(repo.items, who.schema, code),
            "address": await call(repo.address, who.schema, code),
            "status_log": await call(repo.status_log, who.schema, code),
        }

    @router.get("/orders/{code}/items", summary="Order lines (ORDER_ITEM)")
    async def get_items(code: str = Code, who: Caller = Depends(caller), repo=Depends(get_read_repo)):
        await own_order(repo, who, code)
        return await call(repo.items, who.schema, code)

    @router.get("/orders/{code}/address", summary="Bill-to / ship-to (ORDER_ADDRESS)")
    async def get_address(code: str = Code, who: Caller = Depends(caller), repo=Depends(get_read_repo)):
        await own_order(repo, who, code)
        addr = await call(repo.address, who.schema, code)
        if addr is None:
            raise error_cls(404, "NOT_FOUND", f"order {code} was sent without ET_ADD")
        return addr

    @router.get("/orders/{code}/status-log", summary="Store status changes (ORDER_STATUS_LOG)")
    async def get_status_log(code: str = Code, who: Caller = Depends(caller), repo=Depends(get_read_repo)):
        await own_order(repo, who, code)
        return await call(repo.status_log, who.schema, code)

    @router.get("/orders/{code}/loads", summary="Every time this order was received (ORDER_RAW)")
    async def get_order_loads(code: str = Code, who: Caller = Depends(caller), repo=Depends(get_read_repo),
                              limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
        rows, total = await call(repo.loads, who.schema, who.vendor, code, None, limit, offset)
        if total == 0:
            raise error_cls(404, "NOT_FOUND", f"order {code} not found")
        return {"total": total, "limit": limit, "offset": offset, "loads": rows}

    @router.get("/loads", summary="Received payloads (ORDER_RAW), e.g. ?status=REJECTED")
    async def list_loads(
        who: Caller = Depends(caller), repo=Depends(get_read_repo),
        status: Literal["RECEIVED", "LOADED", "REJECTED", "FAILED"] | None = None,
        limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
    ):
        rows, total = await call(repo.loads, who.schema, who.vendor, None, status, limit, offset)
        return {"total": total, "limit": limit, "offset": offset, "loads": rows}

    @router.get("/loads/{load_id}", summary="One received payload with its full JSON")
    async def get_load(load_id: str = Path(..., min_length=1, max_length=36),
                       who: Caller = Depends(caller), repo=Depends(get_read_repo)):
        row = await call(repo.load, who.schema, who.vendor, load_id)
        if row is None:
            raise error_cls(404, "NOT_FOUND", f"load {load_id} not found")
        return row

    return router
