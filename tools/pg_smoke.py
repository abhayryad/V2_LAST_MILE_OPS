"""End-to-end check of the PostgreSQL SQL, against the real database.

    python -m tools.pg_smoke            (uses env test = database test, schema ecom)

Runs one throw-away order SMOKE-<time> through every SQL path the app has:
intake (create, re-send, dropped line, conflict), portal (stores, list,
detail, accept, bill, duplicate bill, deliver), REST API v1 (list, paging,
loads) and the simulator's process_order_raw. Deletes its rows at the end.
Exit code 0 = every step passed.
"""
from __future__ import annotations

import copy
import json
import sys
import time
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from app.api_v1 import PgReadRepository  # noqa: E402
from app.azure_sim import process_order_raw  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import PgPool, schema_of  # noqa: E402
from app.models import VendorOrder  # noqa: E402
from app.portal import PgPortalRepository, PortalAction, PortalError  # noqa: E402
from app.repository import OrderConflict, PgRepository  # noqa: E402

SCHEMA = settings.env_schemas.get("test", "test.ecom")   # target "database.schema"
CODE = f"SMOKE-{int(time.time())}"
SAMPLE = json.loads((Path(__file__).resolve().parents[1] / "sample_order.json").read_text(encoding="utf-8"),
                    parse_float=Decimal)
failures = 0


def step(name, fn):
    global failures
    try:
        out = fn()
        print(f"  ok    {name}" + (f"  -> {out}" if out not in (None, True) else ""))
    except Exception as e:  # noqa: BLE001
        failures += 1
        print(f"  FAIL  {name}: {type(e).__name__}: {e}")


def expect(cond, msg="unexpected result"):
    if not cond:
        raise AssertionError(msg)
    return True


def main() -> None:
    pool = PgPool(settings)
    repo, portal, api = PgRepository(pool), PgPortalRepository(pool, settings.store_master), PgReadRepository(pool)
    body = copy.deepcopy(SAMPLE)
    head = body["ET_HEAD"][0] if isinstance(body["ET_HEAD"], list) else body["ET_HEAD"]
    head["SALES_ORDER_CODE"] = CODE
    items = body["ET_ITEM"] if isinstance(body["ET_ITEM"], list) else [body["ET_ITEM"]]
    if len(items) == 1:  # need two lines to test a dropped line
        extra = copy.deepcopy(items[0])
        extra["ITEM_NO"] = int(items[0]["ITEM_NO"]) + 1
        items.append(extra)
    body["ET_ITEM"] = items
    vendor = "UT"
    print(f"target {SCHEMA.lower()}, order {CODE}")

    def send(b, load_id=None):
        load_id = load_id or str(uuid.uuid4())
        text = json.dumps(b, default=str)
        repo.save_raw(SCHEMA, load_id, vendor, CODE, text, True)
        action = repo.upsert_order(SCHEMA, VendorOrder.model_validate(json.loads(text, parse_float=Decimal)),
                                   vendor, load_id)
        repo.mark_raw(SCHEMA, load_id, "LOADED")
        return action

    step("ping", repo.ping)
    step("billing columns present", lambda: expect(portal.billing_ready(SCHEMA), "run tools/pg_migrate.py first"))
    step("create order", lambda: expect(send(body) == "CREATED") and "CREATED")
    step("re-send same order", lambda: expect(send(body) == "UPDATED") and "UPDATED")
    if len(items) > 1:
        fewer = copy.deepcopy(body)
        fewer["ET_ITEM"] = items[:1]
        step("re-send with a line dropped", lambda: expect(send(fewer) == "UPDATED"
                                                          and len(api.items(SCHEMA, CODE)) == 1, "line not removed"))
        step("re-send with all lines", lambda: expect(send(body) == "UPDATED"
                                                      and len(api.items(SCHEMA, CODE)) == len(items)))
    step("other vendor same code -> conflict", lambda: _conflict(repo, body, "GH", "DUPLICATE_ORDER_CODE"))

    store = None

    def stores():
        nonlocal store
        rows = portal.stores(SCHEMA)
        store = next(r["STORE_CODE"] for r in rows if r["STORE_CODE"])
        return f"{len(rows)} stores, e.g. {store} {next((r['STORE_NAME'] for r in rows if r['STORE_NAME']), '(no names - store master empty?)')}"
    step("portal stores", stores)
    step("portal order list", lambda: expect(any(r["SALES_ORDER_CODE"] == CODE for r in portal.orders(SCHEMA, None, "NEW"))))
    step("portal order detail", lambda: expect(portal.order(SCHEMA, CODE)["head"]["ORDER_STATUS"] == "NEW"))
    step("accept", lambda: portal.apply(SCHEMA, CODE, PortalAction(action="ACCEPT", staff="smoke"))["status"])
    step("re-send after accept -> locked", lambda: _conflict(repo, body, vendor, "ORDER_LOCKED"))
    bill = f"B{int(time.time())}"
    step("bill", lambda: portal.apply(SCHEMA, CODE, PortalAction(
        action="BILL", staff="smoke", bill_no=bill, bill_date=date.today(), bill_amount=Decimal("123.45")))["status"])
    step("accept again -> wrong status", lambda: _portal_err(portal, CODE, "WRONG_STATUS"))
    step("deliver", lambda: portal.apply(SCHEMA, CODE, PortalAction(action="DELIVER", staff="smoke"))["status"])
    step("status history has 3 rows", lambda: expect(len(api.status_log(SCHEMA, CODE)) == 3))
    step("api v1 list + total", lambda: _api_list(api, vendor))
    step("api v1 head/address", lambda: expect(api.head(SCHEMA, vendor, CODE) and api.address(SCHEMA, CODE) is not None))
    step("api v1 loads", lambda: expect(api.loads(SCHEMA, vendor, CODE, None, 50, 0)[1] >= 2))

    # simulator path: raw row only, then process_order_raw distributes it
    sim_code = CODE + "-SIM"
    sim = copy.deepcopy(body)
    (sim["ET_HEAD"][0] if isinstance(sim["ET_HEAD"], list) else sim["ET_HEAD"])["SALES_ORDER_CODE"] = sim_code
    sim_id = str(uuid.uuid4())
    step("simulator raw insert", lambda: repo.save_raw(SCHEMA, sim_id, vendor, None, json.dumps(sim, default=str), True))
    step("process_order_raw", lambda: expect(process_order_raw(repo, SCHEMA, sim_id)["STATUS"] == "SUCCESS") and "SUCCESS")
    bad_id = str(uuid.uuid4())
    step("process_order_raw bad JSON -> REJECTED", lambda: (repo.save_raw(SCHEMA, bad_id, vendor, None, "{not json", False),
                                                            expect(process_order_raw(repo, SCHEMA, bad_id)["ERROR_CODE"] == "INVALID_JSON"))[1])

    step("clean up", lambda: _cleanup(pool, [CODE, sim_code], [bad_id]))
    pool.close_all()
    print("PASSED" if failures == 0 else f"{failures} step(s) FAILED")
    sys.exit(1 if failures else 0)


