# V2 Dispatch API + MPOS portal

One server (`app.main`, port 8010) for two things:

- **V2 Dispatch** – receives e-commerce orders from the portal vendors (UT, GH) and saves them
  in PostgreSQL on server 24 (pgAdmin: `v2_central`): database `main` = dev, `test` = test, schema `ecom` in each.
  Moved from SQL Server DataV2 on 8-Dec-2026; `tools/pg_migrate.py` copied the old rows.
- **MPOS portal** at `http://localhost:8010/` – the MPOS Collection app (brought in from
  `abhayryad/MPOS-Collection`): Sale Posting Download, Reports, mPOS Devices, Admin, and the
  **E-com Orders** tab, where stores accept, bill in MPOS and deliver the vendor orders above.
  Backend in `mpos/`, React frontend in `mpos-frontend/`.

## One portal

| Path | What |
|---|---|
| `/` | MPOS portal (built React app from `mpos-frontend/dist`); login required |
| `/api/auth`, `/api/admin`, `/api/meta`, `/api/data`, `/api/slip*`, `/api/reports`, `/api/devices`, `/api/device` | MPOS APIs (`mpos/api/`) |
| `/portal/api/*` | Store actions on e-com orders – used by the portal's E-com tab and the old `/portal` page |
| `/ECOMM_ORDER_POST_{vendor}`, `/api/v1/*` | Vendor order intake and REST API (API key) |
| `/portal`, `/client`, `/simulator`, `/docs` | Older test pages and the API docs |

Roles (Admin → User Management): `SALE_POSTING`, `REPORTS`, `DEVICES`, `ECOM` (E-com Orders).
Admins see every tab. Users and login history live in Snowflake (`V2RETAIL.BRONZE.MPOS_USERS`,
`MPOS_AUTH_HISTORY`), so MPOS login needs Snowflake account/user settings and an OAuth access token
(`SNOWFLAKE_TOKEN`; existing `.env` files may keep the token in `SNOWFLAKE_PASSWORD`), plus `MPOS_SECRET_KEY` and
`MPOS_ADMIN_PASSWORD` in `.env`. The MPOS sale tables are read with `SQL28_USER`/`SQL28_PWD`,
or with the Windows login when `SQL28_PWD` is empty (same as the V2 Dispatch side).

## Endpoint

```
POST /ECOMM_ORDER_POST_UT?env=dev
POST /ECOMM_ORDER_POST_GH?env=dev
Headers: Content-Type: application/json
         X-API-Key: <that vendor's dev key>
Body:    { "ET_HEAD": {...}, "ET_ADD": {...}, "ET_ITEM": [ {...} ] }
```

- The vendor comes from the URL and must match the API key. `VENDOR_NAME` in the JSON is ignored.
- `env=dev` writes to `main.ecom` (PostgreSQL), `env=test` to `test.ecom` (`ENV_SCHEMAS=dev=main.ecom;test=test.ecom`)
  (`ENV_SCHEMAS=dev=dbo;test=ECOM_TEST`). Each vendor has a separate key per env (`UT.test=...`).
  Other envs are closed until added to `ENV_SCHEMAS`.
- Store portal: `/portal?env=dev` or `/portal?env=test` (switch with "Tables" in the header).
  API client page: `/client`. Step-by-step order simulator: `/simulator`.
- Live API docs (try it out in the browser): `http://localhost:8010/docs`

### What happens on each POST

