"""All PostgreSQL SQL for receiving vendor orders.

save_raw     -> ORDER_RAW, its own statement, so the JSON is kept even if
                the order itself fails later.
upsert_order -> ORDER_HEAD + ORDER_ITEM + ORDER_ADDRESS in ONE transaction:
                all saved, or nothing saved.

Every write is an INSERT ... ON CONFLICT on the key: a re-sent order updates
the existing rows instead of adding copies. The transaction first takes a lock
on the order code (pg_advisory_xact_lock), so two copies of the same order
posted at once run one after the other - also when the order is brand new
and there is no row yet to lock.
"""
from __future__ import annotations

import logging
from typing import Protocol

from app.db import NOW, dict_rows, run, schema_of
from app.models import OrderAddress, OrderHead, OrderItem, VendorOrder

log = logging.getLogger("v2dispatch.repository")

# Statuses a re-sent order may still overwrite. Once a store has started
# work (ACCEPTED and beyond) the vendor can no longer change the order.
EDITABLE_STATUSES = ("NEW",)


class OrderConflict(Exception):
    """The order can't be saved because of what is already stored."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class OrderRepository(Protocol):
    def save_raw(self, schema: str, load_id: str, vendor: str, order_code: str | None,
                 payload_text: str, is_json: bool) -> None: ...

    def mark_raw(self, schema: str, load_id: str, status: str, error: str | None = None) -> None: ...

    def upsert_order(self, schema: str, order: VendorOrder, vendor: str, load_id: str) -> str:
        """Returns 'CREATED' or 'UPDATED'. Raises OrderConflict."""
        ...

    def ping(self) -> None: ...


# ---------------------------------------------------------------------------
# Column lists with PostgreSQL types. Values are cast explicitly so dates,
# times and decimals land in the right type.
# ---------------------------------------------------------------------------

TEXT = "TEXT"

HEAD_COLS: dict[str, str] = {
    "SALES_ORDER_CODE": TEXT, "DISPLAY_ORDER_CODE": TEXT, "ST_CD": TEXT,
    "DISPLAY_ORDER_DATE": "DATE", "DISPLAY_ORDER_TIME": "TIME(0)",
    "CUSTOMER_CODE": TEXT, "CUSTOMER_NAME": TEXT, "CUSTOMER_GST_NO": TEXT,
    "CHANNEL": TEXT, "NOTIFICATION_EMAIL": TEXT, "NOTIFICATION_MOBILE": TEXT,
    "CASH_ON_DELIVERY": TEXT, "IS_COD": "BOOLEAN", "PAYMENT_INSTRUMENT": TEXT,
    "SHIPPING_CHARGES": "DECIMAL(12,2)", "GIFTWRAP_CHARGES": "DECIMAL(12,2)", "COD_CHARGES": "DECIMAL(12,2)",
    "PICK_FROM_STORE": TEXT, "PREIMIMIM_DELIVERY": TEXT,
    "VENDOR_NAME": TEXT, "LAST_LOAD_ID": TEXT,
}

ITEM_COLS: dict[str, str] = {
    "SALES_ORDER_CODE": TEXT, "ITEM_NO": "INT", "ITEM_SKU": TEXT, "ST_CD": TEXT,
    "MRP": "DECIMAL(12,2)", "SALE_VALUE": "DECIMAL(12,2)", "DISCOUNT": "DECIMAL(12,2)",
    "SHIPPING_CHARGES": "DECIMAL(12,2)",
    "CGST_RATE": "DECIMAL(5,2)", "SGST_RATE": "DECIMAL(5,2)", "IGST_RATE": "DECIMAL(5,2)",
    "CGST_VALUE": "DECIMAL(12,2)", "SGST_VALUE": "DECIMAL(12,2)", "IGST_VALUE": "DECIMAL(12,2)",
    "LAST_LOAD_ID": TEXT,
}

ADDRESS_COLS: dict[str, str] = {"SALES_ORDER_CODE": TEXT}
for _f, _info in OrderAddress.model_fields.items():
    ADDRESS_COLS[_f] = "DECIMAL(10,7)" if _f.endswith(("LATITUDE", "LONGITUDE")) else TEXT
ADDRESS_COLS["LAST_LOAD_ID"] = TEXT


def build_upsert(table: str, cols: dict[str, str], keys: tuple[str, ...],
                 insert_only: dict[str, str] | None = None) -> str:
    """INSERT ... ON CONFLICT for one row given as %(NAME)s parameters.

    insert_only: extra columns set only when the row is new (e.g. status).
    On update, every column in `cols` except the keys is overwritten and
    UPDATED_AT is refreshed. Columns not listed (ORDER_STATUS,
    ASSIGNED_STORE, ITEM_STATUS ...) are never touched by a re-send.
    """
    insert_only = insert_only or {}
    ins_cols = ", ".join(list(cols) + list(insert_only))
    ins_vals = ",\n    ".join([f"CAST(%({c})s AS {t})" for c, t in cols.items()] + list(insert_only.values()))
    upd = ",\n    ".join([f"{c} = EXCLUDED.{c}" for c in cols if c not in keys] + [f"UPDATED_AT = {NOW}"])
    return (
        f"INSERT INTO {table} ({ins_cols})\nVALUES (\n    {ins_vals}\n)\n"
        f"ON CONFLICT ({', '.join(keys)}) DO UPDATE SET\n    {upd}"
    )


def head_params(h: OrderHead, vendor: str, load_id: str) -> dict:
    p = {c: getattr(h, c, None) for c in HEAD_COLS}
    p["IS_COD"] = h.is_cod
    p["VENDOR_NAME"] = vendor
    p["LAST_LOAD_ID"] = load_id
    return p


def item_params(code: str, it: OrderItem, load_id: str) -> dict:
    p = {c: getattr(it, c, None) for c in ITEM_COLS}
    p["SALES_ORDER_CODE"] = code
    p["LAST_LOAD_ID"] = load_id
    return p


def address_params(code: str, a: OrderAddress, load_id: str) -> dict:
    p = {c: getattr(a, c, None) for c in ADDRESS_COLS}
    p["SALES_ORDER_CODE"] = code
    p["LAST_LOAD_ID"] = load_id
    return p


class PgRepository:
    def __init__(self, pool):
        self._pool = pool

    @staticmethod
    def _t(schema: str, table: str) -> str:
        # schema = target "database.schema"; unquoted, so ORDER_HEAD is order_head
        return f"{schema_of(schema)}.{table}"

    # ---------- ORDER_RAW ----------

    def save_raw(self, schema, load_id, vendor, order_code, payload_text, is_json):
        # stored as text exactly as received, valid JSON or not
        sql = (
            f"INSERT INTO {self._t(schema, 'ORDER_RAW')} "
            "(LOAD_ID, SALES_ORDER_CODE, VENDOR_NAME, PAYLOAD) "
            "VALUES (%(id)s, %(code)s, %(vendor)s, %(payload)s)"
        )
        params = {"id": load_id, "code": (order_code or None) and order_code[:50],
                  "vendor": vendor, "payload": payload_text.replace("\x00", "")}  # PostgreSQL text can't hold NUL
        with self._pool.connection(schema) as conn:
            run(conn.cursor(), sql, params)

    def mark_raw(self, schema, load_id, status, error=None):
        sql = (
            f"UPDATE {self._t(schema, 'ORDER_RAW')} "
            "SET PROCESS_STATUS = %(s)s, ERROR_MESSAGE = %(e)s WHERE LOAD_ID = %(id)s"
        )
        with self._pool.connection(schema) as conn:
            run(conn.cursor(), sql, {"s": status, "e": (error or None) and error[:2000], "id": load_id})

    def get_raw(self, schema, load_id) -> dict | None:
        with self._pool.connection(schema) as conn:
            got = dict_rows(run(conn.cursor(),
                                f"SELECT LOAD_ID, VENDOR_NAME, PAYLOAD, PROCESS_STATUS FROM {self._t(schema, 'ORDER_RAW')} "
                                "WHERE LOAD_ID = %(id)s", {"id": load_id}))
        return got[0] if got else None

    # ---------- order tables ----------

    def upsert_order(self, schema, order, vendor, load_id):
        head_t = self._t(schema, "ORDER_HEAD")
        item_t = self._t(schema, "ORDER_ITEM")
        addr_t = self._t(schema, "ORDER_ADDRESS")
        code = order.ET_HEAD.SALES_ORDER_CODE

        with self._pool.transaction(schema) as cur:
            # a second copy of this order waits here until the first one is
            # committed, then sees it as existing (works before the row exists)
            run(cur, "SELECT pg_advisory_xact_lock(hashtextextended(%(k)s, 0))",
                {"k": f"{schema.lower()}.order_head.{code}"})
            existing = run(
                cur,
                f"SELECT VENDOR_NAME, ORDER_STATUS FROM {head_t} WHERE SALES_ORDER_CODE = %(c)s FOR UPDATE",
                {"c": code},
            ).fetchall()
            for other_vendor, status in existing:
                if other_vendor != vendor:
                    raise OrderConflict(
                        "DUPLICATE_ORDER_CODE",
                        f"order {code} already exists for another vendor",
                    )
                if status not in EDITABLE_STATUSES:
                    raise OrderConflict(
                        "ORDER_LOCKED",
                        f"order {code} is already {status} at the store and can't be changed",
                    )
            action = "UPDATED" if existing else "CREATED"

            run(cur,
                build_upsert(head_t, HEAD_COLS, ("SALES_ORDER_CODE",),
                             insert_only={"ORDER_STATUS": "'NEW'"}),
                head_params(order.ET_HEAD, vendor, load_id))

            for it in order.ET_ITEM:
                run(cur,
                    build_upsert(item_t, ITEM_COLS, ("SALES_ORDER_CODE", "ITEM_NO"),
                                 insert_only={"ITEM_STATUS": "'NEW'"}),
                    item_params(code, it, load_id))
            # lines the vendor dropped on a re-send (only possible while NEW)
            run(cur, f"DELETE FROM {item_t} WHERE SALES_ORDER_CODE = %(c)s AND NOT (ITEM_NO = ANY(%(keep)s))",
                {"c": code, "keep": [int(it.ITEM_NO) for it in order.ET_ITEM]})

            if order.ET_ADD is not None:
                run(cur, build_upsert(addr_t, ADDRESS_COLS, ("SALES_ORDER_CODE",)),
                    address_params(code, order.ET_ADD, load_id))
            return action

    def ping(self):
        with self._pool.connection() as conn:
            conn.execute("SELECT 1").fetchall()
