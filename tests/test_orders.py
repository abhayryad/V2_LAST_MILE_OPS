"""API tests with an in-memory stand-in for SQL Server.

Run:  python -m unittest discover -s tests -v
"""
import copy
import json
import unittest
from datetime import date, time
from decimal import Decimal

from fastapi.testclient import TestClient

from app.config import Settings, parse_env_schemas, parse_vendor_keys
from app.main import app, get_repo, get_settings
from app.repository import EDITABLE_STATUSES, OrderConflict

UT_DEV = "ut-dev-key"
GH_DEV = "gh-dev-key"
UT_PRD = "ut-prd-key"

# The exact sample the vendor sends today
SAMPLE = {
    "ET_HEAD": {
        "SALES_ORDER_CODE": "SO-1001", "DISPLAY_ORDER_CODE": "DO-1001", "ST_CD": "B03",
        "DISPLAY_ORDER_DATE": "20260716", "DISPLAY_ORDER_TIME": "143000",
        "CUSTOMER_CODE": "CUST001", "CUSTOMER_NAME": "Test Customer", "CHANNEL": "WEB",
        "NOTIFICATION_EMAIL": "cust@example.com", "NOTIFICATION_MOBILE": "9999999999",
        "CASH_ON_DELIVERY": "NO", "PAYMENT_INSTRUMENT": "PREPAID",
        "SHIPPING_CHARGES": 0.00, "GIFTWRAP_CHARGES": 0.00, "COD_CHARGES": 0.00,
        "PICK_FROM_STORE": "B03",
    },
    "ET_ADD": {
        "BILL_TO_NAME1": "Test Customer", "BILL_TO_ADDRESSLINE1": "123 Main St",
        "BILL_TO_CITY": "Noida", "BILL_TO_STATE": "Uttar Pradesh", "BILL_TO_COUNTRY": "India",
        "BILL_TO_PINCODE": "201301", "BILL_TO_PHONE": "9999999999", "BILL_TO_EMAIL": "cust@example.com",
        "SHIP_TO_NAME": "Test Customer", "SHIP_TO_ADDRESSLINE1": "123 Main St",
        "SHIP_TO_CITY": "Noida", "SHIP_TO_STATE": "Uttar Pradesh", "SHIP_TO_COUNTRY": "India",
        "SHIP_TO_PINCODE": "201301", "SHIP_TO_PHONE": "9999999999", "SHIP_TO_EMAIL": "cust@example.com",
    },
    "ET_ITEM": [{
        "ITEM_NO": "01", "ITEM_SKU": "100000000012345678", "ST_CD": "B03",
        "MRP": 999.00, "SALE_VALUE": 899.00, "DISCOUNT": 100.00,
        "CGST_RATE": "2.5", "SGST_RATE": "2.5", "IGST_RATE": "0",
        "CGST_VALUE": 22.48, "SGST_VALUE": 22.48, "IGST_VALUE": 0.00,
    }],
}


class FakeRepo:
    """Behaves like SqlServerRepository, but keeps rows in dicts."""

    def __init__(self):
        self.raw = {}        # load_id -> row
        self.head = {}       # (schema, code) -> {"vendor", "status", "order"}
        self.fail_raw = False
        self.fail_upsert = False

    def save_raw(self, schema, load_id, vendor, order_code, payload_text, is_json):
        if self.fail_raw:
            raise RuntimeError("snowflake down")
        self.raw[load_id] = dict(schema=schema, vendor=vendor, code=order_code,
                                 payload=payload_text, is_json=is_json, status="RECEIVED", error=None)

    def mark_raw(self, schema, load_id, status, error=None):
        self.raw[load_id]["status"] = status
        self.raw[load_id]["error"] = error

    def upsert_order(self, schema, order, vendor, load_id):
        if self.fail_upsert:
            raise RuntimeError("snowflake down")
        key = (schema, order.ET_HEAD.SALES_ORDER_CODE)
        cur = self.head.get(key)
        if cur and cur["vendor"] != vendor:
            raise OrderConflict("DUPLICATE_ORDER_CODE", "exists for another vendor")
        if cur and cur["status"] not in EDITABLE_STATUSES:
            raise OrderConflict("ORDER_LOCKED", f"already {cur['status']}")
        self.head[key] = {"vendor": vendor, "status": cur["status"] if cur else "NEW", "order": order}
        return "UPDATED" if cur else "CREATED"

    def ping(self):
        pass


def make_settings():
    return Settings(
        env_schemas=parse_env_schemas("dev=ECOM_TEST"),
        vendor_keys=parse_vendor_keys(f"UT.dev={UT_DEV};GH.dev={GH_DEV};UT.prd={UT_PRD}"),
    )


