# Olist Analytics & Reporting API

A read-only reporting API over the [Olist Brazilian e-commerce dataset](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce),
built with **Python 3.9**, **FastAPI**, **SQLAlchemy 2.0** and **MySQL 8+/9**.

The project has two independent parts:

| Layer | Directory | Responsibility |
| --- | --- | --- |
| Ingestion | `ingestion/` | Loads the nine CSVs into MySQL with validation, batching and reruns that are safe to repeat. Raw **PyMySQL**, no ORM. |
| API | `app/` | Serves analytics from the loaded tables. **SQLAlchemy**, no writes. |
| Schema | `sql/schema.sql` | The single source of truth for DDL. |

Neither layer creates, drops or truncates tables at runtime. Schema changes are
applied deliberately by running `sql/schema.sql`.

---

## 1. Prerequisites

* Python 3.9+ (developed on 3.9.6)
* MySQL 8.0.19+ or 9.x (the ingestion upsert uses the `AS new` row-alias syntax)
* A database and the nine tables, created from `sql/schema.sql`

```bash
mysql -uroot -e "CREATE DATABASE IF NOT EXISTS projecthree CHARACTER SET utf8mb4"
mysql -uroot projecthree < sql/schema.sql
```

## 2. Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env   # then edit DB_USER / DB_PASSWORD for your machine
```

Configuration is entirely environment-based (`.env` is git-ignored):

| Variable | Default | Used by |
| --- | --- | --- |
| `DB_HOST` | `127.0.0.1` | ingestion + API |
| `DB_PORT` | `3306` | ingestion + API |
| `DB_USER` | `root` | ingestion + API |
| `DB_PASSWORD` | *(empty)* | ingestion + API |
| `DB_NAME` | `projecthree` | ingestion + API |
| `DB_POOL_SIZE` | `5` | API only |
| `DB_POOL_RECYCLE` | `1800` | API only (seconds) |

No credential is hard-coded. Real environment variables always take precedence
over `.env`, so a container or CI job can inject its own values.

## 3. Load the data

Place the CSVs in `data/raw/` (they are git-ignored: the dataset is CC BY-NC-SA
4.0, see [Licence](#licence)), then:

```bash
python -m ingestion --dry-run     # validate + convert every row, write nothing
python -m ingestion               # load all nine tables, then verify
python -m ingestion --verify-only # re-check counts and foreign keys later
```

The loader inserts in dependency order, one transaction per table, 5,000 rows per
batch, and is idempotent: keyed tables upsert, `geolocation` is cleared and
reloaded inside the same transaction. `local_infile` stays **off** — data is read
with Python's `csv` module and sent as parameterized SQL.

## 4. Run the API

```bash
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

* Docs: <http://127.0.0.1:8000/docs>
* OpenAPI JSON: <http://127.0.0.1:8000/openapi.json>

## 5. Endpoints

### `GET /health`

Runs `SELECT 1` against MySQL. Returns `200` when the database is reachable and
`503` when it is not — an orchestrator should stop routing traffic on `503`.

```json
{ "status": "ok", "database": "ok" }
```

### `GET /api/v1/analytics/revenue`

**Definition:** `SUM(order_items.price)` over every row of `order_items`.

```json
{
  "total_revenue": "13591643.70",
  "order_items_counted": 112650,
  "currency": "BRL",
  "definition": "SUM(order_items.price)"
}
```

Numbers above are the verified values for the fully loaded dataset
(`SELECT COUNT(*), SUM(price) FROM order_items` returns the same pair).

What this deliberately includes and excludes:

* **Excludes freight.** `freight_value` is a separate column; total customer
  spend is `SUM(price) + SUM(freight_value)`. Revenue here means merchandise
  value, and reporting it separately keeps shipping costs visible.
* **No status filter.** The sum covers all order items regardless of
  `order_status`, including canceled and unavailable orders. If you want only
  fulfilled sales, use `GET /api/v1/analytics/revenue/delivered`, which is a
  separate, explicitly named metric; this endpoint is unchanged by it.
* **Money is a string.** `"13591643.70"` rather than a JSON number, because JSON
  numbers are floating point in most clients and would round the value. The API
  uses `Decimal` end to end (`DECIMAL(12,2)` in MySQL).

### `GET /api/v1/analytics/revenue/delivered`

