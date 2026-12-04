"""The vendor order JSON (ET_HEAD / ET_ADD / ET_ITEM) and its clean-up rules.

The models accept what vendors actually send today (numbers as text such
as "2.5", dates like "20260716", ITEM_NO "01", COD flags X / YES / NO,
pincodes sent as numbers) and turn them into proper types.

Fields we don't know are ignored here; they are still kept in ORDER_RAW.
VENDOR_NAME and UNAME in the JSON are ignored on purpose: the vendor is
taken from the API key.
"""
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator


# ---------- value clean-up helpers ----------

def blank_to_none(v: Any) -> Any:
    if isinstance(v, str):
        v = v.strip()
        return v or None
    return v


def to_text(v: Any) -> str | None:
    v = blank_to_none(v)
    if v is None or isinstance(v, str):
        return v
    if isinstance(v, bool):
        raise ValueError("expected text, got true/false")
    if isinstance(v, float) and v.is_integer():
        return str(int(v))  # 201301.0 -> "201301"
    if isinstance(v, (int, float, Decimal)):
        return str(v)
    raise ValueError(f"expected text, got {type(v).__name__}")


def to_decimal(v: Any) -> Decimal | None:
    v = blank_to_none(v)
    if v is None:
        return None
    if isinstance(v, bool):
        raise ValueError("expected a number, got true/false")
    try:
        d = Decimal(str(v))
    except InvalidOperation:
        raise ValueError(f"not a number: {v!r}")
    if not d.is_finite():
        raise ValueError(f"not a number: {v!r}")
    return d


