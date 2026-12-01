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

### Request logging

Every request emits exactly one JSON object per line on **stdout**, built with
the standard library only (`app/request_logging.py`) — no logging dependency and
no configuration needed:

```json
{"timestamp":"2026-11-30T14:22:14.598Z","level":"INFO","event":"http_request_completed","request_id":"5dde6f7e-467f-4fe9-880e-508c23bf6014","method":"GET","path":"/api/v1/analytics/revenue","status_code":200,"duration_ms":2.646}
```

| Field | Meaning |
| --- | --- |
| `timestamp` | UTC, ISO-8601 with milliseconds and a `Z` suffix. |
| `level` | `INFO` for a successful request, `ERROR` for a 5xx or an unhandled error. |
| `event` | `http_request_completed` for every finished request; `http_request_failed` only when an unhandled exception escaped the app. |
| `request_id` | The id also returned in the `X-Request-ID` response header. |
| `method` / `path` | Request method and path. Query strings are not logged. |
| `status_code` | The status actually sent. |
| `duration_ms` | Wall-clock handling time, three decimals. |
| `error_type` | Exception class, on error lines only. |

Request correlation: an incoming `X-Request-ID` of 1–128 characters from
`A-Z a-z 0-9 . _ : -` is reused and echoed back; anything else (empty, spaces,
control characters, oversized) is replaced with a UUID4 rather than reflected.
Every response, including a 500, carries the chosen id in `X-Request-ID`.

What the log never contains: request bodies, query strings, headers (so
`Authorization` and cookies cannot appear), credentials, database URLs or SQL.
One line per request, including failures:

* **Database outage** — the failure handler only marks the error class on the
  request, so the request still produces a single `http_request_completed` line
  at `ERROR`, `status_code: 503` and `error_type: "OperationalError"`; the
  client gets the unchanged generic `503 {"detail": "database unavailable"}`.
  `/health` behaves the same way.
* **Unhandled error** — a single `http_request_failed` line at `ERROR` with
  `error_type` and the server-side traceback in an `exception` field; the client
  gets `500 {"detail": "internal server error"}` and nothing about the
  internals. An application bug re-raised by the outage handler lands here, so
  it is never mistaken for a 503.

The lines share stdout with uvicorn's own output, so locally they interleave;
`... | grep '"event"'` or `| jq -c` isolates them. Because the logger does not
propagate, uvicorn's `--log-config` cannot suppress or duplicate them.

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
| `offset` | no | Number of ranked categories to skip, default **0**, minimum **0**. Negative values are a **422**. Pages are cut from one stable ordering, so they never overlap. |
| `order_status` | no | One of `approved`, `canceled`, `created`, `delivered`, `invoiced`, `processing`, `shipped`, `unavailable`. Restricts the ranking to orders in that status; anything else is a **422**. Omitted means all statuses. |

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
  "status_filter": "none",
  "limit": 20,
  "offset": 0,
  "total_results": 74,
  "returned_results": 20
}
```

Only the first two rows are shown. With `?limit=100` the loaded dataset returns
**74** groups (73 distinct Portuguese category names plus `Uncategorized`) which sum to
exactly `13591643.70` over `112650` items — the same figures as
`GET /api/v1/analytics/revenue`. That equality is the point: this endpoint is a
re-grouping of the all-status total, not a new or narrower metric. Because
`limit` defaults to 20, summing the default response does **not** reach the
total; that is expected, not a bug. `total_results` always reports the number of
matching groups before pagination, so a client can page without guessing.

Paging and filtering:

```bash
curl -s "http://127.0.0.1:8000/api/v1/analytics/revenue/categories?limit=10&offset=10"
curl -s "http://127.0.0.1:8000/api/v1/analytics/revenue/categories?order_status=delivered&limit=10"
```

The second call ranks only delivered orders, which is a different metric from
the all-status default (its rows sum to the delivered-revenue figure, not
`13591643.70`) and says so with `"status_filter": "delivered"`.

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

### `GET /api/v1/analytics/customers/repeat`

**Definition:** repeat-purchase behaviour of the customer base, grouped by
`customers.customer_unique_id`. A customer has "repeated" once they have placed
**two or more distinct orders**, in any order status.

```json
{
  "unique_customers": 96096,
  "repeat_customers": 2997,
  "repeat_customer_rate_percent": "3.12",
  "orders_from_repeat_customers": 6342,
  "definition": "Distinct customers by customers.customer_unique_id with at least one order; a repeat customer has two or more distinct orders. All order statuses are counted.",
  "status_filter": "none"
}
```

Those are the verified values for the loaded dataset: `2997 / 96096 * 100 =
3.1183…`, reported as `"3.12"`.

The same figures in SQL:

```sql
SELECT COUNT(*)                                   AS unique_customers,
       SUM(order_count >= 2)                      AS repeat_customers,
       SUM(IF(order_count >= 2, order_count, 0))  AS orders_from_repeat,
       ROUND(SUM(order_count >= 2) / COUNT(*) * 100, 2) AS rate