**Definition:** realised revenue — `SUM(order_items.price)` over the line items
of orders whose `orders.order_status = 'delivered'`. Freight is excluded.

```json
{
  "total_revenue": "13221498.11",
  "order_items_counted": 110197,
  "currency": "BRL",
  "definition": "SUM(order_items.price) for orders with order_status = 'delivered'",
  "status_filter": "delivered"
}
```

Those are the verified values for the loaded dataset. The same query in SQL:

```sql
SELECT COUNT(*) AS items, SUM(i.price) AS revenue
FROM orders o JOIN order_items i ON i.order_id = o.order_id
WHERE o.order_status = 'delivered';
```

What this includes and excludes:

* **Only `delivered`.** Canceled, unavailable, shipped, invoiced, processing and
  approved orders are all priced in the dataset but were not delivered, so none
  of their items count. In this dataset that leaves out `2,453` items worth
  `370,145.59`, which is exactly
  `13,591,643.70 (all statuses) - 13,221,498.11 (delivered)`.
* **Freight excluded**, exactly as in the total endpoint: `price` only.
* **Different metric from `/revenue`.** The difference is expected, not a bug:
  `/revenue` is merchandise ever priced, this one is merchandise delivered. Treat
  them as two definitions and never substitute one for the other in a report.
* **`status_filter` says so in the payload.** A client can assert it got the
  metric it asked for instead of trusting the URL it called.
* **Empty dataset returns `0.00`**, not an error and not `null`.

The `definition` string is part of the response on purpose: a metric whose
meaning is only in a README is a metric that will eventually be misread.

### `GET /api/v1/analytics/revenue/monthly`

**Definition:** the same merchandise revenue as above — `SUM(order_items.price)`,
freight excluded — grouped by the **order purchase month**
(`orders.order_purchase_timestamp`), joined to `order_items`.

| Query parameter | Required | Meaning |
| --- | --- | --- |
| `start_date` | no | `YYYY-MM-DD`, **inclusive** lower bound. A purchase at exactly `00:00:00` on this day is included. |
| `end_date` | no | `YYYY-MM-DD`, **exclusive** upper bound. A purchase at exactly `00:00:00` on this day is *not* included; use the first day of the month after the last month you want. |

Both bounds are optional and compare against the order purchase timestamp. An
inverted or empty range (`start_date >= end_date`) returns **422** with an
explanation, as does an unparseable date. Months are returned oldest first and
months with no sales are simply absent, not zero-filled.

```json
{
  "months": [
    { "month": "2017-01", "total_revenue": "120312.87", "order_items_counted": 955 },
    { "month": "2017-02", "total_revenue": "247303.02", "order_items_counted": 1951 }
  ],
  "currency": "BRL",
  "definition": "SUM(order_items.price)",
  "status_filter": "none"
}
```

Only two months are shown above; the full dataset returns 24 months from
`2016-09` through `2018-09`. Those monthly totals add up to exactly
`13591643.70` over `112650` items, i.e. the same figures as
`GET /api/v1/analytics/revenue`, which is a useful correctness check for both
queries. `2016-11` has no row at all: no order was purchased that month, and a
missing month is reported as missing rather than as `0.00`.

Restricting to the first quarter of 2018:

```bash
curl -s "http://127.0.0.1:8000/api/v1/analytics/revenue/monthly?start_date=2018-01-01&end_date=2018-04-01"
```

returns `2018-01`, `2018-02` and `2018-03` only. Because `end_date` is exclusive,
`2018-04-01T00:00:00` is not part of the range and April cannot be counted
twice by two adjacent requests.

What this includes and excludes:

* **No status filter.** Every order item counts regardless of `order_status`,
  including canceled and unavailable orders. The payload says so explicitly with
  `"status_filter": "none"` rather than leaving it to a README footnote. A
  realised-revenue metric filters to `delivered`; that is
  `GET /api/v1/analytics/revenue/delivered`, a separate endpoint with a name that
  says so.
* **Freight excluded**, exactly as in the total endpoint.
* **Only orders with a purchase timestamp and at least one item appear.** The
  query joins `orders` to `order_items`, so an order that never sold anything
  contributes nothing; the one order in this dataset with a `NULL` purchase
  timestamp would be skipped as well.

