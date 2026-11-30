"""Declarative description of the nine Olist tables.

Each `TableSpec` states: the target table, the CSV file, the column mapping and
the natural key. `load_order` follows the foreign-key dependency graph
(parents before children) and mirrors `sql/schema.sql`.

Keep this module in sync with the schema by hand: the spec is the contract the
loader validates CSV headers against, so a renamed or dropped column fails loudly
at the start of a run rather than silently inserting NULLs.
"""

from dataclasses import dataclass
from typing import Optional, Tuple

from .transform import DECIMAL, DATETIME, ID, INT, MONEY, TEXT, Column


@dataclass(frozen=True)
class TableSpec:
    table: str
    csv_file: str
    columns: Tuple[Column, ...]
    key_columns: Tuple[str, ...]
    # `replace=True` for tables with no natural key: delete existing rows, then
    # insert. Geolocation has an auto-increment surrogate key, so an upsert would
    # duplicate all ~1M rows on every rerun.
    replace: bool = False
    note: Optional[str] = None


CUSTOMERS = TableSpec(
    table="customers",
    csv_file="olist_customers_dataset.csv",
    columns=(
        Column("customer_id", "customer_id", ID, required=True),
        Column("customer_unique_id", "customer_unique_id", ID, required=True),
        Column(
            "customer_zip_code_prefix",
            "customer_zip_code_prefix",
            TEXT,
            max_length=5,
            zip_code=True,
        ),
        Column("customer_city", "customer_city", TEXT, max_length=100),
        Column("customer_state", "customer_state", TEXT, max_length=2),
    ),
    key_columns=("customer_id",),
)

SELLERS = TableSpec(
    table="sellers",
    csv_file="olist_sellers_dataset.csv",
    columns=(
        Column("seller_id", "seller_id", ID, required=True),
        Column(
            "seller_zip_code_prefix", "seller_zip_code_prefix", TEXT, max_length=5, zip_code=True
        ),
        Column("seller_city", "seller_city", TEXT, max_length=100),
        Column("seller_state", "seller_state", TEXT, max_length=2),
    ),
    key_columns=("seller_id",),
)

CATEGORY_TRANSLATION = TableSpec(
    table="category_translation",
    csv_file="product_category_name_translation.csv",
    columns=(
        Column("product_category_name", "product_category_name", TEXT, required=True, max_length=100),
        Column(
            "product_category_name_english",
            "product_category_name_english",
            TEXT,
            required=True,
            max_length=100,
        ),
    ),
    key_columns=("product_category_name",),
    note="CSV begins with a UTF-8 BOM; the reader opens files as utf-8-sig.",
)

PRODUCTS = TableSpec(
    table="products",
    csv_file="olist_products_dataset.csv",
    columns=(
        Column("product_id", "product_id", ID, required=True),
        Column("product_category_name", "product_category_name", TEXT, max_length=100),
        # The source headers contain typos ("lenght") that do not match the schema.
        Column("product_name_length", "product_name_lenght", INT),
        Column("product_description_length", "product_description_lenght", INT),
        Column("product_photos_qty", "product_photos_qty", INT),
        Column("product_weight_g", "product_weight_g", INT),
        Column("product_length_cm", "product_length_cm", INT),
        Column("product_height_cm", "product_height_cm", INT),
        Column("product_width_cm", "product_width_cm", INT),
    ),
    key_columns=("product_id",),
    note="610 rows have no category and empty metrics; they become NULL, not ''.",
)

ORDERS = TableSpec(
    table="orders",
    csv_file="olist_orders_dataset.csv",
    columns=(
        Column("order_id", "order_id", ID, required=True),
        Column("customer_id", "customer_id", ID, required=True),
        Column("order_status", "order_status", TEXT, required=True, max_length=20),
        Column("order_purchase_timestamp", "order_purchase_timestamp", DATETIME),
        Column("order_approved_at", "order_approved_at", DATETIME),
        Column("order_delivered_carrier_date", "order_delivered_carrier_date", DATETIME),
        Column("order_delivered_customer_date", "order_delivered_customer_date", DATETIME),
        Column("order_estimated_delivery_date", "order_estimated_delivery_date", DATETIME),
    ),
    key_columns=("order_id",),
)

ORDER_ITEMS = TableSpec(
    table="order_items",
    csv_file="olist_order_items_dataset.csv",
    columns=(
        Column("order_id", "order_id", ID, required=True),
        Column("order_item_id", "order_item_id", INT, required=True, min_value=1),
        Column("product_id", "product_id", ID, required=True),
        Column("seller_id", "seller_id", ID, required=True),
        Column("shipping_limit_date", "shipping_limit_date", DATETIME),
        Column("price", "price", MONEY, required=True),
        Column("freight_value", "freight_value", MONEY, required=True),
    ),
    key_columns=("order_id", "order_item_id"),
)

ORDER_PAYMENTS = TableSpec(
    table="order_payments",
    csv_file="olist_order_payments_dataset.csv",
    columns=(
        Column("order_id", "order_id", ID, required=True),
        Column("payment_sequential", "payment_sequential", INT, required=True, min_value=1),
        Column("payment_type", "payment_type", TEXT, required=True, max_length=30),
        Column("payment_installments", "payment_installments", INT, required=True, min_value=0),
        Column("payment_value", "payment_value", MONEY, required=True),
    ),
    key_columns=("order_id", "payment_sequential"),
)

ORDER_REVIEWS = TableSpec(
    table="order_reviews",
    csv_file="olist_order_reviews_dataset.csv",
    columns=(
        Column("review_id", "review_id", ID, required=True),
        Column("order_id", "order_id", ID, required=True),
        Column("review_score", "review_score", INT, required=True, min_value=1, max_value=5),
        Column("review_comment_title", "review_comment_title", TEXT),
        Column("review_comment_message", "review_comment_message", TEXT),
        Column("review_creation_date", "review_creation_date", DATETIME),
        Column("review_answer_timestamp", "review_answer_timestamp", DATETIME),
    ),
    key_columns=("review_id", "order_id"),
    note="File uses CRLF line endings; csv handles them when opened with newline=''.",
)

GEOLOCATION = TableSpec(
    table="geolocation",
    csv_file="olist_geolocation_dataset.csv",
    columns=(
        Column(
            "geolocation_zip_code_prefix",
            "geolocation_zip_code_prefix",
            TEXT,
            required=True,
            max_length=5,
            zip_code=True,
        ),
        Column("geolocation_lat", "geolocation_lat", DECIMAL, required=True, scale=7),
        Column("geolocation_lng", "geolocation_lng", DECIMAL, required=True, scale=7),
        Column("geolocation_city", "geolocation_city", TEXT, max_length=100),
        Column("geolocation_state", "geolocation_state", TEXT, max_length=2),
    ),
    key_columns=(),
    replace=True,
    note="1,000,163 rows including exact duplicates; load replaces the table.",
)

# Parents before children so every foreign key resolves as rows arrive.
LOAD_ORDER: Tuple[TableSpec, ...] = (
    CUSTOMERS,
    SELLERS,
    CATEGORY_TRANSLATION,
    PRODUCTS,
    ORDERS,
    ORDER_ITEMS,
    ORDER_PAYMENTS,
    ORDER_REVIEWS,
    GEOLOCATION,
)

BY_NAME = {spec.table: spec for spec in LOAD_ORDER}