FROM (
  SELECT c.customer_unique_id, COUNT(DISTINCT o.order_id) AS order_count
  FROM customers c JOIN orders o ON o.customer_id = c.customer_id
  GROUP BY c.customer_unique_id
) per;
```

What this includes and excludes:

* **`customer_unique_id`, never `customer_id`.** `customer_id` is a customer
  *record* tied to a single order; the same person ordering three times has
  three of them. The dataset has `99441` customer rows for `99441` orders but
  only `96096` distinct people, so grouping by `customer_id` would report
  `99441` unique customers and `0` repeat customers — a 0% repeat rate that is
  purely an artefact of the key. Every count here uses `customer_unique_id`.
* **Two or more *distinct* orders.** Order counts come from
  `COUNT(DISTINCT orders.order_id)` inside a per-customer subquery, so a join
  that fans out cannot inflate a one-time buyer into a repeat customer.
* **All order statuses.** An order is an order whether it was delivered,
  canceled or still in flight; the payload makes that explicit with
  `"status_filter": "none"`. This is not a delivered-only metric.
* **All of a repeat customer's orders count.** `orders_from_repeat_customers`
  is `6342`, not `2997` extra orders: it includes each repeat customer's first
  order too. Of the `99441` orders in the dataset, `93099` belong to one-time
  customers.
* **Customers with no orders are excluded.** The inner join to `orders` means
  `unique_customers` counts people with at least one order, which is what the
  denominator of the rate needs.
* **The percentage is `Decimal`, two decimals, half-up.** Arithmetic happens in
  Python rather than SQL so MySQL and SQLite cannot disagree about integer
  division or decimal places. It is serialised as the string `"3.12"`, so a
  client cannot turn it into `3.1199999` by parsing a float.
* **Empty database is defined:** all counts are `0` and the rate is `"0.00"` —
  not `null`, not a division-by-zero error.

### `GET /api/v1/analytics/reviews/distribution`

**Definition:** the distribution of rows in `order_reviews` across scores 1–5,
with **no order-status filter**. It counts review rows, not orders and not
distinct orders.

```json
{
  "total_reviews": 99224,
  "average_review_score": "4.09",
  "scores": [
    {"score": 1, "review_count": 11424, "percentage": "11.51"},
    {"score": 2, "review_count": 3151,  "percentage": "3.18"},
    {"score": 3, "review_count": 8179,  "percentage": "8.24"},
    {"score": 4, "review_count": 19142, "percentage": "19.29"},
    {"score": 5, "review_count": 57328, "percentage": "57.78"}
  ],
  "definition": "Distribution of rows in order_reviews grouped by review_score, with no order-status filter: every review row counts regardless of its order's status. Percentages use total_reviews as the denominator."
}
```

Those are the verified values for the loaded dataset. Reconciliation:
`11424 + 3151 + 8179 + 19142 + 57328 = 99224` rows, and
`405471 / 99224 = 4.0864…`, reported as `"4.09"` (half-up). The five percentages
sum to `100.00`.

SQL cross-check:

```sql
SELECT review_score, COUNT(*) AS review_count
FROM order_reviews
GROUP BY review_score
ORDER BY review_score;
```

| score | review_count | percentage |
|------:|-------------:|-----------:|
| 1 | 11424 | 11.51 |
| 2 | 3151  | 3.18  |
| 3 | 8179  | 8.24  |
| 4 | 19142 | 19.29 |
| 5 | 57328 | 57.78 |
| **total** | **99224** | **100.00** |

What this includes and excludes:

* **Review rows, not orders.** `order_reviews` is keyed by
  `(review_id, order_id)` because one review id can cover several orders, so
  every row is one review of one order and all of them count. A
  `COUNT(DISTINCT order_id)` would undercount.
* **No order-status filter.** This is not a delivered-only metric; a review left
  on a canceled or undelivered order is a satisfaction signal like any other.
  There is no join to `orders` at all, so nothing can narrow the denominator.
* **Always five buckets, ascending.** A score with no reviews is returned with
  `review_count: 0` and `"0.00"` instead of being dropped, so a chart can plot
  the full axis without filling gaps client-side.
* **`Decimal`, two decimals, half-up.** Percentages are
  `review_count / total_reviews * 100`; the average is the mean score. Both are
  computed in Python and serialised as strings, so no client ever sees
  `4.0899999…`.
* **Empty database is defined:** `total_reviews: 0`, `average_review_score:
  "0.00"`, and five rows with zero counts and `"0.00"` — not `null`, not a
  division-by-zero error.

### `GET /api/v1/analytics/payments/methods`

**Definition:** payment-method usage and recorded value across rows in
`order_payments` — payment records, **not merchandise revenue**. A single order
may have multiple payment records and multiple payment types. No order-status
filter is applied.

```json
{
  "total_payment_records": 103886,
  "total_payment_value": "16008872.12",
  "methods": [
    {"payment_type": "credit_card", "payment_records": 76795, "orders_using_method": 76505,
     "total_payment_value": "12542084.19", "payment_value_percent": "78.34", "average_installments": "3.51"},
    {"payment_type": "boleto", "payment_records": 19784, "orders_using_method": 19784,
     "total_payment_value": "2869361.27", "payment_value_percent": "17.92", "average_installments": "1.00"},
    {"payment_type": "voucher", "payment_records": 5775, "orders_using_method": 3866,
     "total_payment_value": "379436.87", "payment_value_percent": "2.37", "average_installments": "1.00"},
    {"payment_type": "debit_card", "payment_records": 1529, "orders_using_method": 1528,
     "total_payment_value": "217989.79", "payment_value_percent": "1.36", "average_installments": "1.00"},
    {"payment_type": "not_defined", "payment_records": 3, "orders_using_method": 3,
     "total_payment_value": "0.00", "payment_value_percent": "0.00", "average_installments": "1.00"}
  ],
  "definition": "Rows in order_payments grouped by payment_type: payment records, not merchandise revenue (order_items.price). A single order may have multiple payment records and multiple payment types. No order-status filter is applied.",
  "status_filter": "none"
}
```

SQL cross-check:

```sql
SELECT payment_type, COUNT(*) AS payment_records,
       COUNT(DISTINCT order_id) AS orders_using_method,
       SUM(payment_value) AS total_payment_value,
       ROUND(SUM(payment_value) / (SELECT SUM(payment_value) FROM order_payments) * 100, 2)
           AS payment_value_percent,
       ROUND(AVG(payment_installments), 2) AS average_installments