### `GET /api/v1/analytics/revenue/categories`

**Definition:** the same merchandise revenue as `/revenue` —
`SUM(order_items.price)`, freight excluded, **every order status** — grouped by
the original Portuguese `products.product_category_name`.

| Query parameter | Required | Meaning |
| --- | --- | --- |
| `limit` | no | Number of categories to return, 1–100, default **20**. Applied *after* sorting, so it is the top N by revenue. Anything outside 1–100 is a **422**. |

```json
{
  "categories": [
    {
      "category_name": "beleza_saude",
      "category_name_english": "health_beauty",
      "display_name": "health_beauty",
      "total_revenue": "1258681.34",
      "order_items_counted": 9670
    },
    {
      "category_name": "relogios_presentes",
      "category_name_english": "watches_gifts",
      "display_name": "watches_gifts",
      "total_revenue": "1205005.68",
      "order_items_counted": 5991
    }
  ],
  "currency": "BRL",
  "definition": "SUM(order_items.price) grouped by products.product_category_name",
  "status_filter": "none"
}
```

Only the first two rows are shown. With `?limit=100` the loaded dataset returns
**74** groups (73 distinct Portuguese category names plus `Uncategorized`) which sum to
exactly `13591643.70` over `112650` items — the same figures as
`GET /api/v1/analytics/revenue`. That equality is the point: this endpoint is a
re-grouping of the all-status total, not a new or narrower metric. Because
`limit` defaults to 20, summing the default response does **not** reach the
total; that is expected, not a bug.

The same query in SQL:

```sql
SELECT p.product_category_name, t.product_category_name_english,
       COUNT(*) AS items, SUM(i.price) AS revenue
FROM order_items i
JOIN products p ON p.product_id = i.product_id
LEFT JOIN category_translation t
       ON t.product_category_name = p.product_category_name
GROUP BY p.product_category_name, t.product_category_name_english
ORDER BY SUM(i.price) DESC, p.product_category_name ASC;
```

What this includes and excludes:

* **All statuses.** Like `/revenue` and `/revenue/monthly`, no status filter is
  applied: canceled and unavailable items still count. `"status_filter": "none"`
  says so in the payload. For realised revenue use
  `GET /api/v1/analytics/revenue/delivered`, which is a different metric.
* **Freight excluded.** `price` only, never `price + freight_value`.
* **Grouped by the Portuguese name, not the English one.** Two Portuguese
  categories could map to the same English label, so grouping on the translation
  would merge them. The original `product_category_name` is the grouping key;
  the English name is decoration on each row.
* **`LEFT JOIN` to `category_translation`.** Two categories in this dataset
  (`pc_gamer`, `portateis_cozinha_e_preparadores_de_alimentos`) have no
  translation row. They are still returned, with `category_name_english: null`
  and `display_name` equal to the Portuguese name, instead of being dropped by
  an inner join.
* **`Uncategorized` is one explicit group.** Products whose
  `product_category_name` is `NULL` have `category_name: null`,
  `category_name_english: null` and `display_name: "Uncategorized"`. In the
  loaded dataset that group is `1603` items worth `179535.28`, and it is counted
  in the 74 groups above. Alternate groupings (one per missing product, or
  silently dropping them) would break the cross-check against the total.
* **Deterministic order.** Revenue descending, then Portuguese name ascending
  to break ties, so repeated calls return identical ordering.

## 6. Verification

```bash
# unit + endpoint tests: in-memory SQLite, never touches projecthree
./.venv/bin/python -m pytest

# live smoke test against the real database
curl -s http://127.0.0.1:8000/health
curl -s http://127.0.0.1:8000/api/v1/analytics/revenue
curl -s http://127.0.0.1:8000/api/v1/analytics/revenue/delivered
curl -s http://127.0.0.1:8000/api/v1/analytics/revenue/monthly
curl -s "http://127.0.0.1:8000/api/v1/analytics/revenue/monthly?start_date=2018-01-01&end_date=2018-04-01"
curl -s "http://127.0.0.1:8000/api/v1/analytics/revenue/categories?limit=100"
```

Cross-check the category breakdown in SQL (the query shown above); summing its
revenue column must return `13591643.70` over `112650` items.

Cross-check the monthly figures in SQL:

```sql
SELECT DATE_FORMAT(o.order_purchase_timestamp, '%Y-%m') AS month,
       COUNT(*) AS items, SUM(i.price) AS revenue
FROM orders o JOIN order_items i ON i.order_id = o.order_id
GROUP BY month ORDER BY month;
```

### Why SQLite for tests

The API issues ANSI SQL (`SELECT SUM(...)`, `COUNT(...)`) through SQLAlchemy
expressions, not MySQL-specific syntax, so SQLite exercises the same code path.
More importantly, it guarantees the test suite **cannot** damage the loaded
`projecthree` database: the schema is built from the ORM metadata in an
in-memory database that vanishes when the process exits.

If a future query needs a MySQL-only feature (window functions with MySQL
semantics, `JSON_EXTRACT`, `ON DUPLICATE KEY UPDATE`), that query gets an
integration test against a disposable MySQL database instead.

## 7. Layout

```
app/
  config.py                 env-based Settings (no credentials in code)
  db.py                     engine, Base, get_session dependency
  models.py                 nine ORM models mirroring sql/schema.sql
  schemas.py                Pydantic response contracts
  repositories/analytics.py the SQL (SUM(order_items.price))
  services/analytics.py     metric definitions
  api/routes/health.py      GET /health
  api/routes/analytics.py   GET /api/v1/analytics/revenue[/delivered|/monthly|/categories]
  errors.py                 outage vs. bug classification for SQLAlchemy errors
  main.py                   FastAPI app
ingestion/                  CSV -> MySQL loader (unchanged by the API work)
sql/schema.sql              authoritative DDL
tests/                      pytest suite (SQLite in memory)
```

The route → service → repository split exists so each layer can be tested and
changed alone. The route knows HTTP, the service knows what "revenue" means, and
the repository knows SQL. Adding a date filter means touching one query and one
signature, not hunting for `SELECT` strings in handlers.

## 8. Design notes

**SQLAlchemy models never create tables.** They describe `sql/schema.sql` so the
API can build typed queries. There is no Alembic baseline migration: the schema
is owned outside the app, and a baseline autogenerated against a populated
database invites accidental `CREATE`/`ALTER`. If the schema starts changing
often, Alembic becomes worthwhile — then the baseline is generated from an empty
database and existing environments are marked as already migrated (`alembic
stamp`).

**Portable column types.** Models use `String(32).with_variant(mysql.CHAR(32), "mysql")`
and similar. On MySQL the DDL matches the schema exactly; on SQLite (tests) the
generic type applies. This is why both can share one model definition.

**Sessions per request.** `get_session` yields one session and always closes it.
Tests override that dependency with `app.dependency_overrides`, so the API never
imports the session factory directly and no test can accidentally reach the
production engine.

**Money is `Decimal`, never `Float`.** Floating point cannot represent `0.10`
exactly; summed over ~112k rows the error becomes visible in a revenue figure.

**Only outages are a 503.** `app/main.py` catches `SQLAlchemyError` and asks
`app/errors.py:is_database_unavailable` what it is looking at. Connectivity
failures (`OperationalError`, `InterfaceError`, or a `DBAPIError` that
invalidated the connection) return `503 {"detail": "database unavailable"}`, the
same answer `/health` gives, so a proxy or orchestrator stops routing traffic.
Everything else — a malformed query, a dropped column, a type mismatch — is
re-raised and stays a `500` with a traceback in the log. That distinction
matters: while building the delivered-revenue query, a mistyped column must
point at the SQL, not send someone to restart MySQL. The 503 body stays generic,
so no SQL, credentials or driver internals reach the client.

**One month expression for both databases.** The month label is
`SUBSTR(CAST(order_purchase_timestamp AS CHAR), 1, 7)`, which yields `2018-03` on
both MySQL and SQLite; a `DATE_FORMAT` / `strftime` branch would make the query
dialect-dependent for no benefit. `YYYY-MM` strings also sort chronologically as
text, so `ORDER BY` needs no date parsing.

## Licence / attribution

Dataset: *Brazilian E-Commerce Public Dataset by Olist*, licensed
**CC BY-NC-SA 4.0**. It is not committed to this repository — download it
yourself and keep the attribution. This code is for non-commercial,
educational/portfolio use and any redistribution of the data or derived
datasets must keep the same licence.
