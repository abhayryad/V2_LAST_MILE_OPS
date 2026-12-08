"""V2 Dispatch order intake API.

Vendors post orders the same way they did before:

    POST /ECOMM_ORDER_POST_UT?env=dev
    POST /ECOMM_ORDER_POST_GH?env=dev
    Header: X-API-Key: <that vendor's key for that env>
    Body:   {"ET_HEAD": {...}, "ET_ADD": {...}, "ET_ITEM": [{...}]}

The vendor comes from the URL and must match the API key; ?env= picks
the schema (dev -> PostgreSQL ecom.dbo, test -> ecom.ecom_test).

This is also the one-portal server: the MPOS Collection APIs (mpos/, /api/auth,
/api/reports, /api/devices, ...) and the React portal (mpos-frontend/dist, at /)
are served from here too. The portal's E-com tab reads /portal/api.
"""
from __future__ import annotations

import hmac
import json
import logging
import uuid
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import ValidationError

from app.api_v1 import ReadRepository, build_router as build_api_v1
from app.config import Settings, settings as default_settings
from app.models import VendorOrder
from app.portal import PortalRepository, build_router
from app.repository import OrderConflict, OrderRepository
from mpos.main import include_routes as include_mpos_routes, lifespan as mpos_lifespan, mount_frontend

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("v2dispatch.api")

app = FastAPI(
    title="V2 Dispatch API",
    version="0.1.0",
    description="Receives e-commerce orders from portal vendors (UT, GH) into PostgreSQL (database ecom), "
                "and serves the MPOS Collection portal (sale posting, reports, mPOS devices, e-com orders).",
    lifespan=mpos_lifespan,
)


# The order body schema is added by hand (the endpoint reads the raw body).
# Its nested models must live in components/schemas so the $refs resolve
# from the root of the OpenAPI document, not in a local $defs.
_ORDER_SCHEMA = VendorOrder.model_json_schema(ref_template="#/components/schemas/{model}")
_ORDER_DEFS = _ORDER_SCHEMA.pop("$defs", {})
_base_openapi = app.openapi


def _openapi():
    if app.openapi_schema is None:
        schemas = _base_openapi().setdefault("components", {}).setdefault("schemas", {})
        for name, schema in _ORDER_DEFS.items():
            schemas.setdefault(name, schema)
    return app.openapi_schema


app.openapi = _openapi


class ApiError(Exception):
    def __init__(self, http_status: int, code: str, message: str, **extra):
        self.http_status, self.code, self.message, self.extra = http_status, code, message, extra


@app.exception_handler(ApiError)
async def _api_error(_: Request, exc: ApiError):
    return JSONResponse(
        status_code=exc.http_status,
        content={"status": "ERROR", "error_code": exc.code, "message": exc.message, **exc.extra},
    )


# ---------- dependencies (replaced in tests) ----------

def get_settings() -> Settings:
    return default_settings


@lru_cache(maxsize=1)
def _sql_repo() -> OrderRepository:
    from app.db import PgPool
    from app.repository import PgRepository

    return PgRepository(PgPool(default_settings))


def get_repo() -> OrderRepository:
    return _sql_repo()


@lru_cache(maxsize=1)
def _sql_portal_repo() -> PortalRepository:
    from app.portal import PgPortalRepository

    # shares the connection pool with the order intake
    return PgPortalRepository(_sql_repo()._pool, default_settings.store_master)


def get_portal_repo() -> PortalRepository:
    return _sql_portal_repo()


@lru_cache(maxsize=1)
def _sql_read_repo() -> ReadRepository:
    from app.api_v1 import PgReadRepository

    return PgReadRepository(_sql_repo()._pool)


def get_read_repo() -> ReadRepository:
    return _sql_read_repo()


@app.exception_handler(RequestValidationError)
async def _request_invalid(request: Request, exc: RequestValidationError):
    path = request.url.path
    if path.startswith("/api/") and not path.startswith("/api/v1/"):
        # MPOS routes keep FastAPI's {"detail": ...}, which the portal screens read
        return await request_validation_exception_handler(request, exc)
    errors = [{"field": _field_path(tuple(p for p in e["loc"] if p != "body")), "message": e["msg"]}
              for e in exc.errors()]
    return JSONResponse(
        status_code=422,
        content={"status": "ERROR", "error_code": "VALIDATION_FAILED",
                 "message": "; ".join(e["message"].removeprefix("Value error, ") for e in errors),
                 "errors": errors},
    )


def check_key(vendor: str, env: str, api_key: str | None, cfg: Settings) -> None:
    """The key must belong to this vendor and this env."""
    if not api_key:
        raise ApiError(401, "UNAUTHORIZED", "missing X-API-Key header")
    match = None
    for key, owner in cfg.vendor_keys.items():
        if hmac.compare_digest(key.encode(), api_key.encode()):
            match = owner
    if match != (vendor, env):
        raise ApiError(401, "UNAUTHORIZED", "API key is not valid for this vendor and env")


def _field_path(loc: tuple) -> str:
    out = ""
    for part in loc:
        out += f"[{part}]" if isinstance(part, int) else (f".{part}" if out else str(part))
    return out or "body"


def _order_code(data) -> str | None:
    try:
        head = data.get("ET_HEAD")
        if isinstance(head, list):
            head = head[0] if head else None
        code = head.get("SALES_ORDER_CODE") if isinstance(head, dict) else None
        return str(code).strip() or None if code is not None else None
    except Exception:
        return None


async def _mark(repo: OrderRepository, schema: str, load_id: str, status: str, error: str | None = None):
    try:
        await run_in_threadpool(repo.mark_raw, schema, load_id, status, error)
    except Exception:
        log.exception("could not mark ORDER_RAW %s as %s", load_id, status)