FROM order_payments
GROUP BY payment_type
ORDER BY payment_records DESC, payment_type ASC;
```

Reconciliation on the loaded dataset: the five method values sum to
`16008872.12`, exactly `total_payment_value`, and the record counts sum to
`103886`, exactly `total_payment_records`. The percentages sum to `99.99`
because each is independently rounded to two places, not because value is
missing. Note `credit_card` has `76795` records but `76505` orders: an order can
carry several credit-card rows.

What this includes and excludes:

* **Payment records, not revenue.** `payment_value` is what the customer
tendered, including vouchers. It is *not* `SUM(order_items.price)` and does not
reconcile with `/revenue`; an order paid by voucher plus card appears under both
methods.
* **No `orders` join, no status filter.** A payment row exists independently of
how the order ended, and joining orders would change the meaning of
`total_payment_records`.
* **Distinct orders per method.** `orders_using_method` is
  `COUNT(DISTINCT order_id)`, so split payments on one order count once for that
  method while `payment_records` still counts both rows.
* **`Decimal`, two decimals, half-up.** Money, percentages and average
  installments never pass through a float; averages are computed from `SUM` and
  `COUNT` in Python, because SQLite returns a float for `AVG`.
* **Deterministic sort:** `payment_records` descending, then `payment_type`
  ascending. Ties are common on small datasets, so the name break makes the
  output stable.
* **Empty database is defined:** zero totals and an empty `methods` list.

### `GET /api/v1/analytics/delivery/summary`

**Definition:** delivery performance for `order_status = 'delivered'` only.
`average_delivery_days` is the mean elapsed time from purchase to actual
customer delivery; `average_days_vs_estimate` is the mean of actual minus
estimated delivery date, so **negative means early** and positive means late.

```json
{
  "delivered_orders": 96478,
  "orders_with_delivery_duration": 96470,
  "average_delivery_days": "12.56",
  "orders_with_delivery_estimate": 96470,
  "average_days_vs_estimate": "-11.18",
  "late_deliveries": 7826,
  "on_time_or_early_deliveries": 88644,
  "late_delivery_rate_percent": "8.11",
  "definition": "Delivered orders only. average_delivery_days is the mean elapsed time from order_purchase_timestamp to order_delivered_customer_date over delivered orders with both timestamps; average_days_vs_estimate is the mean of order_delivered_customer_date minus order_estimated_delivery_date (negative = early) over delivered orders with both timestamps and an estimate. Orders missing a timestamp are excluded from the affected denominator, never counted as zero days.",
  "status_filter": "delivered"
}
```

SQL cross-check (seconds divided by 86,400 — the same basis the API uses):

```sql
SELECT COUNT(*) AS delivered_orders,
       SUM(order_purchase_timestamp IS NOT NULL
           AND order_delivered_customer_date IS NOT NULL) AS with_duration,
       ROUND(AVG(TIMESTAMPDIFF(SECOND, order_purchase_timestamp,
                               order_delivered_customer_date)) / 86400, 2) AS avg_delivery_days,
       SUM(order_purchase_timestamp IS NOT NULL
           AND order_delivered_customer_date IS NOT NULL
           AND order_estimated_delivery_date IS NOT NULL) AS with_estimate,
       ROUND(AVG(TIMESTAMPDIFF(SECOND, order_estimated_delivery_date,
                               order_delivered_customer_date)) / 86400, 2) AS avg_days_vs_estimate,
       SUM(order_delivered_customer_date > order_estimated_delivery_date) AS late,
       SUM(order_delivered_customer_date <= order_estimated_delivery_date) AS on_time
