"""All settings in one place. Values come from the environment, normally via the
.env file in the project root (see .env.example); the defaults are server 28 / datav2.

Never commit .env - it holds the database password.
"""
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]  # project root: mpos/config.py -> ..
load_dotenv(ROOT / ".env")


def _env(name: str, default: str = "") -> str:
    """An empty value in .env (e.g. 'SNOWFLAKE_SCHEMA=') means: use the default."""
    return os.environ.get(name) or default


@dataclass(frozen=True)
class Settings:
    db_server: str = _env("SQL28_SERVER", "192.168.151.28")
    db_port: int = int(_env("SQL28_PORT", "1433"))
    db_name: str = _env("SQL28_DATABASE", "datav2")
    db_user: str = _env("SQL28_USER", "ssis_new")
    db_password: str = _env("SQL28_PWD", "")
    db_driver: str = _env("SQL28_DRIVER", "ODBC Driver 18 for SQL Server")

    # Snowflake: where site users and the authentication history are stored
    sf_account: str = _env("SNOWFLAKE_ACCOUNT", "")
    sf_user: str = _env("SNOWFLAKE_USER", "")
    sf_password: str = _env("SNOWFLAKE_PASSWORD", "")  # used only if no private key is set
    # Key-pair authentication (preferred): path to the .p8 private key, and its passphrase if encrypted
    sf_private_key_path: str = _env("SNOWFLAKE_PRIVATE_KEY_PATH", "")
    sf_private_key_passphrase: str = _env("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE", "")
    sf_role: str = _env("SNOWFLAKE_ROLE", "")
    sf_warehouse: str = _env("SNOWFLAKE_WAREHOUSE", "")
    sf_database: str = _env("SNOWFLAKE_DATABASE", "V2RETAIL")
    sf_schema: str = _env("SNOWFLAKE_SCHEMA", "BRONZE")

    # Site login. The built-in "admin" account's password lives only here, not in Snowflake.
    admin_username: str = "admin"
    admin_password: str = _env("MPOS_ADMIN_PASSWORD", "")
    secret_key: str = _env("MPOS_SECRET_KEY", "")  # signs session cookies
    # Pre-filled temporary password for new users / resets; admin chooses whether it must be changed at first login
    default_user_password: str = _env("MPOS_DEFAULT_PASSWORD", "")
    session_hours: int = int(_env("MPOS_SESSION_HOURS", "8"))
    max_failed_logins: int = 5          # per username ...
    lockout_minutes: int = 15           # ... within this many minutes locks the login this long

    root: Path = ROOT
    frontend_dist: Path = ROOT / "mpos-frontend" / "dist"
    sql_dir: Path = ROOT / "sql"
    output_dir: Path = ROOT / "output"  # where the command-line export writes slip files


settings = Settings()
