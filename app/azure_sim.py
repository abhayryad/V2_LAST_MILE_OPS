"""Simulator backend for your own order API (e.g. the one on Azure).

That API only inserts the JSON into ORDER_RAW. The simulator therefore:

    POST /sim/azure/send      sends the JSON to AZURE_ORDER_URL (from this server,
                              so the browser has no CORS problem) and then finds
                              the ORDER_RAW row it wrote
    POST /sim/azure/process   distributes that row (process_order_raw below),
                              like the old SQL Agent job did, and reads back
                              ORDER_HEAD / ORDER_ITEM / ORDER_ADDRESS
    GET  /sim/azure/info      whether AZURE_ORDER_URL is set (the URL itself is not shown)

Only the URL from .env is ever called, never one sent by the browser.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import time
from decimal import Decimal

import httpx
from fastapi import APIRouter, Depends, Query, Request
from fastapi.concurrency import run_in_threadpool

from pydantic import ValidationError

from app.db import dict_rows, run, schema_of
from app.models import VendorOrder
from app.repository import OrderConflict, PgRepository


def guard(get_settings, error_cls):
    """The simulator can write orders without a key, so it only answers this
    computer, or also the office network (private IPs) when SIM_SHARE_LAN=yes."""
    def check(request: Request, cfg=Depends(get_settings)):
        host = request.client.host if request.client else ""
        if host in ("127.0.0.1", "::1", "localhost", "testclient"):
            return
        try:
            private = ipaddress.ip_address(host).is_private
        except ValueError:
            private = False
        if not (cfg.sim_share_lan and private):
            raise error_cls(403, "LOCAL_ONLY", "the simulator is not shared on the network (SIM_SHARE_LAN)")
    return check

RAW_COLS = "LOAD_ID, SALES_ORDER_CODE, VENDOR_NAME, RECEIVED_AT, PROCESS_STATUS, ERROR_MESSAGE, PAYLOAD"
# The Azure insert may not fill SALES_ORDER_CODE, so also match on the JSON.
# CASE (not AND) so ::jsonb is only tried on text that is valid JSON.
CODE_MATCH = """(SALES_ORDER_CODE = %(c)s OR
                 CASE WHEN PAYLOAD IS JSON OBJECT
                      THEN COALESCE(PAYLOAD::jsonb #>> '{ET_HEAD,SALES_ORDER_CODE}',
                                    PAYLOAD::jsonb #>> '{ET_HEAD,0,SALES_ORDER_CODE}') END = %(c)s)"""


def _order_code(text: str) -> str | None:
    try:
        head = json.loads(text).get("ET_HEAD")
        if isinstance(head, list):
            head = head[0] if head else None
        code = head.get("SALES_ORDER_CODE") if isinstance(head, dict) else None
        return str(code).strip() or None if code is not None else None
    except Exception:
        return None


def process_order_raw(repo, schema: str, load_id: str) -> dict:
    """Python version of the old SQL Server procedure usp_PROCESS_ORDER_RAW:
    validate one stored ORDER_RAW payload, write it to the order tables and
    mark the row LOADED / REJECTED / FAILED. Returns the same result fields
    (STATUS, HTTP_STATUS, ACTION, ERROR_CODE, MESSAGE, SALES_ORDER_CODE,
    VENDOR, ITEMS, LOAD_ID, ERRORS)."""
    raw = repo.get_raw(schema, load_id)
    if raw is None:
        raise LookupError(f"LOAD_ID {load_id} not found in {schema_of(schema)}.ORDER_RAW")
    vendor, text = raw["VENDOR_NAME"], raw["PAYLOAD"] or ""
    res = {"STATUS": "ERROR", "HTTP_STATUS": None, "ACTION": None, "ERROR_CODE": None, "MESSAGE": None,
           "SALES_ORDER_CODE": _order_code(text), "VENDOR": vendor, "ITEMS": None, "LOAD_ID": load_id, "ERRORS": None}

    def reject(http, code, msg, errors=None):
        res.update(HTTP_STATUS=http, ERROR_CODE=code, MESSAGE=msg,
                   ERRORS=json.dumps(errors) if errors else None)
        repo.mark_raw(schema, load_id, "REJECTED", res["ERRORS"] or msg)
        return res

    try:
        data = json.loads(text, parse_float=Decimal)
    except ValueError:
        return reject(400, "INVALID_JSON", "body is not valid JSON")
    if not isinstance(data, dict):
        return reject(400, "INVALID_JSON", "body must be a JSON object")
    try:
        order = VendorOrder.model_validate(data)
    except ValidationError as e:
        errors = [{"field": ".".join(str(p) for p in err["loc"]), "message": err["msg"]} for err in e.errors()]
        return reject(422, "VALIDATION_FAILED", "order has invalid or missing fields", errors)

    res["SALES_ORDER_CODE"] = order.ET_HEAD.SALES_ORDER_CODE
    try:
        action = repo.upsert_order(schema, order, vendor, load_id)
    except OrderConflict as c:
        return reject(409, c.code, c.message)
    except Exception as e:
        repo.mark_raw(schema, load_id, "FAILED", f"database error: {e}"[:2000])
        res.update(HTTP_STATUS=503, ERROR_CODE="DB_UNAVAILABLE", MESSAGE="order not saved, please retry")
        return res
    repo.mark_raw(schema, load_id, "LOADED", None)
    res.update(STATUS="SUCCESS", HTTP_STATUS=201 if action == "CREATED" else 200, ACTION=action,
               ITEMS=len(order.ET_ITEM))
    return res

def build_router(get_pool, get_settings, error_cls) -> APIRouter:
    router = APIRouter(prefix="/sim/azure", include_in_schema=False,
                       dependencies=[Depends(guard(get_settings, error_cls))])

    def schema_for(env: str, cfg) -> str:
        schema = cfg.env_schemas.get(env.lower())
        if schema is None:
            raise error_cls(400, "UNKNOWN_ENV", f"env must be one of: {', '.join(sorted(cfg.env_schemas))}")
        return schema

    def rows(pool, target, sql, params=None):
        with pool.connection(target) as conn:
            return dict_rows(run(conn.cursor(), sql, params))

    def match(code, vendor):
        # no order code (e.g. broken JSON): fall back to the vendor's newest rows
        return (CODE_MATCH, {"c": code}) if code else ("VENDOR_NAME = %(v)s", {"v": vendor})

    def raw_ids(pool, schema, code, vendor):
        cond, p = match(code, vendor)
        return {r["LOAD_ID"] for r in rows(
            pool, schema, f"SELECT LOAD_ID FROM {schema_of(schema)}.ORDER_RAW WHERE {cond} ORDER BY RECEIVED_AT DESC LIMIT 200", p)}

    def newest_raw(pool, schema, code, load_id=None, vendor=None):
        if load_id:
            got = rows(pool, schema, f"SELECT {RAW_COLS} FROM {schema_of(schema)}.ORDER_RAW WHERE LOAD_ID = %(l)s", {"l": load_id})
        else:
            cond, p = match(code, vendor)
            got = rows(pool, schema, f"SELECT {RAW_COLS} FROM {schema_of(schema)}.ORDER_RAW WHERE {cond} "
                             "ORDER BY RECEIVED_AT DESC LIMIT 1", p)
        return got[0] if got else None

    async def db(fn, *args):
        try:
            return await run_in_threadpool(fn, *args)
        except error_cls:
            raise
        except Exception as e:
            raise error_cls(503, "DB_UNAVAILABLE", f"database error: {str(e)[:300]}")

    @router.get("/info")
    def info(cfg=Depends(get_settings)):
        return {"configured": bool(cfg.azure_order_url), "key_header": cfg.azure_key_header if cfg.azure_api_key else None,
                "envs": sorted(cfg.env_schemas)}

    @router.post("/send")
    async def send(request: Request, vendor: str = Query(..., pattern=r"^[A-Za-z]{1,10}$"),
                   env: str = Query(...), cfg=Depends(get_settings), pool=Depends(get_pool)):
        if not cfg.azure_order_url:
            raise error_cls(400, "AZURE_NOT_SET", "set AZURE_ORDER_URL in .env and restart the API")
        vendor, env = vendor.upper(), env.lower()
        schema = schema_for(env, cfg)
        text = (await request.body()).decode("utf-8", errors="replace")
        code = _order_code(text)

        before = await db(raw_ids, pool, schema, code, vendor)

        url = cfg.azure_order_url.replace("{vendor}", vendor).replace("{env}", env)
        headers = {"Content-Type": "application/json"}
        if cfg.azure_api_key:
            headers[cfg.azure_key_header] = cfg.azure_api_key
        t0 = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                res = await client.post(url, content=text.encode("utf-8"), headers=headers)
        except httpx.HTTPError as e:
            raise error_cls(502, "AZURE_UNREACHABLE", f"could not reach your API: {type(e).__name__}: {str(e)[:200]}")
        ms = round((time.perf_counter() - t0) * 1000)
        try:
            reply = res.json()
        except ValueError:
            reply = res.text[:5000]

        # find the ORDER_RAW row your API wrote (give it a few seconds)
        raw = None
        load_id = (reply.get("load_id") or reply.get("LOAD_ID")) if isinstance(reply, dict) else None
        for _ in range(10):
            if load_id:
                raw = await db(newest_raw, pool, schema, code, load_id)
            else:
                cand = await db(newest_raw, pool, schema, code, None, vendor)
                raw = cand if cand and cand["LOAD_ID"] not in before else None
            if raw:
                break
            await asyncio.sleep(0.5)

        return {"http_status": res.status_code, "ms": ms, "reply": reply, "sales_order_code": code,
                "schema": schema, "raw": raw, "raw_found": raw is not None}

    @router.post("/process")
    async def process(load_id: str = Query(..., min_length=1, max_length=36), env: str = Query(...),
                      cfg=Depends(get_settings), pool=Depends(get_pool)):
        schema = schema_for(env, cfg)

        def work():
            raw = newest_raw(pool, schema, None, load_id)
            if raw is None:
                raise error_cls(404, "NOT_FOUND", "LOAD_ID not in ORDER_RAW")
            result, ran = None, False
            if raw["PROCESS_STATUS"] == "RECEIVED":
                result, ran = process_order_raw(PgRepository(pool), schema, load_id), True
                raw = newest_raw(pool, schema, None, load_id)
            code = (result or {}).get("SALES_ORDER_CODE") or raw["SALES_ORDER_CODE"] or _order_code(raw["PAYLOAD"] or "")
            head = items = address = None
            if code:
                h = rows(pool, schema, f"SELECT * FROM {schema_of(schema)}.ORDER_HEAD WHERE SALES_ORDER_CODE = %(c)s", {"c": code})
                head = h[0] if h else None
                items = rows(pool, schema, f"SELECT * FROM {schema_of(schema)}.ORDER_ITEM WHERE SALES_ORDER_CODE = %(c)s "
                                   "ORDER BY ITEM_NO", {"c": code})
                a = rows(pool, schema, f"SELECT * FROM {schema_of(schema)}.ORDER_ADDRESS WHERE SALES_ORDER_CODE = %(c)s", {"c": code})
                address = a[0] if a else None
            return {"ran_procedure": ran, "result": result, "raw": raw, "sales_order_code": code,
                    "head": head, "items": items, "address": address}

        return await db(work)

    return router


def build_local_router(get_pool, get_settings, error_cls) -> APIRouter:
    """The simulator's normal mode: call this server's own vendor URL
    (POST /ECOMM_ORDER_POST_{vendor}?env=) with that vendor's key from .env,
    so the page needs no key typed in. Only answers calls from this computer."""
    router = APIRouter(prefix="/sim/local", include_in_schema=False)

    local_only = guard(get_settings, error_cls)

    def schema_for(env: str, cfg) -> str:
        schema = cfg.env_schemas.get(env.lower())
        if schema is None:
            raise error_cls(400, "UNKNOWN_ENV", f"env must be one of: {', '.join(sorted(cfg.env_schemas))}")
        return schema

    def rows(pool, target, sql, params=None):
        with pool.connection(target) as conn:
            return dict_rows(run(conn.cursor(), sql, params))

    async def db(fn, *args):
        try:
            return await run_in_threadpool(fn, *args)
        except error_cls:
            raise
        except Exception as e:
            raise error_cls(503, "DB_UNAVAILABLE", f"database error: {str(e)[:300]}")

    @router.get("/info", dependencies=[Depends(local_only)])
    def info(cfg=Depends(get_settings)):
        have = sorted({f"{v}.{e}" for v, e in cfg.vendor_keys.values()})
        return {"keys": have, "envs": {e: s for e, s in cfg.env_schemas.items()}, "other_server": bool(cfg.azure_order_url)}

    @router.post("/send", dependencies=[Depends(local_only)])
    async def send(request: Request, vendor: str = Query(..., pattern=r"^[A-Za-z]{1,10}$"), env: str = Query(...),
                   bad_key: bool = False, cfg=Depends(get_settings)):
        vendor, env = vendor.upper(), env.lower()
        schema_for(env, cfg)
        key = "not-a-real-key" if bad_key else next((k for k, o in cfg.vendor_keys.items() if o == (vendor, env)), None)
        if key is None:
            raise error_cls(400, "NO_KEY", f"no {vendor}.{env} key in VENDOR_API_KEYS in .env")
        path = f"/ECOMM_ORDER_POST_{vendor}?env={env}"
        body = await request.body()
        t0 = time.perf_counter()
        # call ourselves on the loopback address, whatever address the browser used
        base = f"http://127.0.0.1:{request.url.port or 80}"
        async with httpx.AsyncClient(base_url=base, timeout=60) as client:
            res = await client.post(path, content=body, headers={"Content-Type": "application/json", "X-API-Key": key})
        ms = round((time.perf_counter() - t0) * 1000)
        try:
            reply = res.json()
        except ValueError:
            reply = {"status": "ERROR", "message": res.text[:2000]}
        return {"http_status": res.status_code, "ms": ms, "path": path, "reply": reply}

    @router.get("/load", dependencies=[Depends(local_only)])
    async def load(env: str, load_id: str = Query(..., max_length=36), cfg=Depends(get_settings), pool=Depends(get_pool)):
        schema = schema_for(env, cfg)
        got = await db(rows, pool, schema, f"SELECT {RAW_COLS} FROM {schema_of(schema)}.ORDER_RAW WHERE LOAD_ID = %(l)s", {"l": load_id})
        return got[0] if got else None

    @router.get("/order", dependencies=[Depends(local_only)])
    async def order(env: str, code: str = Query(..., max_length=50), cfg=Depends(get_settings), pool=Depends(get_pool)):
        schema = schema_for(env, cfg)

        def work():
            h = rows(pool, schema, f"SELECT * FROM {schema_of(schema)}.ORDER_HEAD WHERE SALES_ORDER_CODE = %(c)s", {"c": code})
            i = rows(pool, schema, f"SELECT * FROM {schema_of(schema)}.ORDER_ITEM WHERE SALES_ORDER_CODE = %(c)s ORDER BY ITEM_NO", {"c": code})
            a = rows(pool, schema, f"SELECT * FROM {schema_of(schema)}.ORDER_ADDRESS WHERE SALES_ORDER_CODE = %(c)s", {"c": code})
            return {"head": h[0] if h else None, "items": i, "address": a[0] if a else None}

        return await db(work)

    return router