FROM orders
WHERE order_status = 'delivered';
```

Reconciliation on the loaded dataset: `7826 + 88644 = 96470`, exactly
`orders_with_delivery_estimate`, and `7826 / 96470 * 100 = 8.1123…` → `"8.11"`.
Eight delivered orders have no `order_delivered_customer_date`; they appear in
`delivered_orders` (`96478`) but not in either denominator (`96470`).

Timestamp rules:

* **Only delivered orders.** Every count and average is filtered on
  `order_status = 'delivered'`.
* **Missing timestamps are excluded, not zero.** The duration average needs both
  purchase and actual-delivery timestamps; the estimate comparison needs those
  two **plus** the estimated date. That is why the two denominators are
  separate fields even when they happen to match.
* **No day-rounded comparisons.** Lateness compares the timestamps themselves
  (`>` vs `<=`), so an order delivered at 23:00 on the estimate date is on time
  and one delivered the next morning is late.
* **Database-side aggregation.** One aggregate statement computes the counts and
  summed seconds; only the division into days happens in Python, as `Decimal`.
  Nothing loads 96k rows to average them in memory.
* **Dialect handling is isolated.** MySQL uses `TIMESTAMPDIFF(SECOND, …)`; SQLite
  (tests) has no such function, so `julianday()` differences are scaled to
  seconds in `_elapsed_seconds`. Nothing else in the metric is engine-specific.
* **Empty database is defined:** zero counts and `"0.00"` for all three decimal
  fields.

### `GET /api/v1/analytics/products/top`

**Definition:** best-selling products. Each `order_items` row is one sold item,
`freight_value` is excluded, and **every order status** is counted — `orders` is
never joined, so `total_revenue` reconciles with the all-status `/revenue`
total. Sorted by `units_sold` descending, then `total_revenue` descending, then
`product_id` ascending.

| Query param | Default | Range |
|---|---|---|
| `limit` | `20` | `1`–`100` (outside → `422`) |
| `offset` | `0` | `0`+ (negative → `422`) |
| `order_status` | *(none)* | `approved`, `canceled`, `created`, `delivered`, `invoiced`, `processing`, `shipped`, `unavailable` (anything else → `422`) |

```json
{
  "products": [
    {"product_id": "aca2eb7d00ea1a7b8ebd4e68314663af", "category_name": "moveis_decoracao",
     "category_name_english": "furniture_decor", "display_category": "furniture_decor",
     "units_sold": 527, "total_revenue": "37608.90", "average_unit_price": "71.36"},
    {"product_id": "99a4788cb24856965c36a24e339b6058", "category_name": "cama_mesa_banho",
     "category_name_english": "bed_bath_table", "display_category": "bed_bath_table",
     "units_sold": 488, "total_revenue": "43025.56", "average_unit_price": "88.17"},
    {"product_id": "422879e10f46682990de24d770e7f83d", "category_name": "ferramentas_jardim",
     "category_name_english": "garden_tools", "display_category": "garden_tools",
     "units_sold": 484, "total_revenue": "26577.22", "average_unit_price": "54.91"}
  ],
  "definition": "Each order_items row is one sold item; freight is excluded and every order status is counted, so revenue matches the all-status total. Sorted by units_sold descending, then total_revenue descending, then product_id ascending.",
  "status_filter": "none",
  "limit": 20,
  "offset": 0,
  "total_results": 32951,
  "returned_results": 20
}
```

Pagination and filtering:

```bash
curl -s "http://127.0.0.1:8000/api/v1/analytics/products/top?limit=10&offset=10"
curl -s "http://127.0.0.1:8000/api/v1/analytics/products/top?order_status=delivered&limit=10"
```

`total_results` counts matching products before `limit`/`offset` — `32951` for
the all-status ranking, fewer when a status is selected. `returned_results` is
the number in this response. Pagination is applied after the full ordering, so
page *n+1* continues exactly where page *n* stopped; `product_id` is unique, so
pages cannot overlap or skip a row. With `order_status` the query joins `orders`
and the `definition`/`status_filter` fields state that only that status counted.
The default (no `order_status`) is unchanged: no join, all statuses.

SQL cross-check:

```sql
SELECT i.product_id, p.product_category_name, t.product_category_name_english,
       COUNT(*) AS units_sold, SUM(i.price) AS total_revenue,
       ROUND(SUM(i.price) / COUNT(*), 2) AS avg_unit_price