def _conflict(repo, body, vendor, code):
    try:
        repo.upsert_order(SCHEMA, VendorOrder.model_validate(json.loads(json.dumps(body, default=str), parse_float=Decimal)),
                          vendor, str(uuid.uuid4()))
    except OrderConflict as c:
        return expect(c.code == code, f"got {c.code}") and c.code
    raise AssertionError("no conflict raised")


def _portal_err(portal, code, err):
    try:
        portal.apply(SCHEMA, code, PortalAction(action="ACCEPT", staff="smoke"))
    except PortalError as e:
        return expect(e.code == err, f"got {e.code}") and e.code
    raise AssertionError("no error raised")


def _api_list(api, vendor):
    rows, total = api.list_orders(SCHEMA, vendor, None, None, None, None, 1, 0)
    expect(len(rows) == 1 and total >= 1, f"rows={len(rows)} total={total}")
    _, past = api.list_orders(SCHEMA, vendor, None, None, None, None, 1, 10**6)
    return expect(past == total, "total wrong past the last page") and f"total {total}"


def _cleanup(pool, codes, load_ids):
    s = schema_of(SCHEMA)
    with pool.transaction(SCHEMA) as cur:
        for t in ("ORDER_STATUS_LOG", "ORDER_ITEM", "ORDER_ADDRESS", "ORDER_HEAD"):
            cur.execute(f"DELETE FROM {s}.{t} WHERE SALES_ORDER_CODE = ANY(%(c)s)", {"c": codes})
        cur.execute(f"DELETE FROM {s}.ORDER_RAW WHERE SALES_ORDER_CODE = ANY(%(c)s) OR LOAD_ID = ANY(%(l)s) "
                    "OR PAYLOAD LIKE %(p)s", {"c": codes, "l": load_ids, "p": f"%{CODE}%"})


if __name__ == "__main__":
    main()
