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

from ..models import Order, OrderItem

# The only order status that means the sale was actually fulfilled. Kept as a
# constant so the query and the response `definition` string cannot drift apart.
DELIVERED_STATUS = "delivered"


@dataclass(frozen=True)
class RevenueTotals:
    total: Decimal
    item_count: int


@dataclass(frozen=True)
class MonthlyRevenue:
    month: str  # `YYYY-MM`
    total: Decimal
    item_count: int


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