FROM order_items i
JOIN products p ON p.product_id = i.product_id
LEFT JOIN category_translation t
       ON t.product_category_name = p.product_category_name
GROUP BY i.product_id, p.product_category_name, t.product_category_name_english
ORDER BY units_sold DESC, total_revenue DESC, i.product_id ASC
LIMIT 20;
```

Verified reconciliation: the API's 20 rows match this query row for row —
ids, categories, unit counts, revenue and average unit price. The first three
are the rows above; the uncategorised product `5a848e4ab52fd5445cdc07aab1c40e48`
(`197` units, `24229.03`, `122.99`) ranks 14th with
`"display_category": "Uncategorized"`.

What this includes and excludes:

* **One row = one sold item.** `order_items` is keyed by
  `(order_id, order_item_id)` and has no quantity column, so `units_sold` is a
  row count. An order with two units of a product has two rows.
* **Merchandise only.** Freight is excluded from both `total_revenue` and
  `average_unit_price`.
* **Every order status.** No join to `orders` and no status filter, so a product
  sold in a canceled order still counts, exactly as in `/revenue`.
* **Products without translations stay visible.** The join to
  `category_translation` is a left join; `pc_gamer` and
  `portateis_cozinha_e_preparadores_de_alimentos` have no translation row, and
  products with no category at all are shown with both category fields `null`.
* **One display label.** `display_category` is English, else Portuguese, else
  `Uncategorized`. The rule uses `is None` checks, so an empty string is never
  relabelled.
* **Deterministic ranking.** Volume first, then revenue, then product id. Ties
  on volume are common (many products sell once), so the revenue break does real
  work and the id break guarantees a stable page.
* **`Decimal`, two decimals, half-up.** `average_unit_price` is
  `total_revenue / units_sold` computed in Python from the exact summed decimal.
* **Empty database is defined:** an empty `products` list.

### `GET /api/v1/analytics/orders/summary`

**Definition:** all-status merchandise value from `order_items`, freight
excluded. The denominator is orders represented in `order_items`
(`COUNT(DISTINCT order_id)`): an order with multiple item rows counts **once**,
and orders with no items never enter it. No order-status filter.

```json
{
  "orders_with_items": 98666,
  "order_items_counted": 112650,
  "total_merchandise_revenue": "13591643.70",
  "average_order_value": "137.75",
  "average_items_per_order": "1.14",
  "definition": "All-status merchandise value from order_items: SUM(price) with freight excluded. The denominator is orders represented in order_items (COUNT(DISTINCT order_id)); an order with multiple item rows counts once for average order value. No order-status filter is applied.",
  "status_filter": "none"
}
```

SQL cross-check:

```sql
SELECT COUNT(DISTINCT order_id) AS orders_with_items,
       COUNT(*)                 AS order_items_counted,
       SUM(price)               AS total_merchandise_revenue,
       ROUND(SUM(price) / COUNT(DISTINCT order_id), 2) AS average_order_value,
       ROUND(COUNT(*) / COUNT(DISTINCT order_id), 2)   AS average_items_per_order