# ---------- endpoints ----------

@app.get("/client", include_in_schema=False)
def client_page():
    """Form for testing the vendor endpoint the way UT / GH call it."""
    return FileResponse(Path(__file__).parent / "static" / "client.html", media_type="text/html")


@app.get("/simulator", include_in_schema=False)
def simulator_page():
    """Step-by-step view of one order going through POST /api/v1/orders into the tables."""
    return FileResponse(Path(__file__).parent / "static" / "simulator.html", media_type="text/html")


@app.get("/health", tags=["health"])
def health():
    return {"status": "UP"}


@app.get("/health/db", tags=["health"])
async def health_db(repo: OrderRepository = Depends(get_repo)):
    try:
        await run_in_threadpool(repo.ping)
    except Exception:
        log.exception("database ping failed")
        raise ApiError(503, "DB_UNAVAILABLE", "PostgreSQL is not reachable")
    return {"status": "UP", "database": "UP"}


@app.post(
    "/ECOMM_ORDER_POST_{vendor}",
    tags=["orders"],
    summary="Vendor posts one order (ET_HEAD, ET_ADD, ET_ITEM)",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": _ORDER_SCHEMA}},
        }
    },
)
async def receive_order(
    vendor: str,
    request: Request,
    env: str = Query(..., description="dev = order tables in schema dbo, test = schema ecom_test"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    repo: OrderRepository = Depends(get_repo),
    cfg: Settings = Depends(get_settings),
):
    vendor, env = vendor.upper(), env.lower()
    schema = cfg.env_schemas.get(env)
    if schema is None:
        raise ApiError(400, "UNKNOWN_ENV", f"env must be one of: {', '.join(sorted(cfg.env_schemas))}")
    check_key(vendor, env, x_api_key, cfg)

    body = await request.body()
    if len(body) > cfg.max_body_bytes:
        raise ApiError(413, "TOO_LARGE", f"body is larger than {cfg.max_body_bytes} bytes")
    return await ingest_order(vendor, env, schema, body.decode("utf-8", errors="replace"), repo)


async def ingest_order(vendor: str, env: str, schema: str, text: str, repo: OrderRepository) -> JSONResponse:
    """Save one order JSON exactly like a vendor call. Used by the vendor
    endpoint and by the portal's 'new test order' form."""
    try:
        data = json.loads(text, parse_float=Decimal)
        is_json = True
    except ValueError:
        data, is_json = None, False

    load_id = str(uuid.uuid4())
    code = _order_code(data) if isinstance(data, dict) else None

    # 1. keep the JSON exactly as received, before any checks
    try:
        await run_in_threadpool(repo.save_raw, schema, load_id, vendor, code, text or "null", is_json)
    except Exception:
        log.exception("could not save ORDER_RAW for %s order %s", vendor, code)
        raise ApiError(503, "DB_UNAVAILABLE", "order not saved, please retry", sales_order_code=code)

    # 2. check and clean
    if not is_json:
        await _mark(repo, schema, load_id, "REJECTED", "body is not valid JSON")
        raise ApiError(400, "INVALID_JSON", "body is not valid JSON", load_id=load_id)
    try:
        order = VendorOrder.model_validate(data)
    except ValidationError as e:
        errors = [{"field": _field_path(err["loc"]), "message": err["msg"]} for err in e.errors()]
        await _mark(repo, schema, load_id, "REJECTED", json.dumps(errors)[:2000])
        raise ApiError(422, "VALIDATION_FAILED", "order has invalid or missing fields",
                       sales_order_code=code, load_id=load_id, errors=errors)

    code = order.ET_HEAD.SALES_ORDER_CODE

    # 3. write head, items and address in one transaction
    try:
        action = await run_in_threadpool(repo.upsert_order, schema, order, vendor, load_id)
    except OrderConflict as c:
        await _mark(repo, schema, load_id, "REJECTED", c.message)
        raise ApiError(409, c.code, c.message, sales_order_code=code, load_id=load_id)
    except Exception:
        log.exception("could not save %s order %s", vendor, code)
        await _mark(repo, schema, load_id, "FAILED", "database error while saving order")
        raise ApiError(503, "DB_UNAVAILABLE", "order not saved, please retry",
                       sales_order_code=code, load_id=load_id)

    await _mark(repo, schema, load_id, "LOADED")
    log.info("%s order %s %s (%d items) env=%s", vendor, code, action, len(order.ET_ITEM), env)
    return JSONResponse(
        status_code=201 if action == "CREATED" else 200,
        content={
            "status": "SUCCESS",
            "action": action,
            "sales_order_code": code,
            "vendor": vendor,
            "items": len(order.ET_ITEM),
            "load_id": load_id,
        },
    )


# ---------- dummy store portal ----------
app.include_router(build_router(get_portal_repo, get_settings, ApiError, get_repo, ingest_order))

# ---------- REST API v1 (vendor + tables from the API key) ----------
app.include_router(build_api_v1(get_read_repo, get_settings, ApiError, get_repo, ingest_order))


# ---------- simulator "Azure" mode: your API writes ORDER_RAW, process_order_raw splits it ----------
def get_pool():
    return _sql_repo()._pool


from app.azure_sim import build_local_router, build_router as build_azure_sim  # noqa: E402

app.include_router(build_azure_sim(get_pool, get_settings, ApiError))
app.include_router(build_local_router(get_pool, get_settings, ApiError))


# ---------- MPOS Collection (one portal): its /api routes, then the React portal at / ----------
include_mpos_routes(app)
mount_frontend(app)  # last: every route above takes precedence over the static files