def to_date(v: Any) -> date | None:
    v = blank_to_none(v)
    if v is None or isinstance(v, date):
        return v
    s = str(v)
    for fmt in ("%Y%m%d", "%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    raise ValueError(f"date must be YYYYMMDD, got {v!r}")


def to_time(v: Any) -> time | None:
    v = blank_to_none(v)
    if v is None or isinstance(v, time):
        return v
    s = str(v)
    if s.isdigit() and len(s) <= 6:
        s = s.zfill(6)  # 93000 -> 093000
    for fmt in ("%H%M%S", "%H:%M:%S", "%H:%M"):
        try:
            return datetime.strptime(s, fmt).time()
        except ValueError:
            pass
    raise ValueError(f"time must be HHMMSS, got {v!r}")


def to_item_no(v: Any) -> int:
    v = blank_to_none(v)
    if isinstance(v, bool) or v is None:
        raise ValueError("ITEM_NO is required")
    try:
        d = Decimal(str(v))
    except InvalidOperation:
        raise ValueError(f"ITEM_NO must be a number, got {v!r}")
    if d != d.to_integral_value():
        raise ValueError(f"ITEM_NO must be a whole number, got {v!r}")
    return int(d)  # "01" -> 1


def cod_flag(v: str | None) -> bool | None:
    """Vendors send X, YES, NO or blank. X and YES mean cash on delivery."""
    if v is None:
        return None
    s = v.upper()
    if s in ("X", "YES", "Y", "TRUE", "1"):
        return True
    if s in ("NO", "N", "FALSE", "0"):
        return False
    raise ValueError(f"CASH_ON_DELIVERY must be X / YES / NO, got {v!r}")


Text = Annotated[str | None, BeforeValidator(to_text)]
ReqText = Annotated[str, BeforeValidator(to_text)]
Num = Annotated[Decimal | None, BeforeValidator(to_decimal)]
Day = Annotated[date | None, BeforeValidator(to_date)]
Clock = Annotated[time | None, BeforeValidator(to_time)]


def _money(**kw):
    # DECIMAL(12,2) in the database
    return Field(default=None, max_digits=12, decimal_places=2, **kw)


def _rate():
    # DECIMAL(5,2) in the database
    return Field(default=None, max_digits=5, decimal_places=2, ge=0, le=100)


def _coord():
    # DECIMAL(10,7) in the database
    return Field(default=None, max_digits=10, decimal_places=7, ge=-180, le=180)


class _VendorModel(BaseModel):
    model_config = ConfigDict(extra="ignore")


# ---------- ET_HEAD ----------

class OrderHead(_VendorModel):
    SALES_ORDER_CODE: ReqText = Field(min_length=1, max_length=50)
    DISPLAY_ORDER_CODE: Text = Field(default=None, max_length=50)
    ST_CD: Text = Field(default=None, max_length=10)
    DISPLAY_ORDER_DATE: Day = None
    DISPLAY_ORDER_TIME: Clock = None
    CUSTOMER_CODE: Text = Field(default=None, max_length=50)
    CUSTOMER_NAME: Text = Field(default=None, max_length=200)
    CUSTOMER_GST_NO: Text = Field(default=None, max_length=15)
    CHANNEL: Text = Field(default=None, max_length=20)
    NOTIFICATION_EMAIL: Text = Field(default=None, max_length=200)
    NOTIFICATION_MOBILE: Text = Field(default=None, max_length=20)
    CASH_ON_DELIVERY: Text = Field(default=None, max_length=5)
    PAYMENT_INSTRUMENT: Text = Field(default=None, max_length=20)
    SHIPPING_CHARGES: Num = _money()
    GIFTWRAP_CHARGES: Num = _money()
    COD_CHARGES: Num = _money()
    PICK_FROM_STORE: Text = Field(default=None, max_length=10)
    PREIMIMIM_DELIVERY: Text = Field(default=None, max_length=5)

    @field_validator("CASH_ON_DELIVERY")
    @classmethod
    def _cod_ok(cls, v: str | None) -> str | None:
        cod_flag(v)  # raises on unknown values
        return v.upper() if v else v

    @property
    def is_cod(self) -> bool | None:
        return cod_flag(self.CASH_ON_DELIVERY)


# ---------- ET_ITEM ----------

class OrderItem(_VendorModel):
    ITEM_NO: Annotated[int, BeforeValidator(to_item_no)] = Field(ge=1, le=999999)
    ITEM_SKU: ReqText = Field(min_length=1, max_length=40)
    ST_CD: Text = Field(default=None, max_length=10)
    MRP: Num = _money()
    SALE_VALUE: Num = _money()
    DISCOUNT: Num = _money()
    SHIPPING_CHARGES: Num = _money()
    CGST_RATE: Num = _rate()
    SGST_RATE: Num = _rate()
    IGST_RATE: Num = _rate()
    CGST_VALUE: Num = _money()
    SGST_VALUE: Num = _money()
    IGST_VALUE: Num = _money()


# ---------- ET_ADD ----------

class OrderAddress(_VendorModel):
    BILL_TO_NAME1: Text = Field(default=None, max_length=200)
    BILL_TO_NAME2: Text = Field(default=None, max_length=200)
    BILL_TO_ADDRESSLINE1: Text = Field(default=None, max_length=500)
    BILL_TO_ADDRESSLINE2: Text = Field(default=None, max_length=500)
    BILL_TO_LATITUDE: Num = _coord()
    BILL_TO_LONGITUDE: Num = _coord()
    BILL_TO_CITY: Text = Field(default=None, max_length=100)
    BILL_TO_STATE: Text = Field(default=None, max_length=100)
    BILL_TO_COUNTRY: Text = Field(default=None, max_length=50)
    BILL_TO_PINCODE: Text = Field(default=None, max_length=10)
    BILL_TO_PHONE: Text = Field(default=None, max_length=20)
    BILL_TO_EMAIL: Text = Field(default=None, max_length=200)
    SHIP_TO_NAME: Text = Field(default=None, max_length=200)
    SHIP_TO_NAME1: Text = Field(default=None, max_length=200)
    SHIP_TO_ADDRESSLINE1: Text = Field(default=None, max_length=500)
    SHIP_TO_ADDRESSLINE2: Text = Field(default=None, max_length=500)
    SHIP_TO_LATITUDE: Num = _coord()
    SHIP_TO_LONGITUDE: Num = _coord()
    SHIP_TO_CITY: Text = Field(default=None, max_length=100)
    SHIP_TO_STATE: Text = Field(default=None, max_length=100)
    SHIP_TO_COUNTRY: Text = Field(default=None, max_length=50)
    SHIP_TO_PINCODE: Text = Field(default=None, max_length=10)
    SHIP_TO_PHONE: Text = Field(default=None, max_length=20)
    SHIP_TO_EMAIL: Text = Field(default=None, max_length=200)


# ---------- whole POST body ----------

class VendorOrder(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ET_HEAD: OrderHead
    ET_ADD: OrderAddress | None = None
    ET_ITEM: list[OrderItem] = Field(min_length=1, max_length=500)

    @model_validator(mode="before")
    @classmethod
    def _shape(cls, data: Any) -> Any:
        """A one-record table may arrive as an object, and a structure as a
        one-element list. Accept both."""
        if not isinstance(data, dict):
            return data
        data = dict(data)
        for key in ("ET_HEAD", "ET_ADD"):
            v = data.get(key)
            if isinstance(v, list):
                if len(v) > 1:
                    raise ValueError(f"{key} must hold one record, got {len(v)}")
                data[key] = v[0] if v else None
        if isinstance(data.get("ET_ITEM"), dict):
            data["ET_ITEM"] = [data["ET_ITEM"]]
        return data

    @model_validator(mode="after")
    def _items_unique(self) -> "VendorOrder":
        seen: set[int] = set()
        for it in self.ET_ITEM:
            if it.ITEM_NO in seen:
                raise ValueError(f"ITEM_NO {it.ITEM_NO} appears twice in ET_ITEM")
            seen.add(it.ITEM_NO)
        return self
