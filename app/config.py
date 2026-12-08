"""Settings read from environment variables (or a local .env file).

The e-com order tables live in PostgreSQL (DATABASE_URL). The MPOS side
(mpos/) keeps its own settings in mpos/config.py.
"""
import os
import re
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")


def _env(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    return value if value not in ("", None) else default


def _ident(name: str, value: str) -> str:
    if not _IDENT.match(value):
        raise ValueError(f"{name} must be a plain schema name, got {value!r}")
    return value


def _table(name: str, value: str) -> str:
    """schema.table (or db.schema.table) made of plain names only."""
    parts = value.split(".")
    if not 1 <= len(parts) <= 3 or not all(_IDENT.match(p) for p in parts):
        raise ValueError(f"{name} must look like schema.table, got {value!r}")
    return value


def parse_env_schemas(raw: str | None) -> dict[str, str]:
    """ENV_SCHEMAS="dev=main.ecom;test=test.ecom"  ->  {"dev": "main.ecom", "test": "test.ecom"}.

    The ?env= value on the URL picks the database and schema ("database.schema";
    a bare "schema" uses the database in DATABASE_URL). Only listed envs are
    accepted, so production stays closed until a 'prd=...' entry is added.
    """
    out: dict[str, str] = {}
    for part in (raw or "").split(";"):
        part = part.strip()
        if not part:
            continue
        env, sep, schema = part.partition("=")
        env = env.strip().lower()
        if not sep or not env:
            raise ValueError("ENV_SCHEMAS must look like 'dev=main.ecom'")
        parts = schema.strip().split(".")
        if not 1 <= len(parts) <= 2:
            raise ValueError(f"ENV_SCHEMAS value must be schema or database.schema, got {schema!r}")
        out[env] = ".".join(_ident("ENV_SCHEMAS", p) for p in parts)
    return out


def parse_vendor_keys(raw: str | None) -> dict[str, tuple[str, str]]:
    """VENDOR_API_KEYS="UT.dev=k1;GH.dev=k2;UT.prd=k3"  ->  {key: (vendor, env)}.

    Each key works for one vendor in one env only, so a test key can never
    write to production and UT's key can never post as GH.
    """
    keys: dict[str, tuple[str, str]] = {}
    for part in (raw or "").split(";"):
        part = part.strip()
        if not part:
            continue
        who, sep, key = part.partition("=")
        vendor, dot, env = who.strip().partition(".")
        vendor, env, key = vendor.strip().upper(), env.strip().lower(), key.strip()
        if not sep or not dot or not vendor or not env or not key:
            raise ValueError("VENDOR_API_KEYS must look like 'UT.dev=key1;GH.dev=key2'")
        if not _IDENT.match(vendor):
            raise ValueError(f"bad vendor name in VENDOR_API_KEYS: {vendor!r}")
        if key in keys:
            raise ValueError("the same API key is used twice in VENDOR_API_KEYS")
        keys[key] = (vendor, env)
    return keys


@dataclass(frozen=True)
class Settings:
    # PostgreSQL connection, e.g. postgresql://ecom_app:<password>@localhost:5432/ecom
    database_url: str | None = field(default_factory=lambda: _env("DATABASE_URL"))
    db_pool_size: int = field(default_factory=lambda: int(_env("DB_POOL_SIZE", "4")))

    # Store names for the portal: table with ST_CD, ST_FULL_NM, STATE
    # (a copy in schema master of each database, made by tools/pg_migrate.py)
    store_master: str = field(default_factory=lambda: _table("STORE_MASTER", _env("STORE_MASTER", "master.STORE_PLANT_MASTER")))

    # ?env= value -> database.schema of the order tables. Production is not listed yet.
    env_schemas: dict[str, str] = field(
        default_factory=lambda: parse_env_schemas(_env("ENV_SCHEMAS", "dev=main.ecom;test=test.ecom"))
    )

    # One API key per vendor per env: {key: (vendor, env)}
    vendor_keys: dict[str, tuple[str, str]] = field(
        default_factory=lambda: parse_vendor_keys(_env("VENDOR_API_KEYS"))
    )

    # Envs where the dummy store portal (/portal) is allowed. Never add prd:
    # the portal has no store login yet.
    portal_envs: frozenset[str] = field(
        default_factory=lambda: frozenset(
            e.strip().lower() for e in (_env("PORTAL_ENVS", "dev,test") or "").split(",") if e.strip()
        )
    )

    # Your own order API (e.g. on Azure), used only by the /simulator "Azure" mode.
    # {vendor} and {env} are filled in, e.g. https://host/ECOMM_ORDER_POST_{vendor}?env={env}
    azure_order_url: str | None = field(default_factory=lambda: _env("AZURE_ORDER_URL"))
    # Optional key header for that API; leave AZURE_API_KEY empty if it needs none.
    azure_key_header: str = field(default_factory=lambda: _env("AZURE_API_KEY_HEADER", "X-API-Key"))
    azure_api_key: str | None = field(default_factory=lambda: _env("AZURE_API_KEY"))

    # Let other PCs on the office network (private IPs only) use /simulator.
    # It sends orders with the vendor keys from this file, so leave it off unless sharing.
    sim_share_lan: bool = field(default_factory=lambda: (_env("SIM_SHARE_LAN", "no") or "").lower() in ("1", "yes", "true"))

    max_body_bytes: int = field(default_factory=lambda: int(_env("MAX_BODY_BYTES", str(1024 * 1024))))


settings = Settings()
