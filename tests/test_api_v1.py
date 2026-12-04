"""REST API v1 tests with an in-memory stand-in for SQL Server."""
import json
import unittest
from datetime import date

from fastapi.testclient import TestClient

from app.config import Settings, parse_env_schemas, parse_vendor_keys
from app.main import app, get_read_repo, get_repo, get_settings
from tests.test_orders import SAMPLE, FakeRepo

UT_DEV, GH_DEV, UT_TEST, UT_PRD = "ut-dev-key", "gh-dev-key", "ut-test-key", "ut-prd-key"


def settings():
    return Settings(
        env_schemas=parse_env_schemas("dev=dbo;test=ECOM_TEST"),
        vendor_keys=parse_vendor_keys(f"UT.dev={UT_DEV};GH.dev={GH_DEV};UT.test={UT_TEST};UT.prd={UT_PRD}"),
    )


class FakeReadRepo:
    """Rows per schema, filtered like the SQL version."""

    def __init__(self):
        self.heads = {
            ("dbo", "UT-1"): dict(SALES_ORDER_CODE="UT-1", VENDOR_NAME="UT", ORDER_STATUS="NEW", STORE_CODE="HD24",
                                  DISPLAY_ORDER_DATE=date(2026, 7, 16)),
            ("dbo", "UT-2"): dict(SALES_ORDER_CODE="UT-2", VENDOR_NAME="UT", ORDER_STATUS="BILLED", STORE_CODE="HD22",
                                  DISPLAY_ORDER_DATE=date(2026, 7, 20)),
            ("dbo", "GH-1"): dict(SALES_ORDER_CODE="GH-1", VENDOR_NAME="GH", ORDER_STATUS="NEW", STORE_CODE="HD24",
                                  DISPLAY_ORDER_DATE=date(2026, 7, 16)),
            ("ECOM_TEST", "UT-T1"): dict(SALES_ORDER_CODE="UT-T1", VENDOR_NAME="UT", ORDER_STATUS="NEW",
                                         STORE_CODE="HD24", DISPLAY_ORDER_DATE=date(2026, 7, 16)),
        }
        self.item_rows = {("dbo", "UT-1"): [{"ITEM_NO": 1, "ITEM_SKU": "SKU-1"}]}
        self.addr_rows = {("dbo", "UT-1"): {"SHIP_TO_CITY": "Noida"}}
        self.log_rows = {("dbo", "UT-2"): [{"FROM_STATUS": "NEW", "TO_STATUS": "ACCEPTED"}]}
        self.raw_rows = [
            dict(schema="dbo", LOAD_ID="L1", SALES_ORDER_CODE="UT-1", VENDOR_NAME="UT", PROCESS_STATUS="LOADED", PAYLOAD="{}"),
            dict(schema="dbo", LOAD_ID="L2", SALES_ORDER_CODE="UT-9", VENDOR_NAME="UT", PROCESS_STATUS="REJECTED", PAYLOAD="{}"),
            dict(schema="dbo", LOAD_ID="L3", SALES_ORDER_CODE="GH-1", VENDOR_NAME="GH", PROCESS_STATUS="LOADED", PAYLOAD="{}"),
        ]
        self.fail = False

    def _check(self):
        if self.fail:
            raise RuntimeError("db down")

    def list_orders(self, schema, vendor, status, store, date_from, date_to, limit, offset):
        self._check()
        rows = [h for (s, _), h in self.heads.items() if s == schema and h["VENDOR_NAME"] == vendor
                and (not status or h["ORDER_STATUS"] == status) and (not store or h["STORE_CODE"] == store)
                and (not date_from or h["DISPLAY_ORDER_DATE"] >= date_from)
                and (not date_to or h["DISPLAY_ORDER_DATE"] <= date_to)]
        return rows[offset:offset + limit], len(rows)

    def head(self, schema, vendor, code):
        self._check()
        h = self.heads.get((schema, code))
        return h if h and h["VENDOR_NAME"] == vendor else None

    def items(self, schema, code):
        return self.item_rows.get((schema, code), [])

    def address(self, schema, code):
        return self.addr_rows.get((schema, code))

    def status_log(self, schema, code):
        return self.log_rows.get((schema, code), [])

    def loads(self, schema, vendor, code, status, limit, offset):
        rows = [{k: v for k, v in r.items() if k not in ("schema", "PAYLOAD")} for r in self.raw_rows
                if r["schema"] == schema and r["VENDOR_NAME"] == vendor
                and (not code or r["SALES_ORDER_CODE"] == code) and (not status or r["PROCESS_STATUS"] == status)]
        return rows[offset:offset + limit], len(rows)

    def load(self, schema, vendor, load_id):
        for r in self.raw_rows:
            if r["schema"] == schema and r["VENDOR_NAME"] == vendor and r["LOAD_ID"] == load_id:
                return {k: v for k, v in r.items() if k != "schema"}
        return None


