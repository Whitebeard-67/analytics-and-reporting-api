"""SQLAlchemy models that mirror `sql/schema.sql` one-for-one.

Two rules govern this file:

1. **It describes the existing schema; it does not own it.** Nothing here is
   executed against MySQL. `sql/schema.sql` remains the source of truth, and the
   ingestion pipeline is the only writer. The models exist so the API can build
   typed, quoted queries instead of string-concatenating SQL.

2. **Types stay portable.** Column types are SQLAlchemy generics (`String`,
   `Integer`, `Numeric`, `DateTime`) with MySQL-specific variants attached via
   `with_variant(...)`. On MySQL they render as exactly the declared `CHAR(32)`,
   `INT UNSIGNED`, etc.; on SQLite (used by the tests) they degrade to the
   generic type. That is what lets the same query code run against both.

Money is `Numeric(12, 2)`, never `Float`. Binary floating point cannot represent
values like 0.10 exactly, and for revenue that error accumulates across ~112k
rows. SQLAlchemy returns `Decimal` for `Numeric`, and JSON serialisation is
handled explicitly in `app/schemas.py`.
"""

from datetime import datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
)
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base

# --- Reusable column types -------------------------------------------------
# MySQL renders these as the DDL types from sql/schema.sql; other dialects get
# the generic equivalent, which keeps the test database (SQLite) working.


def _char(length: int):
    """A fixed-width CHAR column on MySQL."""
    return String(length).with_variant(mysql.CHAR(length), "mysql")


def _unsigned_int():
    """INT UNSIGNED on MySQL (range 0..4.29B), plain INTEGER elsewhere."""
    return Integer().with_variant(mysql.INTEGER(unsigned=True), "mysql")


def _unsigned_small_int():
    """SMALLINT UNSIGNED on MySQL (0..65535), plain SMALLINT elsewhere."""
    return SmallInteger().with_variant(mysql.SMALLINT(unsigned=True), "mysql")


def _unsigned_tiny_int():
    """TINYINT UNSIGNED on MySQL (0..255), plain SMALLINT elsewhere.

    SQLite has no 8-bit integer type, so the test database stores the value as a
    SMALLINT. The type is insignificant there; only the MySQL rendering has to
    match `sql/schema.sql` exactly.
    """
    return SmallInteger().with_variant(mysql.TINYINT(unsigned=True), "mysql")


ID = _char(32)  # every Olist primary/foreign key is a 32-char hex hash
ZIP = _char(5)
STATE = _char(2)
MONEY = Numeric(12, 2)


class Customer(Base):
    __tablename__ = "customers"

    customer_id: Mapped[str] = mapped_column(ID, primary_key=True)
    # one physical customer can place several orders, each with its own id
    customer_unique_id: Mapped[str] = mapped_column(ID, nullable=False)
    customer_zip_code_prefix: Mapped[Optional[str]] = mapped_column(ZIP)
    customer_city: Mapped[Optional[str]] = mapped_column(String(100))
    customer_state: Mapped[Optional[str]] = mapped_column(STATE)


class Seller(Base):
    __tablename__ = "sellers"

    seller_id: Mapped[str] = mapped_column(ID, primary_key=True)
    seller_zip_code_prefix: Mapped[Optional[str]] = mapped_column(ZIP)
    seller_city: Mapped[Optional[str]] = mapped_column(String(100))
    seller_state: Mapped[Optional[str]] = mapped_column(STATE)


class CategoryTranslation(Base):
    """Portuguese category name -> English name.

    Kept as a lookup table rather than a column on `products` so the same
    translation serves every product, and so a missing translation does not
    block a product insert.
    """

    __tablename__ = "category_translation"

    product_category_name: Mapped[str] = mapped_column(String(100), primary_key=True)
    product_category_name_english: Mapped[str] = mapped_column(
        String(100), nullable=False
    )


