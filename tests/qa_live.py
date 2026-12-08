"""Live posting scenarios against a RUNNING API and the real DataV2 order tables.

Not part of the unit tests. Needs the API running on BASE (default
http://localhost:8010) and access to the SQL Server set in .env (Windows login by default).

    python -m tests.qa_live                 # all scenarios
    python -m tests.qa_live --base http://localhost:8010

Every order code starts with QA-<run id>- so test rows are easy to find
(and delete) later. Writes a JSON report to tests/qa_live_report.json.
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
import threading
import time
import uuid
from datetime import date, timedelta
from pathlib import Path

import httpx
from app.config import Settings
from app.db import _connect, dict_rows, run
from tests.test_orders import SAMPLE

CFG = Settings()
KEYS = {owner: key for key, owner in CFG.vendor_keys.items()}
ENV = "dev"  # --env picks the tables (dev -> dbo, test -> ECOM_TEST)
SCHEMA = CFG.env_schemas["dev"]
RUN = time.strftime("%m%d%H%M")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

class DB:
    def __init__(self):
        self.conn = _connect(CFG)

    def q(self, sql, params=None):
        cur = run(self.conn.cursor(), sql.replace("{S}", SCHEMA), params)
        return dict_rows(cur) if cur.description else []

    def one(self, sql, params=None):
        rows = self.q(sql, params)
        return rows[0] if rows else None

    def counts(self, code):
        p = {"c": code}
        return {
            "head": self.one("SELECT COUNT(*) N FROM {S}.ORDER_HEAD WHERE SALES_ORDER_CODE=%(c)s", p)["N"],
            "items": self.one("SELECT COUNT(*) N FROM {S}.ORDER_ITEM WHERE SALES_ORDER_CODE=%(c)s", p)["N"],
            "addr": self.one("SELECT COUNT(*) N FROM {S}.ORDER_ADDRESS WHERE SALES_ORDER_CODE=%(c)s", p)["N"],
            "raw": self.one("SELECT COUNT(*) N FROM {S}.ORDER_RAW WHERE SALES_ORDER_CODE=%(c)s", p)["N"],
        }

    def head(self, code):
        return self.one("SELECT * FROM {S}.ORDER_HEAD WHERE SALES_ORDER_CODE=%(c)s", {"c": code})

    def items(self, code):
        return self.q("SELECT * FROM {S}.ORDER_ITEM WHERE SALES_ORDER_CODE=%(c)s ORDER BY ITEM_NO", {"c": code})

    def addr(self, code):
        return self.one("SELECT * FROM {S}.ORDER_ADDRESS WHERE SALES_ORDER_CODE=%(c)s", {"c": code})

    def raw(self, load_id):
        return self.one("SELECT LOAD_ID, SALES_ORDER_CODE, VENDOR_NAME, PROCESS_STATUS, ERROR_MESSAGE, "
                        "PAYLOAD FROM {S}.ORDER_RAW WHERE LOAD_ID=%(l)s", {"l": load_id})


def code(n):
    return f"QA-{RUN}-{n}"


def order(c, **head):
    b = copy.deepcopy(SAMPLE)
    b["ET_HEAD"]["SALES_ORDER_CODE"] = c
    b["ET_HEAD"]["DISPLAY_ORDER_CODE"] = c
    b["ET_HEAD"]["ST_CD"] = "HD24"
    b["ET_HEAD"]["PICK_FROM_STORE"] = "HD24"
    b["ET_HEAD"].update(head)
    for it in b["ET_ITEM"]:
        it["ST_CD"] = "HD24"
    return b


def item(no, sku="100000000012345678", mrp=999, sale=899, disc=100, rate="2.5", val=22.48, igst=False):
    return {"ITEM_NO": no, "ITEM_SKU": sku, "ST_CD": "HD24", "MRP": mrp, "SALE_VALUE": sale, "DISCOUNT": disc,
            "CGST_RATE": "0" if igst else rate, "SGST_RATE": "0" if igst else rate,
            "IGST_RATE": str(float(rate) * 2) if igst else "0",
            "CGST_VALUE": 0 if igst else val, "SGST_VALUE": 0 if igst else val,
            "IGST_VALUE": round(val * 2, 2) if igst else 0}


class Runner:
    def __init__(self, base):
        self.base = base.rstrip("/")
        self.http = httpx.Client(timeout=120)
        self.db = DB()
        self.results = []

    def post(self, body=None, vendor="UT", key="UT", env=None, raw=None, no_env=False):
        env = env or ENV
        url = f"{self.base}/ECOMM_ORDER_POST_{vendor}" + ("" if no_env else f"?env={env}")
        headers = {"Content-Type": "application/json"}
        if key is not None:
            headers["X-API-Key"] = KEYS.get((key, ENV), key)
        content = raw if raw is not None else json.dumps(body)
        r = self.http.post(url, content=content, headers=headers)
        try:
            j = r.json()
        except ValueError:
            j = {"_text": r.text[:300]}
        return r.status_code, j

    def case(self, cid, title, fn):
        t0 = time.time()
        try:
            checks = fn()
            ok = all(c[1] for c in checks)
            detail = [f"{'PASS' if c[1] else 'FAIL'}: {c[0]}" + ("" if c[1] or len(c) < 3 else f" (got {c[2]})")
                      for c in checks]
        except Exception as e:  # a crash in a scenario is a finding too
            ok, detail = False, [f"ERROR: {type(e).__name__}: {e}"]
        self.results.append({"id": cid, "title": title, "ok": ok, "checks": detail, "secs": round(time.time() - t0, 1)})
        print(f"[{'PASS' if ok else 'FAIL'}] {cid:>4} {title}")
        for d in detail:
            if not d.startswith("PASS"):
                print("        " + d)


def eq(label, got, want):
    return (f"{label} = {want!r}", got == want, got)


# ---------------------------------------------------------------------------
# scenarios
# ---------------------------------------------------------------------------

def scenarios(R: Runner):
    db = R.db

    # ---------- 1. normal orders ----------
    def s1():
        c = code(1)
        st, j = R.post(order(c))
        cnt = db.counts(c)
        raw = db.raw(j.get("load_id"))
        h = db.head(c)
        i = db.items(c)[0]
        return [eq("HTTP", st, 201), eq("action", j.get("action"), "CREATED"),
                eq("rows head/items/addr", (cnt["head"], cnt["items"], cnt["addr"]), (1, 1, 1)),
                eq("raw status", raw and raw["PROCESS_STATUS"], "LOADED"),
                eq("date", str(h["DISPLAY_ORDER_DATE"]), "2026-07-16"),
                eq("time", str(h["DISPLAY_ORDER_TIME"]), "14:30:00"),
                eq("ITEM_NO", i["ITEM_NO"], 1), eq("CGST_RATE", str(i["CGST_RATE"]), "2.50"),
                eq("status", h["ORDER_STATUS"], "NEW"), eq("vendor", h["VENDOR_NAME"], "UT")]
    R.case("1", "Sample order as-is", s1)

    def s2():
        c = code(2)
        b = order(c)
        b["ET_ITEM"] = [item("01"), item("02", sku="SKU-2"), item("03", sku="SKU-3")]
        st, j = R.post(b)
        return [eq("HTTP", st, 201), eq("items in reply", j.get("items"), 3), eq("item rows", db.counts(c)["items"], 3)]
    R.case("2", "Order with 3 items", s2)

    def s3():
        out = []
        for n, flag in (("3a", "YES"), ("3b", "X")):
            c = code(n)
            st, _ = R.post(order(c, CASH_ON_DELIVERY=flag, PAYMENT_INSTRUMENT="COD", COD_CHARGES=25))
            h = db.head(c)
            out += [eq(f"{flag}: HTTP", st, 201), eq(f"{flag}: IS_COD", h and h["IS_COD"], True),
                    eq(f"{flag}: COD_CHARGES", h and str(h["COD_CHARGES"]), "25.00")]
        return out
    R.case("3", "COD order (YES and X)", s3)

    def s4():
        c = code(4)
        st, _ = R.post(order(c, CASH_ON_DELIVERY="NO", PAYMENT_INSTRUMENT="UPI"))
        h = db.head(c)
        return [eq("HTTP", st, 201), eq("IS_COD", h["IS_COD"], False), eq("PAYMENT", h["PAYMENT_INSTRUMENT"], "UPI")]
    R.case("4", "Prepaid / UPI", s4)

    def s5():
        c = code(5)
        b = order(c)
        b["ET_ITEM"] = [item("01", igst=True)]
        st, _ = R.post(b)
        i = db.items(c)[0]
        return [eq("HTTP", st, 201), eq("IGST_RATE", str(i["IGST_RATE"]), "5.00"),
                eq("IGST_VALUE", str(i["IGST_VALUE"]), "44.96"), eq("CGST_VALUE", str(i["CGST_VALUE"]), "0.00")]
    R.case("5", "Inter-state (IGST)", s5)

    def s6():
        c = code(6)
        b = order(c)
        del b["ET_ADD"]
        for k in ("NOTIFICATION_EMAIL", "CHANNEL", "CUSTOMER_CODE"):
            b["ET_HEAD"].pop(k, None)
        st, _ = R.post(b)
        h = db.head(c)
        return [eq("HTTP", st, 201), eq("address rows", db.counts(c)["addr"], 0),
                eq("email NULL", h["NOTIFICATION_EMAIL"], None), eq("GST NULL", h["CUSTOMER_GST_NO"], None)]
    R.case("6", "Optional fields and ET_ADD left out", s6)

    def s7():
        c = code(7)
        b = order(c)
        b["ET_ADD"].update(SHIP_TO_LATITUDE="28.4588498", SHIP_TO_LONGITUDE=77.0197426)
        st, _ = R.post(b)
        a = db.addr(c)
        return [eq("HTTP", st, 201), eq("lat", str(a["SHIP_TO_LATITUDE"]), "28.4588498"),
                eq("long", str(a["SHIP_TO_LONGITUDE"]), "77.0197426")]
    R.case("7", "Ship-to latitude / longitude", s7)

    def s8():
        c = code(8)
        st, j = R.post(order(c), vendor="GH", key="GH")
        return [eq("HTTP", st, 201), eq("reply vendor", j.get("vendor"), "GH"), eq("VENDOR_NAME", db.head(c)["VENDOR_NAME"], "GH")]
    R.case("8", "Order from GH", s8)

    # ---------- 2. re-sent / changed ----------
    def s9():
        c = code(9)
        st1, j1 = R.post(order(c))
        time.sleep(1)
        st2, j2 = R.post(order(c))
        cnt = db.counts(c)
        h = db.head(c)
        return [eq("1st HTTP", st1, 201), eq("2nd HTTP", st2, 200), eq("2nd action", j2.get("action"), "UPDATED"),
                eq("head/items", (cnt["head"], cnt["items"]), (1, 1)), eq("raw rows", cnt["raw"], 2),
                ("UPDATED_AT after CREATED_AT", h["UPDATED_AT"] > h["CREATED_AT"], (h["CREATED_AT"], h["UPDATED_AT"]))]
    R.case("9", "Same order sent twice (retry)", s9)

    def s10():
        c = code(10)
        R.post(order(c))
        b = order(c)
        b["ET_ADD"]["SHIP_TO_PHONE"] = "8888888888"
        b["ET_HEAD"]["CUSTOMER_NAME"] = "Changed Name"
        st, _ = R.post(b)
        return [eq("HTTP", st, 200), eq("phone", db.addr(c)["SHIP_TO_PHONE"], "8888888888"),
                eq("name", db.head(c)["CUSTOMER_NAME"], "Changed Name")]
    R.case("10", "Re-send with changed values", s10)

    def s11():
        c = code(11)
        b = order(c)
        b["ET_ITEM"] = [item("01"), item("02", sku="S2"), item("03", sku="S3")]
        R.post(b)
        b["ET_ITEM"] = [item("01"), item("02", sku="S2")]
        st, _ = R.post(b)
        return [eq("HTTP", st, 200), eq("item nos", [i["ITEM_NO"] for i in db.items(c)], [1, 2])]
    R.case("11", "Re-send with one item removed", s11)

    def s12():
        c = code(12)
        R.post(order(c))
        b = order(c)
        b["ET_ITEM"].append(item("02", sku="S2"))
        st, _ = R.post(b)
        return [eq("HTTP", st, 200), eq("item nos", [i["ITEM_NO"] for i in db.items(c)], [1, 2])]
    R.case("12", "Re-send with one item added", s12)

    def s13():
        c = code(13)
        R.post(order(c))
        st, j = R.post(order(c), vendor="GH", key="GH")
        raw = db.raw(j.get("load_id"))
        return [eq("HTTP", st, 409), eq("error_code", j.get("error_code"), "DUPLICATE_ORDER_CODE"),
                eq("vendor stays", db.head(c)["VENDOR_NAME"], "UT"), eq("GH raw", raw and raw["PROCESS_STATUS"], "REJECTED")]
    R.case("13", "Same order code from the other vendor", s13)

    def s14():
        c = code(14)
        R.post(order(c))
        # simulate a store accepting it (no portal action without script 02)
        db.q("UPDATE {S}.ORDER_HEAD SET ORDER_STATUS='ACCEPTED' WHERE SALES_ORDER_CODE=%(c)s", {"c": c})
        b = order(c, CUSTOMER_NAME="Late change")
        st, j = R.post(b)
        return [eq("HTTP", st, 409), eq("error_code", j.get("error_code"), "ORDER_LOCKED"),
                eq("name unchanged", db.head(c)["CUSTOMER_NAME"], "Test Customer")]
    R.case("14", "Re-send after store accepted", s14)

    # ---------- 3. bad data ----------
    def bad(cid, title, mutate, want_field, n):
        def run():
            c = code(n)
            b = order(c)
            mutate(b)
            st, j = R.post(b)
            fields = [e["field"] for e in j.get("errors", [])]
            raw = db.raw(j.get("load_id")) if j.get("load_id") else None
            look = b["ET_HEAD"].get("SALES_ORDER_CODE") or c
            return [eq("HTTP", st, 422), (f"error field {want_field}", any(want_field in f for f in fields), fields),
                    eq("no head row", db.counts(look[:50])["head"], 0),
                    eq("raw REJECTED", raw and raw["PROCESS_STATUS"], "REJECTED")]
        R.case(cid, title, run)

    bad("15", "Missing SALES_ORDER_CODE", lambda b: b["ET_HEAD"].pop("SALES_ORDER_CODE"), "ET_HEAD.SALES_ORDER_CODE", 15)
    bad("16", "No items", lambda b: b.update(ET_ITEM=[]), "ET_ITEM", 16)
    bad("17", "Item without SKU", lambda b: b["ET_ITEM"][0].pop("ITEM_SKU"), "ET_ITEM[0].ITEM_SKU", 17)
    bad("18a", "Date 16-07-2026", lambda b: b["ET_HEAD"].update(DISPLAY_ORDER_DATE="16-07-2026"), "DISPLAY_ORDER_DATE", "18a")
    bad("18b", "Date 2026/07/16", lambda b: b["ET_HEAD"].update(DISPLAY_ORDER_DATE="2026/07/16"), "DISPLAY_ORDER_DATE", "18b")
    bad("18c", "Date 20261332 (impossible)", lambda b: b["ET_HEAD"].update(DISPLAY_ORDER_DATE="20261332"), "DISPLAY_ORDER_DATE", "18c")
    bad("19", "Time 2:30 PM", lambda b: b["ET_HEAD"].update(DISPLAY_ORDER_TIME="2:30 PM"), "DISPLAY_ORDER_TIME", 19)
    bad("20", "MRP = abc", lambda b: b["ET_ITEM"][0].update(MRP="abc"), "ET_ITEM[0].MRP", 20)
    bad("21", "CASH_ON_DELIVERY = MAYBE", lambda b: b["ET_HEAD"].update(CASH_ON_DELIVERY="MAYBE"), "CASH_ON_DELIVERY", 21)
    bad("22", "ITEM_NO 01 twice", lambda b: b["ET_ITEM"].append(dict(b["ET_ITEM"][0])), "", 22)
    bad("23a", "Order code over 50 chars", lambda b: b["ET_HEAD"].update(SALES_ORDER_CODE="QA-" + "X" * 60), "SALES_ORDER_CODE", "23a")
    bad("23b", "GST number over 15 chars", lambda b: b["ET_HEAD"].update(CUSTOMER_GST_NO="29ABCDE1234F1Z5XX"), "CUSTOMER_GST_NO", "23b")
    bad("24", "MRP too big", lambda b: b["ET_ITEM"][0].update(MRP=12345678901234), "ET_ITEM[0].MRP", 24)
    bad("25", "GST rate 150", lambda b: b["ET_ITEM"][0].update(CGST_RATE="150"), "ET_ITEM[0].CGST_RATE", 25)

    def s26():
        st, j = R.post(raw='{"ET_HEAD": {"SALES_ORDER_CODE": "' + code(26) + '"')
        raw = db.raw(j.get("load_id"))
        return [eq("HTTP", st, 400), eq("error_code", j.get("error_code"), "INVALID_JSON"),
                eq("raw kept", raw is not None, True), eq("raw REJECTED", raw and raw["PROCESS_STATUS"], "REJECTED")]
    R.case("26", "Broken JSON", s26)

    # ---------- 4. variations that must be accepted ----------
    def s27():
        c = code(27)
        b = order(c)
        b["ET_ITEM"] = [item("1"), item(2, sku="S2"), item("03", sku="S3")]
        st, _ = R.post(b)
        return [eq("HTTP", st, 201), eq("item nos", [i["ITEM_NO"] for i in db.items(c)], [1, 2, 3])]
    R.case("27", "ITEM_NO as 1 / 2 / 03", s27)

    def s28():
        c = code(28)
        b = order(c)
        b["ET_ITEM"] = [item("01", rate=2.5), item("02", sku="S2", rate="2.50")]
        st, _ = R.post(b)
        return [eq("HTTP", st, 201), eq("rates", [str(i["CGST_RATE"]) for i in db.items(c)], ["2.50", "2.50"])]
    R.case("28", "Rates as number 2.5 and text 2.50", s28)

    def s29():
        c = code(29)
        b = order(c, NOTIFICATION_MOBILE=9876543210)
        b["ET_ADD"].update(SHIP_TO_PINCODE=201301, SHIP_TO_PHONE=9876543210)
        st, _ = R.post(b)
        a = db.addr(c)
        return [eq("HTTP", st, 201), eq("pincode", a["SHIP_TO_PINCODE"], "201301"),
                eq("phone", a["SHIP_TO_PHONE"], "9876543210"), eq("mobile", db.head(c)["NOTIFICATION_MOBILE"], "9876543210")]
    R.case("29", "Pincode / phone sent as numbers", s29)

    def s30():
        c = code(30)
        st, _ = R.post(order(c, DISPLAY_ORDER_TIME="93000"))
        return [eq("HTTP", st, 201), eq("time", str(db.head(c)["DISPLAY_ORDER_TIME"]), "09:30:00")]
    R.case("30", "Time 93000 (no leading zero)", s30)

    def s31():
        c = code(31)
        st, _ = R.post(order(c, CUSTOMER_GST_NO="   ", CHANNEL=""))
        h = db.head(c)
        return [eq("HTTP", st, 201), eq("GST", h["CUSTOMER_GST_NO"], None), eq("CHANNEL", h["CHANNEL"], None)]
    R.case("31", "Blank strings become NULL", s31)

    def s32():
        c = code(32)
        b = order(c)
        b["ET_ITEM"] = b["ET_ITEM"][0]
        st, _ = R.post(b)
        return [eq("HTTP", st, 201), eq("item rows", db.counts(c)["items"], 1)]
    R.case("32", "ET_ITEM as single object", s32)

    def s33():
        c = code(33)
        b = order(c)
        b["ET_HEAD"], b["ET_ADD"] = [b["ET_HEAD"]], [b["ET_ADD"]]
        st, _ = R.post(b)
        cnt = db.counts(c)
        return [eq("HTTP", st, 201), eq("head/addr", (cnt["head"], cnt["addr"]), (1, 1))]
    R.case("33", "ET_HEAD / ET_ADD wrapped in a list", s33)

    def s34():
        c = code(34)
        b = order(c, VENDOR_NAME="GH", CUSTOM_FIELD_NAME1="GIFT_MSG", UNAME="SOMEONE")
        b["EXTRA_BLOCK"] = {"x": 1}
        st, j = R.post(b)
        raw = db.raw(j.get("load_id"))
        payload = json.loads(raw["PAYLOAD"]) if raw else {}
        return [eq("HTTP", st, 201), eq("vendor from key", db.head(c)["VENDOR_NAME"], "UT"),
                eq("extra kept in raw", payload.get("ET_HEAD", {}).get("CUSTOM_FIELD_NAME1"), "GIFT_MSG")]
    R.case("34", "Unknown fields + VENDOR_NAME=GH on UT call", s34)

    # ---------- 5. security / URL ----------
    def sec(cid, title, n, want_status, **kw):
        def run():
            c = code(n)
            st, j = R.post(order(c), **kw)
            return [eq("HTTP", st, want_status), eq("nothing saved (raw rows)", db.counts(c)["raw"], 0)]
        R.case(cid, title, run)

    sec("35", "No API key", 35, 401, key=None)
    sec("36", "Wrong API key", 36, 401, key="not-a-real-key")
    sec("37", "UT key on GH address", 37, 401, vendor="GH", key="UT")
    sec("38", "env=prd (not switched on)", 38, 400, env="prd")
    sec("39", "env missing", 39, 422, no_env=True)
    sec("39b", "Lower-case vendor in URL (ecomm_order_post_ut)", "39b", 404, vendor="ut")

    def s40():
        c = code(40)
        b = order(c)
        b["PADDING"] = "x" * (CFG.max_body_bytes + 10)
        st, j = R.post(b)
        return [eq("HTTP", st, 413), eq("nothing saved", db.counts(c)["raw"], 0)]
    R.case("40", "Body over 1 MB", s40)

    # ---------- 6. concurrency ----------
    def s42():
        c = code(42)
        out = []
        def go():
            out.append(R.post(order(c)))
        ts = [threading.Thread(target=go) for _ in range(2)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        cnt = db.counts(c)
        return [("both succeeded", all(s in (200, 201) for s, _ in out), [s for s, _ in out]),
                ("actions", True, sorted(j.get("action") for _, j in out)),
                eq("head rows", cnt["head"], 1), eq("item rows", cnt["items"], 1)]
    R.case("42", "Same new order posted twice at the same moment", s42)

    # ---------- 7. accepted today, maybe shouldn't be ----------
    def gap(cid, title, n, mutate):
        def run():
            c = code(n)
            b = order(c)
            mutate(b)
            st, j = R.post(b)
            return [("accepted (HTTP 201)", st == 201, (st, j.get("error_code"), [e["field"] for e in j.get("errors", [])]))]
        R.case(cid, title, run)

    gap("G1", "Unknown store code XXXX", "G1", lambda b: b["ET_HEAD"].update(ST_CD="XXXX"))
    gap("G2", "Sale value > MRP", "G2", lambda b: b["ET_ITEM"][0].update(MRP=500, SALE_VALUE=899))
    gap("G3", "DISCOUNT != MRP - sale", "G3", lambda b: b["ET_ITEM"][0].update(DISCOUNT=500))
    gap("G4", "GST value != sale x rate", "G4", lambda b: b["ET_ITEM"][0].update(CGST_VALUE=99, SGST_VALUE=99))
    gap("G5", "0% rate but GST charged", "G5", lambda b: b["ET_ITEM"][0].update(CGST_RATE="0", SGST_RATE="0"))
    gap("G6", "Negative MRP / sale value", "G6", lambda b: b["ET_ITEM"][0].update(MRP=-999, SALE_VALUE=-899))
    gap("G7", "Phone 'abc', pincode '12', bad email", "G7",
        lambda b: b["ET_ADD"].update(SHIP_TO_PHONE="abc", SHIP_TO_PINCODE="12", SHIP_TO_EMAIL="not-an-email"))
    gap("G8", "Same SKU on two lines", "G8", lambda b: b["ET_ITEM"].append(item("02")))
    gap("G9", "Order date far in the future", "G9", lambda b: b["ET_HEAD"].update(DISPLAY_ORDER_DATE="20301231"))
    gap("G10", "Order date 10 years old", "G10", lambda b: b["ET_HEAD"].update(DISPLAY_ORDER_DATE="20161231"))
    gap("G11", "No ST_CD at all", "G11", lambda b: [b["ET_HEAD"].pop("ST_CD"), b["ET_HEAD"].pop("PICK_FROM_STORE")])
    gap("G12", "Payment COD but CASH_ON_DELIVERY=NO", "G12",
        lambda b: b["ET_HEAD"].update(PAYMENT_INSTRUMENT="COD", CASH_ON_DELIVERY="NO"))
    gap("G13", "Item ST_CD different from header ST_CD", "G13", lambda b: b["ET_ITEM"][0].update(ST_CD="HU95"))
    gap("G14", "Quantity: same SKU, no qty field exists", "G14", lambda b: b["ET_ITEM"][0].update(QTY=3))
    gap("G15", "Order code with spaces / special chars", "G15",
        lambda b: b["ET_HEAD"].update(SALES_ORDER_CODE=f"QA {RUN} #15/'x'"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:8010")
    ap.add_argument("--env", default="dev")
    args = ap.parse_args()
    global ENV, SCHEMA
    ENV, SCHEMA = args.env.lower(), CFG.env_schemas[args.env.lower()]
    if ("UT", ENV) not in KEYS or ("GH", ENV) not in KEYS:
        sys.exit(f"VENDOR_API_KEYS in .env needs UT.{ENV} and GH.{ENV} keys")
    R = Runner(args.base)
    print(f"Run id {RUN} -> order codes QA-{RUN}-*  in PostgreSQL {SCHEMA.lower()}\n")
    t0 = time.time()
    scenarios(R)
    passed = sum(r["ok"] for r in R.results)
    print(f"\n{passed}/{len(R.results)} passed in {time.time() - t0:.0f}s")
    out = Path(__file__).with_name(f"qa_live_report_{ENV}.json")
    out.write_text(json.dumps({"run": RUN, "schema": SCHEMA, "results": R.results}, indent=2, default=str))
    print(f"report: {out}")


if __name__ == "__main__":
    main()