FROM order_items;
```

Reconciliation on the loaded dataset: `total_merchandise_revenue` is
`13591643.70`, identical to `/revenue`; `13591643.70 / 98666 = 137.7543…` →
`"137.75"`; `112650 / 98666 = 1.1417…` → `"1.14"`. Freight across the table is
`2251909.54` and is deliberately absent from these numbers.

What this includes and excludes:

* **All order statuses.** `orders` is not joined at all, so canceled, shipped
  and unavailable orders contribute exactly like delivered ones.
* **Merchandise only.** `SUM(order_items.price)`; freight is excluded, which is
  what makes the total match `/revenue`.
* **Distinct-order denominator.** `COUNT(DISTINCT order_id)` counts an order
  once no matter how many item rows it has; `order_items_counted` still reports
  the raw row count, so both questions are answered without conflating them.
* **Only orders with items.** The denominator comes from `order_items`, so an
  order with no items cannot lower the average. There are `99441` orders in the
  dataset but `98666` with items.
* **`Decimal`, two decimals, half-up.** Both averages are divided in Python from
  exact values, so MySQL and SQLite round identically.
* **Empty database is defined:** zero counts and `"0.00"` for both averages.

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
curl -s "http://127.0.0.1:8000/api/v1/analytics/revenue/categories?limit=2&offset=2"
curl -s "http://127.0.0.1:8000/api/v1/analytics/revenue/categories?order_status=delivered&limit=5"
curl -s http://127.0.0.1:8000/api/v1/analytics/customers/repeat
curl -s http://127.0.0.1:8000/api/v1/analytics/reviews/distribution
curl -s http://127.0.0.1:8000/api/v1/analytics/payments/methods
curl -s http://127.0.0.1:8000/api/v1/analytics/delivery/summary
curl -s "http://127.0.0.1:8000/api/v1/analytics/products/top?limit=20"
curl -s "http://127.0.0.1:8000/api/v1/analytics/products/top?limit=20&offset=20"
curl -s "http://127.0.0.1:8000/api/v1/analytics/products/top?order_status=delivered&limit=20"
curl -s http://127.0.0.1:8000/api/v1/analytics/orders/summary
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
  api/routes/customers.py   GET /api/v1/analytics/customers/repeat
  api/routes/reviews.py     GET /api/v1/analytics/reviews/distribution
  api/routes/payments.py    GET /api/v1/analytics/payments/methods
  api/routes/delivery.py    GET /api/v1/analytics/delivery/summary
  api/routes/products.py    GET /api/v1/analytics/products/top
  api/routes/orders.py      GET /api/v1/analytics/orders/summary
  enums.py                  validated order-status values (shared by route + SQL)
  errors.py                 outage vs. bug classification for SQLAlchemy errors
  request_logging.py        JSON request log, request ids, generic 500s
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
