"""Analytics queries.

The repository layer is the only place that knows how data is stored. Routes and
services call small functions that take a `Session` and return plain Python
values, so the endpoint tests can assert on numbers without caring about HTTP,
and the query tests do not need a running web server.
"""

from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from typing import List, Optional

from sqlalchemy import String, func, select
from sqlalchemy.orm import Session

from ..models import CategoryTranslation, Order, OrderItem, Product

# The only order status that means the sale was actually fulfilled. Kept as a
# constant so the query and the response `definition` string cannot drift apart.
DELIVERED_STATUS = "delivered"

# Label used when a product has no `product_category_name` at all. Such products
# cannot be grouped under any real category, so they get one explicit bucket
# instead of being silently dropped or merged into an arbitrary category.
UNCATEGORIZED_LABEL = "Uncategorized"


@dataclass(frozen=True)
class RevenueTotals:
    total: Decimal
    item_count: int


@dataclass(frozen=True)
class MonthlyRevenue:
    month: str  # `YYYY-MM`
    total: Decimal
    item_count: int


@dataclass(frozen=True)
class CategoryRevenue:
    """One product category's merchandise revenue.

    `category_name` is the original Portuguese value and stays `None` for
    products with no category. `category_name_english` is `None` either when the
    category has no translation row or when there is no category at all, which
    is why `display_name` exists: callers get one label without having to
    reimplement the fallback rules.
    """

    category_name: Optional[str]
    category_name_english: Optional[str]
    total: Decimal
    item_count: int

    @property
    def display_name(self) -> str:
        """English if translated, else Portuguese, else `Uncategorized`.

        The `is None` checks are explicit rather than truthiness tests: an empty
        string is still a category value from the source data and must not be
        relabelled as uncategorized.
        """
        if self.category_name_english is not None:
            return self.category_name_english
        if self.category_name is not None:
            return self.category_name
        return UNCATEGORIZED_LABEL


def total_revenue(session: Session) -> RevenueTotals:
    """Return `SUM(order_items.price)` and the number of item rows counted.

    The aggregation runs in MySQL, not in Python. Pulling 112k price rows into
    the process to add them up would move ~1MB over the wire and lose the
    database's ability to use an index-only scan; `SELECT SUM(...)` returns a
    single row instead.

    `func.coalesce(..., 0)` makes the empty-table case return `0` rather than
    `NULL`, so callers never have to special-case "no data". One aggregate
    statement is also a consistent snapshot: both numbers come from the same
    read.
    """
    statement = select(
        func.coalesce(func.sum(OrderItem.price), 0),
        func.count(OrderItem.order_id),
    )
    total, item_count = session.execute(statement).one()
    return RevenueTotals(total=Decimal(str(total)), item_count=int(item_count))


def delivered_revenue(session: Session) -> RevenueTotals:
    """Return `SUM(order_items.price)` for delivered orders only.

    Same money column as `total_revenue` (freight excluded), but with an explicit
    `orders.order_status = 'delivered'` filter. This is the *realised* revenue
    metric: an item in a canceled, unavailable, shipped or invoiced order has
    been priced but not delivered, so it must not be counted here.

    `select_from(OrderItem)` plus an inner join is deliberate: the filter is a
    property of the order, so the item rows must be joined to reach it, and an
    item without a matching order cannot be attributed a status at all.

    Keeping this as a separate function rather than a `status=` parameter means
    the existing `/revenue` total keeps its definition (every status) and cannot
    be changed by accident when a new status filter is added.
    """
    statement = (
        select(
            func.coalesce(func.sum(OrderItem.price), 0),
            func.count(OrderItem.order_id),
        )
        .select_from(OrderItem)
        .join(Order, Order.order_id == OrderItem.order_id)
        .where(Order.order_status == DELIVERED_STATUS)
    )
    total, item_count = session.execute(statement).one()
    return RevenueTotals(total=Decimal(str(total)), item_count=int(item_count))