class Product(Base):
    __tablename__ = "products"

    product_id: Mapped[str] = mapped_column(ID, primary_key=True)
    # No FK to category_translation on purpose: two categories in the dataset
    # (`pc_gamer`, `portateis_cozinha_e_preparadores_de_alimentos`) have no
    # translation row, so a FK would reject real products.
    product_category_name: Mapped[Optional[str]] = mapped_column(String(100))
    product_name_length: Mapped[Optional[int]] = mapped_column(_unsigned_small_int())
    product_description_length: Mapped[Optional[int]] = mapped_column(
        _unsigned_small_int()
    )
    product_photos_qty: Mapped[Optional[int]] = mapped_column(_unsigned_small_int())
    product_weight_g: Mapped[Optional[int]] = mapped_column(_unsigned_int())
    product_length_cm: Mapped[Optional[int]] = mapped_column(_unsigned_int())
    product_height_cm: Mapped[Optional[int]] = mapped_column(_unsigned_int())
    product_width_cm: Mapped[Optional[int]] = mapped_column(_unsigned_int())


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        Index("idx_orders_customer", "customer_id"),
        Index("idx_orders_purchase_timestamp", "order_purchase_timestamp"),
        Index("idx_orders_status", "order_status"),
    )

    order_id: Mapped[str] = mapped_column(ID, primary_key=True)
    customer_id: Mapped[str] = mapped_column(
        ID, ForeignKey("customers.customer_id"), nullable=False
    )
    order_status: Mapped[str] = mapped_column(String(20), nullable=False)
    order_purchase_timestamp: Mapped[Optional[datetime]] = mapped_column(DateTime)
    order_approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    order_delivered_carrier_date: Mapped[Optional[datetime]] = mapped_column(DateTime)
    order_delivered_customer_date: Mapped[Optional[datetime]] = mapped_column(DateTime)
    order_estimated_delivery_date: Mapped[Optional[datetime]] = mapped_column(DateTime)


class OrderItem(Base):
    """One line of an order: a product from a seller, at a price.

    Composite primary key `(order_id, order_item_id)` because `order_item_id`
    is only unique *within* an order.
    """

    __tablename__ = "order_items"
    __table_args__ = (
        Index("idx_order_items_product", "product_id"),
        Index("idx_order_items_seller", "seller_id"),
    )

    order_id: Mapped[str] = mapped_column(
        ID, ForeignKey("orders.order_id"), primary_key=True
    )
    order_item_id: Mapped[int] = mapped_column(_unsigned_int(), primary_key=True)
    product_id: Mapped[str] = mapped_column(
        ID, ForeignKey("products.product_id"), nullable=False
    )
    seller_id: Mapped[str] = mapped_column(
        ID, ForeignKey("sellers.seller_id"), nullable=False
    )
    shipping_limit_date: Mapped[Optional[datetime]] = mapped_column(DateTime)
    price: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    freight_value: Mapped[Decimal] = mapped_column(MONEY, nullable=False)


class OrderPayment(Base):
    __tablename__ = "order_payments"

    order_id: Mapped[str] = mapped_column(
        ID, ForeignKey("orders.order_id"), primary_key=True
    )
    payment_sequential: Mapped[int] = mapped_column(
        _unsigned_int(), primary_key=True
    )
    payment_type: Mapped[str] = mapped_column(String(30), nullable=False)
    payment_installments: Mapped[int] = mapped_column(_unsigned_int(), nullable=False)
    payment_value: Mapped[Decimal] = mapped_column(MONEY, nullable=False)


class OrderReview(Base):
    __tablename__ = "order_reviews"
    __table_args__ = (Index("idx_order_reviews_order", "order_id"),)

    # A review id can cover several orders, so the key is the pair.
    review_id: Mapped[str] = mapped_column(ID, primary_key=True)
    order_id: Mapped[str] = mapped_column(
        ID, ForeignKey("orders.order_id"), primary_key=True
    )
    # TINYINT UNSIGNED in sql/schema.sql: scores are 1..5, so one byte
    review_score: Mapped[Optional[int]] = mapped_column(_unsigned_tiny_int())
    review_comment_title: Mapped[Optional[str]] = mapped_column(Text)
    review_comment_message: Mapped[Optional[str]] = mapped_column(Text)
    review_creation_date: Mapped[Optional[datetime]] = mapped_column(DateTime)
    review_answer_timestamp: Mapped[Optional[datetime]] = mapped_column(DateTime)


class Geolocation(Base):
    """Brazilian zip-prefix centroids.

    The only table with a surrogate auto-increment key: the source has 261k
    fully duplicated rows, so the natural columns are not unique.
    """

    __tablename__ = "geolocation"
    __table_args__ = (Index("idx_geolocation_zip_prefix", "geolocation_zip_code_prefix"),)

    geolocation_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(mysql.BIGINT(unsigned=True), "mysql"),
        primary_key=True,
        autoincrement=True,
    )
    geolocation_zip_code_prefix: Mapped[str] = mapped_column(
        ZIP, nullable=False
    )
    geolocation_lat: Mapped[Optional[Decimal]] = mapped_column(Numeric(10, 7))
    geolocation_lng: Mapped[Optional[Decimal]] = mapped_column(Numeric(10, 7))
    geolocation_city: Mapped[Optional[str]] = mapped_column(String(100))
    geolocation_state: Mapped[Optional[str]] = mapped_column(STATE)


__all__ = [
    "Base",
    "Customer",
    "Seller",
    "CategoryTranslation",
    "Product",
    "Order",
    "OrderItem",
    "OrderPayment",
    "OrderReview",
    "Geolocation",
]