class OrderApiTests(unittest.TestCase):
    def setUp(self):
        self.repo = FakeRepo()
        app.dependency_overrides[get_repo] = lambda: self.repo
        app.dependency_overrides[get_settings] = make_settings
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()

    def post(self, body, vendor="UT", env="dev", key=UT_DEV, raw=None):
        headers = {"Content-Type": "application/json"}
        if key is not None:
            headers["X-API-Key"] = key
        content = raw if raw is not None else json.dumps(body)
        return self.client.post(f"/ECOMM_ORDER_POST_{vendor}?env={env}", content=content, headers=headers)

    # ---------- happy path ----------

    def test_sample_order_is_created_and_cleaned(self):
        r = self.post(SAMPLE)
        self.assertEqual(r.status_code, 201, r.text)
        body = r.json()
        self.assertEqual(body["status"], "SUCCESS")
        self.assertEqual(body["action"], "CREATED")
        self.assertEqual(body["sales_order_code"], "SO-1001")
        self.assertEqual(body["vendor"], "UT")
        self.assertEqual(body["items"], 1)

        saved = self.repo.head[("ECOM_TEST", "SO-1001")]
        self.assertEqual(saved["vendor"], "UT")
        o = saved["order"]
        self.assertEqual(o.ET_HEAD.DISPLAY_ORDER_DATE, date(2026, 7, 16))
        self.assertEqual(o.ET_HEAD.DISPLAY_ORDER_TIME, time(14, 30, 0))
        self.assertIs(o.ET_HEAD.is_cod, False)
        self.assertEqual(o.ET_ITEM[0].ITEM_NO, 1)
        self.assertEqual(o.ET_ITEM[0].CGST_RATE, Decimal("2.5"))
        self.assertEqual(o.ET_ITEM[0].SALE_VALUE, Decimal("899.00"))
        self.assertEqual(o.ET_ADD.SHIP_TO_PINCODE, "201301")

        raw = self.repo.raw[body["load_id"]]
        self.assertEqual(raw["status"], "LOADED")
        self.assertEqual(raw["schema"], "ECOM_TEST")
        self.assertEqual(json.loads(raw["payload"]), SAMPLE)  # kept exactly

    def test_resend_updates(self):
        self.assertEqual(self.post(SAMPLE).status_code, 201)
        r = self.post(SAMPLE)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["action"], "UPDATED")

    def test_vendor_comes_from_url_and_key_not_json(self):
        body = copy.deepcopy(SAMPLE)
        body["ET_HEAD"]["VENDOR_NAME"] = "GH"
        r = self.post(body)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(self.repo.head[("ECOM_TEST", "SO-1001")]["vendor"], "UT")

    def test_gh_endpoint(self):
        r = self.post(SAMPLE, vendor="GH", key=GH_DEV)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["vendor"], "GH")

    def test_single_item_object_and_numbers_as_numbers(self):
        body = copy.deepcopy(SAMPLE)
        body["ET_ITEM"] = body["ET_ITEM"][0]
        body["ET_ADD"]["SHIP_TO_PINCODE"] = 201301
        body["ET_HEAD"]["DISPLAY_ORDER_TIME"] = "93000"
        r = self.post(body)
        self.assertEqual(r.status_code, 201, r.text)
        o = self.repo.head[("ECOM_TEST", "SO-1001")]["order"]
        self.assertEqual(o.ET_ADD.SHIP_TO_PINCODE, "201301")
        self.assertEqual(o.ET_HEAD.DISPLAY_ORDER_TIME, time(9, 30, 0))

    def test_cod_x_means_true(self):
        body = copy.deepcopy(SAMPLE)
        body["ET_HEAD"]["CASH_ON_DELIVERY"] = "x"
        self.assertEqual(self.post(body).status_code, 201)
        self.assertIs(self.repo.head[("ECOM_TEST", "SO-1001")]["order"].ET_HEAD.is_cod, True)

    def test_blank_strings_become_null(self):
        body = copy.deepcopy(SAMPLE)
        body["ET_HEAD"]["CUSTOMER_GST_NO"] = "  "
        body["ET_HEAD"]["DISPLAY_ORDER_DATE"] = ""
        self.assertEqual(self.post(body).status_code, 201)
        h = self.repo.head[("ECOM_TEST", "SO-1001")]["order"].ET_HEAD
        self.assertIsNone(h.CUSTOMER_GST_NO)
        self.assertIsNone(h.DISPLAY_ORDER_DATE)

    # ---------- security ----------

    def test_missing_key(self):
        r = self.post(SAMPLE, key=None)
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.json()["error_code"], "UNAUTHORIZED")
        self.assertEqual(self.repo.raw, {})

    def test_wrong_key(self):
        self.assertEqual(self.post(SAMPLE, key="nope").status_code, 401)

    def test_ut_key_cannot_post_as_gh(self):
        self.assertEqual(self.post(SAMPLE, vendor="GH", key=UT_DEV).status_code, 401)

    def test_prod_key_cannot_post_to_dev(self):
        self.assertEqual(self.post(SAMPLE, key=UT_PRD).status_code, 401)

    def test_prod_env_closed_until_configured(self):
        r = self.post(SAMPLE, env="prd", key=UT_PRD)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["error_code"], "UNKNOWN_ENV")

    def test_env_is_required(self):
        r = self.client.post("/ECOMM_ORDER_POST_UT", json=SAMPLE, headers={"X-API-Key": UT_DEV})
        self.assertEqual(r.status_code, 422)

    # ---------- bad data ----------

    def test_invalid_json_is_kept_and_rejected(self):
        r = self.post(None, raw='{"ET_HEAD": ')
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["error_code"], "INVALID_JSON")
        (raw,) = self.repo.raw.values()
        self.assertEqual(raw["status"], "REJECTED")
        self.assertFalse(raw["is_json"])

    def test_missing_fields_listed(self):
        body = copy.deepcopy(SAMPLE)
        del body["ET_HEAD"]["SALES_ORDER_CODE"]
        body["ET_ITEM"] = []
        r = self.post(body)
        self.assertEqual(r.status_code, 422)
        fields = {e["field"] for e in r.json()["errors"]}
        self.assertIn("ET_HEAD.SALES_ORDER_CODE", fields)
        self.assertIn("ET_ITEM", fields)
        (raw,) = self.repo.raw.values()
        self.assertEqual(raw["status"], "REJECTED")
        self.assertEqual(self.repo.head, {})

    def test_bad_date_and_number(self):
        body = copy.deepcopy(SAMPLE)
        body["ET_HEAD"]["DISPLAY_ORDER_DATE"] = "16-07-2026"
        body["ET_ITEM"][0]["MRP"] = "abc"
        r = self.post(body)
        self.assertEqual(r.status_code, 422)
        fields = {e["field"] for e in r.json()["errors"]}
        self.assertEqual(fields, {"ET_HEAD.DISPLAY_ORDER_DATE", "ET_ITEM[0].MRP"})

    def test_unknown_cod_value(self):
        body = copy.deepcopy(SAMPLE)
        body["ET_HEAD"]["CASH_ON_DELIVERY"] = "MAYBE"
        self.assertEqual(self.post(body).status_code, 422)

    def test_duplicate_item_no(self):
        body = copy.deepcopy(SAMPLE)
        body["ET_ITEM"].append(dict(body["ET_ITEM"][0], ITEM_NO="1"))
        r = self.post(body)
        self.assertEqual(r.status_code, 422)
        self.assertIn("appears twice", r.text)

    def test_value_too_big_for_column(self):
        body = copy.deepcopy(SAMPLE)
        body["ET_ITEM"][0]["MRP"] = "12345678901234"
        self.assertEqual(self.post(body).status_code, 422)

    # ---------- conflicts / failures ----------

    def test_same_code_other_vendor_rejected(self):
        self.assertEqual(self.post(SAMPLE).status_code, 201)
        r = self.post(SAMPLE, vendor="GH", key=GH_DEV)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["error_code"], "DUPLICATE_ORDER_CODE")
        self.assertEqual(self.repo.head[("ECOM_TEST", "SO-1001")]["vendor"], "UT")

    def test_order_locked_once_store_started(self):
        self.assertEqual(self.post(SAMPLE).status_code, 201)
        self.repo.head[("ECOM_TEST", "SO-1001")]["status"] = "ACCEPTED"
        r = self.post(SAMPLE)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["error_code"], "ORDER_LOCKED")

    def test_db_down_before_raw_save(self):
        self.repo.fail_raw = True
        r = self.post(SAMPLE)
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json()["error_code"], "DB_UNAVAILABLE")

    def test_db_error_while_saving_order(self):
        self.repo.fail_upsert = True
        r = self.post(SAMPLE)
        self.assertEqual(r.status_code, 503)
        (raw,) = self.repo.raw.values()
        self.assertEqual(raw["status"], "FAILED")

    def test_health(self):
        self.assertEqual(self.client.get("/health").json(), {"status": "UP"})
        self.assertEqual(self.client.get("/health/db").status_code, 200)


class ConfigTests(unittest.TestCase):
    def test_vendor_keys(self):
        keys = parse_vendor_keys("UT.dev=a; GH.dev=b")
        self.assertEqual(keys, {"a": ("UT", "dev"), "b": ("GH", "dev")})

    def test_vendor_keys_bad(self):
        for bad in ("UT=a", "UT.dev=a;GH.dev=a", ".dev=a"):
            with self.assertRaises(ValueError, msg=bad):
                parse_vendor_keys(bad)

    def test_env_schemas(self):
        self.assertEqual(parse_env_schemas("dev=ecom_test;prd=ECOM"), {"dev": "ecom_test", "prd": "ECOM"})
        with self.assertRaises(ValueError):
            parse_env_schemas("dev=ECOM;DROP TABLE x")


if __name__ == "__main__":
    unittest.main()