def revenue_by_category(session: Session, limit: int = 20) -> List[CategoryRevenue]:
    """Return `SUM(order_items.price)` per product category, largest first.

    The grouping key is `products.product_category_name` — the **Portuguese**
    source value — and not the translated English label. Two Portuguese
    categories could share an English name (or one could be missing a
    translation), and grouping on the translation would silently merge distinct
    categories in the first case and dump them into a `NULL` bucket in the
    second. Grouping on the original name also means no translation row is
    required for a category to be counted.

    The join chain is `order_items -> products -> (LEFT) category_translation`:

    * inner join to `products`, because an item with no product cannot be
      attributed a category;
    * **left** join to `category_translation`, because two categories in this
      dataset (`pc_gamer`, `portateis_cozinha_e_preparadores_de_alimentos`) have
      no translation row. An inner join would drop those products instead of
      reporting them with a `NULL` English name.

    Products with `product_category_name IS NULL` form one group keyed by
    `NULL`, surfaced as the explicit `Uncategorized` bucket (`display_name`).

    `orders` is deliberately **not** joined: `total_revenue` also reads
    `order_items` alone, so this metric counts every order status and its rows
    add up to exactly the `/revenue` figure. A status filter would need the
    order join, and that is the separate `/revenue/delivered` metric.

    `limit` is applied after ordering, so it is "the top N categories", not an
    arbitrary sample. Ties in revenue break on the Portuguese name ascending, so
    the same data always returns the same rows in the same order.
    """
    revenue = func.coalesce(func.sum(OrderItem.price), 0)

    statement = (
        select(
            Product.product_category_name,
            CategoryTranslation.product_category_name_english,
            revenue.label("total_revenue"),
            func.count(OrderItem.order_id),
        )
        .select_from(OrderItem)
        .join(Product, Product.product_id == OrderItem.product_id)
        .outerjoin(
            CategoryTranslation,
            CategoryTranslation.product_category_name
            == Product.product_category_name,
        )
        .group_by(
            Product.product_category_name,
            CategoryTranslation.product_category_name_english,
        )
        .order_by(revenue.desc(), Product.product_category_name.asc())
        .limit(limit)
    )

    rows = session.execute(statement).all()
    return [
        CategoryRevenue(
            category_name=category_name,
            category_name_english=category_name_english,
            total=Decimal(str(total)),
            item_count=int(item_count),
        )
        for category_name, category_name_english, total, item_count in rows
    ]


def monthly_revenue(
    session: Session,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
) -> List[MonthlyRevenue]:
    """Return `SUM(order_items.price)` per purchase month, oldest month first.

    `orders.order_purchase_timestamp` is the month key, taken from the order
    rather than the item: an item's own timestamp (`shipping_limit_date`) is a
    shipping deadline, not a sale date.

    `start_date` is inclusive and `end_date` is exclusive, so adjacent ranges
    (`[... 2018-03-01)`, `[2018-03-01 ...)`) never double-count a sale at exactly
    midnight. Both bounds compare against the indexed timestamp column.

    The month label is built as `SUBSTR(CAST(ts AS CHAR), 1, 7)`. On MySQL that
    is `'2018-03-14 15:38:43' -> '2018-03'` and on SQLite `'2018-03-14 15:38:43.000000'
    -> '2018-03'`: one expression, both dialects, no `DATE_FORMAT`/`strftime`
    branch. Because the labels are `YYYY-MM`, plain string ordering is also
    chronological ordering, so `ORDER BY` needs no date parsing.

    Orders without a purchase timestamp are skipped explicitly (they cannot be
    attributed to a month); the inner join already drops orders with no items.
    """
    month = func.substr(func.cast(Order.order_purchase_timestamp, String), 1, 7)

    statement = (
        select(
            month.label("month"),
            func.coalesce(func.sum(OrderItem.price), 0),
            func.count(OrderItem.order_id),
        )
        .join(OrderItem, OrderItem.order_id == Order.order_id)
        .where(Order.order_purchase_timestamp.is_not(None))
        .group_by(month)
        .order_by(month)
    )

    if start_date is not None:
        statement = statement.where(
            Order.order_purchase_timestamp >= datetime.combine(start_date, time.min)
        )
    if end_date is not None:
        statement = statement.where(
            Order.order_purchase_timestamp < datetime.combine(end_date, time.min)
        )

    rows = session.execute(statement).all()
    return [
        MonthlyRevenue(
            month=str(month_label),
            total=Decimal(str(total)),
            item_count=int(item_count),
        )
        for month_label, total, item_count in rows
    ]
