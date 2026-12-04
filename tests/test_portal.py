"""Store portal tests with an in-memory stand-in for SQL Server."""
import unittest
from datetime import date, timedelta

from fastapi.testclient import TestClient

import copy
import json

from app.main import app, get_portal_repo, get_repo, get_settings
from app.portal import TRANSITIONS, PortalError
from tests.test_orders import SAMPLE, FakeRepo, make_settings


class FakePortalRepo:
    def __init__(self):
        self.orders_ = {
            "SO-1": {"SALES_ORDER_CODE": "SO-1", "ST_CD": "HD24", "ASSIGNED_STORE": None, "ORDER_STATUS": "NEW",
                     "MPOS_BILL_NO": None},
            "SO-2": {"SALES_ORDER_CODE": "SO-2", "ST_CD": "HD24", "ASSIGNED_STORE": None, "ORDER_STATUS": "ACCEPTED",
                     "MPOS_BILL_NO": "B-77"},
        }
        self.log = []
        self.ready = True

    def billing_ready(self, schema):
        return self.ready

    def stores(self, schema):
        return [{"STORE_CODE": "HD24", "STORE_NAME": "BHAJANPURA", "ORDERS": 2, "NEW_ORDERS": 1}]

    def orders(self, schema, store, status):
        return [o for o in self.orders_.values() if (not status or o["ORDER_STATUS"] == status)]

    def order(self, schema, code):
        o = self.orders_.get(code)
        return o and {"head": o, "items": [], "address": None, "history": [l for l in self.log if l[0] == code]}

    def apply(self, schema, code, act):
        o = self.orders_.get(code)
        if not o:
            raise PortalError(404, "NOT_FOUND", "not found")
        allowed, to = TRANSITIONS[act.action]
        if o["ORDER_STATUS"] not in allowed:
            raise PortalError(409, "WRONG_STATUS", f"order is {o['ORDER_STATUS']}")
        if act.action == "BILL" and any(x["MPOS_BILL_NO"] == act.bill_no for k, x in self.orders_.items() if k != code):
            raise PortalError(409, "BILL_NO_USED", "used")
        frm = o["ORDER_STATUS"]
        o["ORDER_STATUS"] = to
        if act.action == "BILL":
            o["MPOS_BILL_NO"] = act.bill_no
        self.log.append((code, frm, to, act.staff))
        return {"sales_order_code": code, "from_status": frm, "status": to}


class PortalTests(unittest.TestCase):
    def setUp(self):
        self.repo = FakePortalRepo()
        self.order_repo = FakeRepo()
        app.dependency_overrides[get_portal_repo] = lambda: self.repo
        app.dependency_overrides[get_repo] = lambda: self.order_repo
        app.dependency_overrides[get_settings] = make_settings
        self.c = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()

    def act(self, code, **body):
        body.setdefault("staff", "Ravi")
        return self.c.post(f"/portal/api/orders/{code}/action?env=dev", json=body)

    def test_page_served(self):
        r = self.c.get("/portal")
        self.assertEqual(r.status_code, 200)
        self.assertIn("New order", r.text)

    def test_lists(self):
        self.assertEqual(self.c.get("/portal/api/stores?env=dev").json()[0]["STORE_CODE"], "HD24")
        self.assertEqual(len(self.c.get("/portal/api/orders?env=dev&status=new").json()), 1)
        self.assertEqual(self.c.get("/portal/api/orders?env=dev&status=BOGUS").status_code, 400)

    def test_full_flow(self):
        self.assertEqual(self.act("SO-1", action="ACCEPT").json()["status"], "ACCEPTED")
        r = self.act("SO-1", action="BILL", bill_no="MPOS-1001", bill_date=str(date.today()), bill_amount="944.96")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["status"], "BILLED")
        self.assertEqual(self.act("SO-1", action="DELIVER").json()["status"], "DELIVERED")
        self.assertEqual([l[2] for l in self.repo.log], ["ACCEPTED", "BILLED", "DELIVERED"])

    def test_cannot_skip_steps(self):
        r = self.act("SO-1", action="BILL", bill_no="X", bill_date=str(date.today()), bill_amount="1")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["error_code"], "WRONG_STATUS")

    def test_bill_needs_all_fields(self):
        r = self.act("SO-2", action="BILL", bill_no="X")
        self.assertEqual(r.status_code, 422)
        self.assertIn("bill_date", r.json()["message"])

    def test_bill_date_not_future(self):
        r = self.act("SO-2", action="BILL", bill_no="X", bill_date=str(date.today() + timedelta(days=1)),
                     bill_amount="1")
        self.assertEqual(r.status_code, 422)

    def test_bill_number_reuse_blocked(self):
        self.act("SO-1", action="ACCEPT")
        r = self.act("SO-1", action="BILL", bill_no="B-77", bill_date=str(date.today()), bill_amount="1")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["error_code"], "BILL_NO_USED")

    def test_reject_needs_reason(self):
        self.assertEqual(self.act("SO-1", action="REJECT").status_code, 422)
        self.assertEqual(self.act("SO-1", action="REJECT", remarks="not in stock").json()["status"], "REJECTED")

    def test_staff_required(self):
        r = self.c.post("/portal/api/orders/SO-1/action?env=dev", json={"action": "ACCEPT", "staff": ""})
        self.assertEqual(r.status_code, 422)

    def test_unknown_order(self):
        self.assertEqual(self.c.get("/portal/api/orders/NOPE?env=dev").status_code, 404)
        self.assertEqual(self.act("NOPE", action="ACCEPT").status_code, 404)

    # ---------- new order from the portal (acts as the client) ----------

    def new_order(self, body, vendor="UT", env="dev"):
        return self.c.post(f"/portal/api/orders?env={env}&vendor={vendor}", content=json.dumps(body),
                           headers={"Content-Type": "application/json"})

    def test_new_order_goes_through_vendor_intake(self):
        r = self.new_order(SAMPLE)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["action"], "CREATED")
        self.assertEqual(self.order_repo.head[("ECOM_TEST", "SO-1001")]["vendor"], "UT")
        (raw,) = self.order_repo.raw.values()
        self.assertEqual(raw["status"], "LOADED")

    def test_new_order_as_gh_and_validation(self):
        self.assertEqual(self.new_order(SAMPLE, vendor="GH").json()["vendor"], "GH")
        bad = copy.deepcopy(SAMPLE)
        bad["ET_ITEM"] = []
        r = self.new_order(bad)
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["errors"][0]["field"], "ET_ITEM")

    def test_new_order_unknown_vendor_or_prod(self):
        self.assertEqual(self.new_order(SAMPLE, vendor="XX").status_code, 400)
        self.assertEqual(self.new_order(SAMPLE, env="prd").status_code, 400)

    def test_info(self):
        r = self.c.get("/portal/api/info?env=dev").json()
        self.assertEqual(r["schema"], "ECOM_TEST")
        self.assertEqual(r["vendors"], ["GH", "UT"])
        self.assertTrue(r["billing_ready"])

    def test_portal_closed_for_prod(self):
        self.assertEqual(self.c.get("/portal/api/orders?env=prd").status_code, 400)


if __name__ == "__main__":
    unittest.main()