class ApiV1Tests(unittest.TestCase):
    def setUp(self):
        self.read = FakeReadRepo()
        self.orders = FakeRepo()
        app.dependency_overrides[get_read_repo] = lambda: self.read
        app.dependency_overrides[get_repo] = lambda: self.orders
        app.dependency_overrides[get_settings] = settings
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()

    def get(self, path, key=UT_DEV, **params):
        headers = {"X-API-Key": key} if key else {}
        return self.client.get(f"/api/v1{path}", headers=headers, params=params)

    # ---------- auth ----------

    def test_key_is_required_and_checked(self):
        r = self.get("/orders", key=None)
        self.assertEqual((r.status_code, r.json()["error_code"]), (401, "UNAUTHORIZED"))
        self.assertEqual(self.get("/orders", key="nope").status_code, 401)

    def test_me_shows_vendor_env_and_schema(self):
        self.assertEqual(self.get("/me").json(), {"vendor": "UT", "env": "dev", "schema": "dbo"})
        self.assertEqual(self.get("/me", key=UT_TEST).json()["schema"], "ECOM_TEST")

    def test_key_for_closed_env_is_refused(self):
        r = self.get("/orders", key=UT_PRD)
        self.assertEqual((r.status_code, r.json()["error_code"]), (403, "ENV_CLOSED"))

    # ---------- orders ----------

    def test_list_shows_only_own_orders_in_own_tables(self):
        codes = [o["SALES_ORDER_CODE"] for o in self.get("/orders").json()["orders"]]
        self.assertEqual(sorted(codes), ["UT-1", "UT-2"])
        codes = [o["SALES_ORDER_CODE"] for o in self.get("/orders", key=GH_DEV).json()["orders"]]
        self.assertEqual(codes, ["GH-1"])
        codes = [o["SALES_ORDER_CODE"] for o in self.get("/orders", key=UT_TEST).json()["orders"]]
        self.assertEqual(codes, ["UT-T1"])

    def test_list_filters_and_paging(self):
        self.assertEqual(self.get("/orders", status="BILLED").json()["total"], 1)
        self.assertEqual(self.get("/orders", store="HD22").json()["orders"][0]["SALES_ORDER_CODE"], "UT-2")
        self.assertEqual(self.get("/orders", date_from="2026-07-18").json()["total"], 1)
        page = self.get("/orders", limit=1, offset=1).json()
        self.assertEqual((page["total"], len(page["orders"]), page["offset"]), (2, 1, 1))
        self.assertEqual(self.get("/orders", status="LOST").status_code, 422)
        self.assertEqual(self.get("/orders", limit=500).status_code, 422)

    def test_full_order(self):
        o = self.get("/orders/UT-1").json()
        self.assertEqual(o["head"]["SALES_ORDER_CODE"], "UT-1")
        self.assertEqual(o["items"][0]["ITEM_SKU"], "SKU-1")
        self.assertEqual(o["address"]["SHIP_TO_CITY"], "Noida")
        self.assertEqual(o["status_log"], [])

    def test_order_parts(self):
        self.assertEqual(len(self.get("/orders/UT-1/items").json()), 1)
        self.assertEqual(self.get("/orders/UT-1/address").json()["SHIP_TO_CITY"], "Noida")
        self.assertEqual(self.get("/orders/UT-2/status-log").json()[0]["TO_STATUS"], "ACCEPTED")
        self.assertEqual(self.get("/orders/UT-2/address").status_code, 404)  # sent without ET_ADD
        self.assertEqual(self.get("/orders/UT-1/loads").json()["loads"][0]["LOAD_ID"], "L1")

    def test_other_vendors_order_looks_missing(self):
        for path in ("/orders/GH-1", "/orders/GH-1/items", "/orders/GH-1/address",
                     "/orders/GH-1/status-log", "/orders/GH-1/loads", "/orders/NOPE"):
            r = self.get(path)
            self.assertEqual((r.status_code, r.json()["error_code"]), (404, "NOT_FOUND"), path)

    # ---------- loads ----------

    def test_loads(self):
        body = self.get("/loads", status="REJECTED").json()
        self.assertEqual([x["LOAD_ID"] for x in body["loads"]], ["L2"])
        self.assertEqual(self.get("/loads/L1").json()["PAYLOAD"], "{}")
        self.assertEqual(self.get("/loads/L3").status_code, 404)  # GH's load

    # ---------- send ----------

    def test_post_order_uses_vendor_and_tables_of_the_key(self):
        r = self.client.post("/api/v1/orders", content=json.dumps(SAMPLE),
                             headers={"X-API-Key": UT_TEST, "Content-Type": "application/json"})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual((r.json()["action"], r.json()["vendor"]), ("CREATED", "UT"))
        self.assertIn(("ECOM_TEST", "SO-1001"), self.orders.head)

    def test_post_bad_order_is_422(self):
        bad = dict(SAMPLE, ET_ITEM=[])
        r = self.client.post("/api/v1/orders", content=json.dumps(bad), headers={"X-API-Key": UT_DEV})
        self.assertEqual((r.status_code, r.json()["error_code"]), (422, "VALIDATION_FAILED"))

    def test_database_down_is_503(self):
        self.read.fail = True
        r = self.get("/orders")
        self.assertEqual((r.status_code, r.json()["error_code"]), (503, "DB_UNAVAILABLE"))


if __name__ == "__main__":
    unittest.main()