1. The JSON is saved exactly as received in `ORDER_RAW` (even if it's invalid).
2. It is checked and cleaned: `"20260716"` → date, `"143000"` → time, `"2.5"` → 2.5,
   `ITEM_NO "01"` → 1, `CASH_ON_DELIVERY` X/YES → `IS_COD = true`, blank → NULL.
3. `ORDER_HEAD`, `ORDER_ITEM`, `ORDER_ADDRESS` are written in one transaction (all or nothing).
   A re-sent order updates the existing rows; lines the vendor dropped are removed.
4. `ORDER_RAW.PROCESS_STATUS` is set to `LOADED`, `REJECTED` (bad data / conflict) or `FAILED` (our side).

### Replies

| HTTP | `status` / `error_code` | Meaning | Vendor should |
|---|---|---|---|
| 201 | `SUCCESS`, `action: CREATED` | New order saved | — |
| 200 | `SUCCESS`, `action: UPDATED` | Existing order updated | — |
| 400 | `INVALID_JSON` / `UNKNOWN_ENV` | Body isn't JSON / bad `env` | Fix and resend |
| 401 | `UNAUTHORIZED` | Missing key, or key not valid for this vendor + env | Check key |
| 409 | `DUPLICATE_ORDER_CODE` | Same order code already exists for the other vendor | Contact us |
| 409 | `ORDER_LOCKED` | Store has already started the order; it can't be changed | Contact us |
| 413 | `TOO_LARGE` | Body over 1 MB | — |
| 422 | `VALIDATION_FAILED` | Field errors, listed in `errors[]` with the field path | Fix and resend |
| 503 | `DB_UNAVAILABLE` | Database problem, order **not** saved | Retry later |

Success example:
```json
{"status":"SUCCESS","action":"CREATED","sales_order_code":"SO-1001","vendor":"UT","items":1,"load_id":"..."}
```
Error example:
```json
{"status":"ERROR","error_code":"VALIDATION_FAILED","message":"order has invalid or missing fields",
 "sales_order_code":"SO-1001","load_id":"...",
 "errors":[{"field":"ET_HEAD.DISPLAY_ORDER_DATE","message":"Value error, date must be YYYYMMDD, got '16-07-2026'"}]}
```

## REST API v1 (read the tables, send orders)

Header `X-API-Key: <vendor key>` on every call. The key decides the vendor and the
tables (`UT.dev` key -> `dbo`, `UT.test` key -> `ECOM_TEST`), so there is no `?env=`,
and a vendor only sees its own orders (another vendor's order answers 404).

| Method | Path | Returns |
|---|---|---|
| GET | `/api/v1/me` | vendor, env and schema of the key |
| POST | `/api/v1/orders` | send an order (same JSON and replies as `ECOMM_ORDER_POST_*`) |
| GET | `/api/v1/orders` | your orders, newest first. Filters: `status`, `store`, `date_from`, `date_to` (YYYY-MM-DD); paging: `limit` (max 200), `offset` |
| GET | `/api/v1/orders/{code}` | `head`, `items`, `address`, `status_log` in one reply |
| GET | `/api/v1/orders/{code}/items` | `ORDER_ITEM` rows |
| GET | `/api/v1/orders/{code}/address` | `ORDER_ADDRESS` row (404 if sent without `ET_ADD`) |
| GET | `/api/v1/orders/{code}/status-log` | `ORDER_STATUS_LOG` rows |
| GET | `/api/v1/orders/{code}/loads` | every time the order was received (`ORDER_RAW`, no payload) |
| GET | `/api/v1/loads` | your received payloads, e.g. `?status=REJECTED` |
| GET | `/api/v1/loads/{load_id}` | one received payload with the full JSON |

Example:
```powershell
curl.exe "http://localhost:8010/api/v1/orders?status=NEW&limit=10" -H "X-API-Key: <UT dev key>"
```

## Using the database without this Python API (e.g. an Azure API)

> **Since the move to PostgreSQL this section describes the old SQL Server set-up.** The procedures
> below are not ported; an outside API that only writes `ORDER_RAW` must now write the PostgreSQL
> table, and `app.azure_sim.process_order_raw` (Python) does what `usp_PROCESS_ORDER_RAW` did.

`sql/sqlserver_02_order_procs.sql` puts the whole "save raw JSON, check it,
split it into ORDER_HEAD / ORDER_ITEM / ORDER_ADDRESS" step inside SQL Server,
with the same rules and replies as the Python code. Any API then only has to
check the vendor's key and hand the JSON over:

**Option A: the API calls one procedure** and returns its result row as the reply
(use `HTTP_STATUS` as the response code):
```sql
EXEC dbo.usp_ECOMM_ORDER_POST @VENDOR = 'UT', @PAYLOAD = N'{"ET_HEAD":{...},"ET_ADD":{...},"ET_ITEM":[...]}';
-- STATUS, HTTP_STATUS, ACTION, ERROR_CODE, MESSAGE, SALES_ORDER_CODE, VENDOR, ITEMS, LOAD_ID, ERRORS
```

**Option B: the API can only insert into the core table.** Insert into
`dbo.ORDER_RAW` (`LOAD_ID` = a new GUID, `VENDOR_NAME`, `PAYLOAD`; leave
`PROCESS_STATUS` at its default `RECEIVED`), and run this every minute from a
SQL Agent job:
```sql
EXEC dbo.usp_PROCESS_PENDING_ORDERS;
```

Re-process one stored payload by hand: `EXEC dbo.usp_PROCESS_ORDER_RAW @LOAD_ID = '...';`

### Simulator against another server (optional)

`/simulator` → **Another server** sends the order to your API, finds the `ORDER_RAW` row it wrote,
distributes it with `process_order_raw` (in place of the old SQL Agent job) and shows the order tables.
Set in `.env`, then restart:
```
AZURE_ORDER_URL=https://<your host>/ECOMM_ORDER_POST_{vendor}?env={env}
AZURE_API_KEY_HEADER=X-API-Key     # only if your API needs a key
AZURE_API_KEY=
```
`{vendor}` (UT / GH) and `{env}` are filled in from the page, so one setting covers both vendor URLs.

## Run locally

```powershell
pip install -r requirements.txt
copy .env.example .env      # then set DATABASE_URL, vendor keys, Snowflake and MPOS_*
npm --prefix mpos-frontend install
npm --prefix mpos-frontend run build     # again after every frontend change (served at once, no restart)
python -m uvicorn app.main:app --port 8010
```
Open `http://localhost:8010/` and sign in as `admin` with `MPOS_ADMIN_PASSWORD`.

Frontend work with hot reload: start the server above, then `npm --prefix mpos-frontend run dev`
(http://localhost:5173; it sends `/api` and `/portal` to :8010). Without any database: `npm --prefix mpos-frontend run dev:mock`
(http://localhost:5174, sample data, any username/password).

MPOS command line (slip export, DB check): `python -m mpos export-slips --date 2026-09-28`,
`python -m mpos check-db`. Files go to `output/`.

Share the simulator with others on the office network (`SIM_SHARE_LAN=yes` in `.env`):
```powershell
python -m uvicorn app.main:app --host 0.0.0.0 --port 8010
```
They open `http://<this PC's IP>:8010/simulator`. Windows Firewall must allow inbound TCP 8010
(admin, once): `New-NetFirewallRule -DisplayName "V2 Dispatch 8010" -Direction Inbound -Protocol TCP -LocalPort 8010 -Action Allow -Profile Domain,Private`

Test call (PowerShell):
```powershell
curl.exe -X POST "http://localhost:8010/ECOMM_ORDER_POST_UT?env=dev" -H "Content-Type: application/json" -H "X-API-Key: change-me-ut-dev" --data "@sample_order.json"
```

## Database changes (migrations)

Every table change is a numbered file in `sql/migrations/` (`001_initial.sql`, `002_...sql`, ...).
`python -m tools.db_migrate` runs the files a database has not had yet, each in one transaction, and
records them in `public.schema_migrations`. Never edit a file that has already run: add the next number.
```powershell
python -m tools.db_migrate             # every database in ENV_SCHEMAS (main and/or test)
python -m tools.db_migrate --db test   # one database
python -m tools.db_migrate --status    # what has run / what is waiting
python -m tools.pg_smoke               # runs one test order through every SQL path in test.ecom
```
`python -m tools.pg_migrate` was the one-time copy of the old SQL Server rows (`--stores-only` refreshes store names).

## Test and production (server 24)

| Copy | Folder | Git branch | Port | Database |
|---|---|---|---|---|
| Test | `D:\V2_LAST_MILE_OPS_TEST` | `develop` | 8011 | `test` (env `test`) |
| Production | `D:\V2_LAST_MILE_OPS` | `main` | 8010 | `main` (env `dev`) |

Push to `develop` -> within 5 minutes the test copy updates. Merge `develop` into `main` -> production updates.
The scheduled task `V2_LAST_MILE_OPS_DEPLOY` (`D:\Setup\deploy\deploy-poll.ps1`, every 5 minutes) fetches,
fast-forwards each copy, runs `pip install` / the frontend build when those files changed, runs
`tools.db_migrate` on that copy's database, restarts it and checks `/health/db`. If any step fails the
copy goes back to the commit it had and keeps running; see `D:\Setup\deploy\deploy.log`.
Do not edit files in the server folders by hand: the update only fast-forwards.

## Tests


No database needed (uses an in-memory stand-in). Runs the V2 Dispatch tests and the MPOS tests
(`tests/mpos/`) together:
```powershell
python -m unittest discover -s tests -t .
```

## Files

| File | What it does |
|---|---|
| `sql/migrations/` | Numbered database changes; `001_initial.sql`: schema `ecom` with the 5 order tables, empty `sales_raw`, `master.store_plant_master` |
| `tools/db_migrate.py` | Runs the migrations a database has not had yet |
| `tools/pg_migrate.py` | One-time copy of the old SQL Server rows and store master, checks row counts |
| `tools/pg_smoke.py` | End-to-end check of every SQL path against the real database |
| `sql/sqlserver_01_create_tables.sql` | Old SQL Server version: the 5 order tables in DataV2 `dbo` |
| `sql/sqlserver_ECOM_TEST_setup.sql` | Same tables + procedures in schema `ECOM_TEST` (made from the two dbo scripts) |
| `sql/sqlserver_02_order_procs.sql` | Stored procedures that check the raw JSON and distribute it (for APIs other than this one) |
| `sql/01_create_tables.sql`, `sql/02_add_billing.sql` | Old Snowflake version, kept for reference |
| `app/main.py` | Endpoints, API key check, replies |
| `app/models.py` | JSON shape and clean-up rules |
| `app/api_v1.py` | REST API v1: read orders / items / address / status log / raw loads, send orders |
| `app/repository.py` | All order SQL (raw insert, INSERT ... ON CONFLICT in one transaction) |
| `app/db.py` | PostgreSQL connection (psycopg, `DATABASE_URL`) and connection reuse |
| `app/config.py` | Settings from `.env` |
| `mpos/` | MPOS Collection backend: login and users (Snowflake), slips, reports, mPOS devices |
| `mpos-frontend/` | The portal (React + Vite); `src/pages/Ecom.tsx` is the E-com Orders tab |
| `sql/snowflake/`, `sql/views/` | MPOS: Snowflake user/device tables, Electronic Journal view |
| `tools/mpos/` | MPOS: fake phone portal and phone simulator for the mPOS device APIs |
| `tests/mpos/` | MPOS tests |
| `tests/test_orders.py` | 27 tests |
