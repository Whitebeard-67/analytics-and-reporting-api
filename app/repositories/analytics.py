"""Analytics queries.

The repository layer is the only place that knows how data is stored. Routes and
services call small functions that take a `Session` and return plain Python
values, so the endpoint tests can assert on numbers without caring about HTTP,
and the query tests do not need a running web server.
"""

from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import ROUND_HALF_UP, Decimal
from typing import List, Optional

from sqlalchemy import String, and_, case, func, select, text
from sqlalchemy.orm import Session

from ..models import (
    CategoryTranslation,
    Customer,
    Order,
    OrderItem,
    OrderPayment,
    OrderReview,
    Product,
)

# The only order status that means the sale was actually fulfilled. Kept as a
# constant so the query and the response `definition` string cannot drift apart.
DELIVERED_STATUS = "delivered"

# Label used when a product has no `product_category_name` at all. Such products
# cannot be grouped under any real category, so they get one explicit bucket
# instead of being silently dropped or merged into an arbitrary category.
UNCATEGORIZED_LABEL = "Uncategorized"

# A repeat customer is one who placed at least this many distinct orders. Kept as
# a named constant because the number appears in the query, the response
# `definition` string and the README, and those must not drift apart.
REPEAT_ORDER_THRESHOLD = 2

# The review score domain. The endpoint always returns exactly these buckets, in
# this order, because a distribution chart needs all five whether or not the data
# fills them.
REVIEW_SCORES = (1, 2, 3, 4, 5)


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
class OrderSummary:
    orders_with_items: int
    order_items_counted: int
    total_merchandise_revenue: Decimal
    average_order_value: Decimal
    average_items_per_order: Decimal


@dataclass(frozen=True)
class TopProduct:
    """One product's sales volume and merchandise revenue.

    `average_unit_price` and `display_category` are properties rather than
    stored fields so the rounding and fallback rules live in one place, exactly
    like `CategoryRevenue.display_name`.
    """

    product_id: str
    category_name: Optional[str]
    category_name_english: Optional[str]
    units_sold: int
    total_revenue: Decimal

    @property
    def average_unit_price(self) -> Decimal:
        """Mean price per sold item, two decimals, half-up.

        `units_sold` is always >= 1 for a row returned by `top_products`, so the
        division cannot fail; the guard is for the dataclass's own safety.
        """
        if self.units_sold == 0:
            return Decimal("0.00")
        return (self.total_revenue / Decimal(self.units_sold)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

    @property
    def display_category(self) -> str:
        """English if translated, else Portuguese, else `Uncategorized`.

        Explicit `is None` checks, matching `CategoryRevenue`: an empty string is
        still a category value from the source data and must not be relabelled.
        """
        if self.category_name_english is not None:
            return self.category_name_english
        if self.category_name is not None:
            return self.category_name
        return UNCATEGORIZED_LABEL


@dataclass(frozen=True)
class TopProductsPage:
    """One page of the product ranking, plus the size of the whole ranking.

    `total_results` is the number of matching product groups **before** `limit`
    and `offset`, so a caller can compute the page count without a second
    endpoint.
    """

    rows: List[TopProduct]
    total_results: int


@dataclass(frozen=True)
class DeliverySummary:
    delivered_orders: int
    orders_with_delivery_duration: int
    average_delivery_days: Decimal
    orders_with_delivery_estimate: int
    average_days_vs_estimate: Decimal
    late_deliveries: int
    on_time_or_early_deliveries: int
    late_delivery_rate_percent: Decimal


@dataclass(frozen=True)
class PaymentMethodBreakdown:
    payment_type: str
    payment_records: int
    orders_using_method: int
    total_payment_value: Decimal
    payment_value_percent: Decimal
    average_installments: Decimal


@dataclass(frozen=True)
class PaymentMethodsSummary:
    total_payment_records: int
    total_payment_value: Decimal
    methods: List[PaymentMethodBreakdown]


@dataclass(frozen=True)
class ReviewScoreBucket:
    score: int
    review_count: int
    percentage: Decimal


@dataclass(frozen=True)
class ReviewDistribution:
    total_reviews: int
    average_review_score: Decimal
    scores: List[ReviewScoreBucket]


@dataclass(frozen=True)
class RepeatCustomerSummary:
    """Repeat-purchase behaviour of the customer base.

    Counts are people, not order records: `unique_customers` is the number of
    distinct `customer_unique_id` values, which is the only column that
    identifies a real customer across orders.
    """

    unique_customers: int
    repeat_customers: int
    repeat_customer_rate_percent: Decimal
    orders_from_repeat_customers: int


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


@dataclass(frozen=True)
class CategoryRevenuePage:
    """One page of the category ranking, plus the number of matching groups."""

    rows: List[CategoryRevenue]
    total_results: int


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


def _elapsed_seconds(start, end, dialect_name: str):
    """SQL expression for `end - start` in whole seconds, portable across engines.

    This is the *only* dialect-specific piece of the delivery metric; every
    average above it is plain `SUM`/`COUNT` arithmetic, so the two databases
    cannot disagree about semantics.

    * MySQL has `TIMESTAMPDIFF(SECOND, a, b)`, which returns an exact integer.
    * SQLite has no `TIMESTAMPDIFF`; `julianday()` differences are days, so
      multiplying by 86400 gives seconds.

    Both return `NULL` when either timestamp is `NULL`, which is exactly the
    "missing timestamp" signal the caller relies on. No `COALESCE` belongs here:
    turning a missing timestamp into zero would invent a 0-day delivery.

    Seconds are summed in SQL rather than averaged, because `AVG` returns a
    float on SQLite. Dividing the exact total by `count * 86400` in Python keeps
    every duration a `Decimal` end to end.
    """
    if dialect_name == "sqlite":
        return (func.julianday(end) - func.julianday(start)) * 86400
    return func.timestampdiff(text("SECOND"), start, end)


def _average_days(total_seconds, count: int) -> Decimal:
    """Convert summed seconds and a row count into average days, two decimals."""
    if count == 0:
        return Decimal("0.00")
    return (
        Decimal(str(total_seconds)) / (Decimal(count) * Decimal("86400"))
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def order_summary(session: Session) -> OrderSummary:
    """Merchandise value per order, across every order status.

    Reads `order_items` alone. `orders` is deliberately **not** joined for two
    reasons: the endpoint includes every status, so no join is needed to filter
    one out; and the denominator must be "orders represented in `order_items`",
    not "orders in the dataset". Orders with no items exist in `orders` and would
    silently lower the average if they were counted.

    `orders_with_items` uses `COUNT(DISTINCT order_id)` because one order can
    have several item rows: an order with three items is **one** order for
    average-order-value purposes. `order_items_counted` is the raw row count, so
    the two figures answer different questions and both are returned.

    Freight is excluded: only `price` is summed, which keeps this consistent with
    `/revenue` and with `/products/top`. `total_merchandise_revenue` is therefore
    the same number `/revenue` reports.

    Both averages are computed in Python from exact values — money is a
    `Decimal` sum and the denominator is an integer — and quantised half-up.
    MySQL's division would return a decimal with an engine-chosen scale, and
    SQLite's would return a float.

    The zero-order case returns `0.00` rather than dividing by zero.
    """
    statement = select(
        func.count(func.distinct(OrderItem.order_id)),
        func.count(),
        func.coalesce(func.sum(OrderItem.price), 0),
    )
    orders_with_items, item_count, total = session.execute(statement).one()

    orders_with_items = int(orders_with_items)
    item_count = int(item_count)
    total = Decimal(str(total)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    if orders_with_items == 0:
        average_order_value = Decimal("0.00")
        average_items_per_order = Decimal("0.00")
    else:
        average_order_value = (
            total / Decimal(orders_with_items)
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        average_items_per_order = (
            Decimal(item_count) / Decimal(orders_with_items)
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    return OrderSummary(
        orders_with_items=orders_with_items,
        order_items_counted=item_count,
        total_merchandise_revenue=total,
        average_order_value=average_order_value,
        average_items_per_order=average_items_per_order,
    )


def _product_ranking(order_status: Optional[str]):
    """Build the grouped product ranking, optionally restricted to one status.

    Shared by `top_products` (the page) and `count_top_products` (the total), so
    the two cannot drift apart and disagree about which groups match.

    `orders` is joined **only** when a status was requested. That keeps the
    default all-status query exactly as it was: no join, no filter, and the
    same rows that reconcile with the all-status `/revenue` total.
    """
    units = func.count()
    revenue = func.coalesce(func.sum(OrderItem.price), 0)

    statement = (
        select(
            OrderItem.product_id,
            Product.product_category_name,
            CategoryTranslation.product_category_name_english,
            units.label("units_sold"),
            revenue.label("total_revenue"),
        )
        .select_from(OrderItem)
        .join(Product, Product.product_id == OrderItem.product_id)
        .outerjoin(
            CategoryTranslation,
            CategoryTranslation.product_category_name
            == Product.product_category_name,
        )
    )
    if order_status is not None:
        # A status is a property of the order, so filtering requires the join.
        # `order_status` arrives from a validated enum, never raw user text.
        statement = statement.join(
            Order, Order.order_id == OrderItem.order_id
        ).where(Order.order_status == order_status)

    return (
        statement.group_by(
            OrderItem.product_id,
            Product.product_category_name,
            CategoryTranslation.product_category_name_english,
        ),
        units,
        revenue,
    )


def top_products(
    session: Session,
    limit: int = 20,
    offset: int = 0,
    order_status: Optional[str] = None,
) -> List[TopProduct]:
    """Best-selling products by units, with merchandise revenue per product.

    Each `order_items` row is one sold item (the table's key is
    `(order_id, order_item_id)`, so a quantity column does not exist). `price` is
    the merchandise value and `freight_value` is excluded, so these rows
    aggregate to the same money `/revenue` reports.

    `orders` is deliberately **not** joined: without a status filter this counts
    every order status, which is what keeps per-product revenue consistent with
    the all-status total. Adding the join would silently turn this into a
    delivered-only metric whose rows no longer add up to `/revenue`.

    Join chain is `order_items -> products -> (LEFT) category_translation`:
    products are inner-joined because an item without a product row cannot be
    attributed a price to a catalogue entry, and the translation is a left join
    because two categories in this dataset have no translation row. Those
    products must still appear, with a `NULL` English name.

    Grouping is by `product_id` (plus the two category columns, which MySQL's
    `ONLY_FULL_GROUP_BY` requires in the select list). `product_id` is the
    primary key of `products`, so no two products merge.

    Sort order is `units_sold DESC, total_revenue DESC, product_id ASC`: the
    revenue break separates products with equal volume, and the id break makes
    the result deterministic when both are equal. Ordering is applied before
    `limit`/`offset`, so pagination walks one stable ranking: every product has
    a unique id, so no row can appear on two pages or be skipped between them.

    `order_status` is optional. `None` keeps the historical all-status query
    (and `orders` is not joined at all); a status restricts the ranking to
    orders in that state, which is a delivered-only view when it is
    `"delivered"`. `total_results` is deliberately *not* computed here — see
    `count_top_products`.

    The average unit price is computed in Python from the exact summed decimal
    so it rounds half-up identically on MySQL and SQLite.
    """
    grouped, units, revenue = _product_ranking(order_status)

    statement = (
        grouped.order_by(
            units.desc(), revenue.desc(), OrderItem.product_id.asc()
        )
        .limit(limit)
        .offset(offset)
    )

    return [
        TopProduct(
            product_id=row.product_id,
            category_name=row.product_category_name,
            category_name_english=row.product_category_name_english,
            units_sold=int(row.units_sold),
            total_revenue=Decimal(str(row.total_revenue)).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            ),
        )
        for row in session.execute(statement).all()
    ]


def count_top_products(
    session: Session, order_status: Optional[str] = None
) -> int:
    """Number of product groups in the ranking, before pagination.

    Wraps the same grouped query `top_products` pages over in a `COUNT(*)`, so
    `total_results` answers "how many rows match this filter" rather than "how
    many rows did you return".
    """
    grouped, _, _ = _product_ranking(order_status)
    statement = select(func.count()).select_from(grouped.subquery())
    return int(session.execute(statement).scalar_one())


def delivery_summary(session: Session) -> DeliverySummary:
    """Delivery performance for `delivered` orders only.

    Timestamps are treated as nullable facts, not as zeros. `order_delivered_customer_date`
    is NULL for 8 delivered orders in this dataset; those orders still count in
    `delivered_orders` but are excluded from the duration average and from the
    estimate comparison. Counting them as 0-day deliveries would drag the
    average down and is the classic bug this metric has to avoid.

    Two separate denominators, on purpose:

    * duration metrics need purchase + actual-delivery timestamps;
    * estimate metrics need those two **plus** the estimated date.

    They happen to coincide here (96470 each) but they are not the same rule,
    and a shared denominator would silently change if either column gained
    nulls.

    One aggregate statement: the conditional `SUM(CASE ...)` expressions count
    eligible rows and total seconds at the same time. Pulling 96k delivered
    orders into Python to average them would move ~10MB and turn a single scan
    into a transfer.

    `late_deliveries` and `on_time_or_early_deliveries` use `>` and `<=` on the
    timestamps themselves, so they partition the estimate-eligible rows exactly
    once; neither compares day-rounded values.

    Because the estimate variance is `actual - estimate`, a negative average
    means deliveries arrive early and a positive one means late.
    """
    dialect_name = session.get_bind().dialect.name

    has_duration = and_(
        Order.order_purchase_timestamp.isnot(None),
        Order.order_delivered_customer_date.isnot(None),
    )
    has_estimate = and_(has_duration, Order.order_estimated_delivery_date.isnot(None))

    delivery_seconds = _elapsed_seconds(
        Order.order_purchase_timestamp,
        Order.order_delivered_customer_date,
        dialect_name,
    )
    estimate_seconds = _elapsed_seconds(
        Order.order_estimated_delivery_date,
        Order.order_delivered_customer_date,
        dialect_name,
    )

    late = and_(
        has_estimate,
        Order.order_delivered_customer_date > Order.order_estimated_delivery_date,
    )
    on_time = and_(
        has_estimate,
        Order.order_delivered_customer_date <= Order.order_estimated_delivery_date,
    )

    statement = (
        select(
            func.count(),
            func.coalesce(func.sum(case((has_duration, 1), else_=0)), 0),
            func.coalesce(func.sum(case((has_duration, delivery_seconds), else_=0)), 0),
            func.coalesce(func.sum(case((has_estimate, 1), else_=0)), 0),
            func.coalesce(func.sum(case((has_estimate, estimate_seconds), else_=0)), 0),
            func.coalesce(func.sum(case((late, 1), else_=0)), 0),
            func.coalesce(func.sum(case((on_time, 1), else_=0)), 0),
        )
        .select_from(Order)
        .where(Order.order_status == DELIVERED_STATUS)
    )

    (
        delivered_orders,
        duration_count,
        duration_seconds_total,
        estimate_count,
        estimate_seconds_total,
        late_count,
        on_time_count,
    ) = session.execute(statement).one()

    estimate_count = int(estimate_count)
    late_count = int(late_count)

    if estimate_count == 0:
        late_rate = Decimal("0.00")
    else:
        late_rate = (
            Decimal(late_count) / Decimal(estimate_count) * Decimal(100)
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    return DeliverySummary(
        delivered_orders=int(delivered_orders),
        orders_with_delivery_duration=int(duration_count),
        average_delivery_days=_average_days(
            duration_seconds_total, int(duration_count)
        ),
        orders_with_delivery_estimate=estimate_count,
        average_days_vs_estimate=_average_days(
            estimate_seconds_total, estimate_count
        ),
        late_deliveries=late_count,
        on_time_or_early_deliveries=int(on_time_count),
        late_delivery_rate_percent=late_rate,
    )


def payment_methods(session: Session) -> PaymentMethodsSummary:
    """Payment-method usage and value across every row in `order_payments`.

    This is a payments metric, not a revenue metric. `payment_value` is the money
    the customer actually tendered, including vouchers — it is **not**
    `SUM(order_items.price)` and must never be reconciled against `/revenue`.
    `/revenue` counts merchandise once per item; this counts each payment record,
    so an order paid with a voucher plus a credit card appears in both methods.

    Two queries on purpose:

    * one aggregate over the whole table for the totals, so
      `total_payment_value` cannot double-count rows that belong to two methods;
    * one grouped query for the per-method rows.

    `orders` is deliberately **not** joined and no status filter is applied: a
    payment row exists independently of how the order ended, and joining orders
    would change what "total payment records" means.

    `orders_using_method` counts **distinct** `order_id`s, because one order can
    have several payment rows of the same type (split payments) and the useful
    question is how many orders used the method, not how many rows did.

    `AVG(payment_installments)` is computed from `SUM`/`COUNT` in Python rather
    than SQL: SQLite returns a float for `AVG`, and this endpoint promises
    `Decimal` end to end. Percentages use `Decimal` too and are quantised
    half-up, so both engines produce identical strings.

    Sorting is `payment_records DESC, payment_type ASC`. The name tie-break
    matters because `boleto` and `credit_card` can both have one record in a
    small dataset; without it the row order would depend on the scan.
    """
    totals_statement = select(
        func.count(),
        func.coalesce(func.sum(OrderPayment.payment_value), 0),
    )
    total_records, total_value = session.execute(totals_statement).one()
    total_records = int(total_records)
    total_value = Decimal(str(total_value)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )

    records = func.count()
    statement = (
        select(
            OrderPayment.payment_type,
            records.label("payment_records"),
            func.count(func.distinct(OrderPayment.order_id)).label(
                "orders_using_method"
            ),
            func.coalesce(func.sum(OrderPayment.payment_value), 0).label(
                "total_payment_value"
            ),
            func.coalesce(func.sum(OrderPayment.payment_installments), 0).label(
                "installments_total"
            ),
        )
        .group_by(OrderPayment.payment_type)
        .order_by(records.desc(), OrderPayment.payment_type.asc())
    )

    methods = []
    for row in session.execute(statement).all():
        payment_records = int(row.payment_records)
        method_value = Decimal(str(row.total_payment_value)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        if total_value == 0:
            percent = Decimal("0.00")
        else:
            percent = (method_value / total_value * Decimal(100)).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        average_installments = (
            Decimal(int(row.installments_total)) / Decimal(payment_records)
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        methods.append(
            PaymentMethodBreakdown(
                payment_type=row.payment_type,
                payment_records=payment_records,
                orders_using_method=int(row.orders_using_method),
                total_payment_value=method_value,
                payment_value_percent=percent,
                average_installments=average_installments,
            )
        )

    return PaymentMethodsSummary(
        total_payment_records=total_records,
        total_payment_value=total_value,
        methods=methods,
    )


def review_distribution(session: Session) -> ReviewDistribution:
    """Distribution of `order_reviews` rows across scores 1-5.

    Counts **rows**, not orders and not distinct orders: `order_reviews` is keyed
    by `(review_id, order_id)` because one review id can cover several orders, so
    a `COUNT(DISTINCT order_id)` here would silently drop reviews. Every row is
    one review of one order.

    No status filter and no `orders` join: a review exists on its own, and a
    review left on a canceled order is still a real satisfaction signal. Joining
    `orders` would change the denominator and make this metric disagree with the
    table it claims to describe.

    The grouping query returns only scores that occur. The five-bucket shape, the
    percentages and the average are built here in Python: a `LEFT JOIN` against
    a score list would need a derived table that SQLite and MySQL spell
    differently, and percentages computed in SQL would round differently per
    engine. Doing both in Python with `Decimal` is both portable and exact.

    `review_score` is nullable in the schema even though the loaded data has no
    nulls. NULL rows are counted in `total_reviews` (they are rows in the table)
    but cannot belong to a score bucket or contribute to the average, which is a
    mean of the scores that exist. That keeps `total_reviews` honest about the
    table while the five percentages still use the requested denominator.
    """
    rows = session.execute(
        select(OrderReview.review_score, func.count()).group_by(
            OrderReview.review_score
        )
    ).all()

    counts = {score: int(count) for score, count in rows}
    total_reviews = sum(counts.values())
    scored_reviews = sum(count for score, count in counts.items() if score is not None)
    score_sum = sum(
        int(score) * count for score, count in counts.items() if score is not None
    )

    if scored_reviews == 0:
        average = Decimal("0.00")
    else:
        average = (Decimal(score_sum) / Decimal(scored_reviews)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

    buckets = []
    for score in REVIEW_SCORES:
        review_count = counts.get(score, 0)
        if total_reviews == 0:
            percentage = Decimal("0.00")
        else:
            percentage = (
                Decimal(review_count) / Decimal(total_reviews) * Decimal(100)
            ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        buckets.append(
            ReviewScoreBucket(
                score=score,
                review_count=review_count,
                percentage=percentage,
            )
        )

    return ReviewDistribution(
        total_reviews=total_reviews,
        average_review_score=average,
        scores=buckets,
    )


def repeat_customer_summary(session: Session) -> RepeatCustomerSummary:
    """Return repeat-purchase totals grouped by `customers.customer_unique_id`.

    The dataset gives every order its own `customers.customer_id` row, so a
    person who ordered three times appears as three customer records sharing one
    `customer_unique_id`. Grouping by `customer_id` would therefore report a
    100% one-time-customer base, which is the opposite of the truth. Every
    grouping and count below uses `customer_unique_id`.

    Structure: a subquery first collapses the `customers -> orders` join to one
    row per real customer with the number of **distinct** order ids they placed;
    the outer query then derives all four numbers from that small result. Doing
    the `>= 2` test in the outer query, rather than filtering the subquery, is
    what makes one summary statement able to report the full base, the repeat
    subset and the orders they account for without scanning `orders` twice.

    `COUNT(DISTINCT o.order_id)` is defensive on purpose: `orders.order_id` is a
    primary key today, so the distinct is a no-op, but it keeps the metric
    correct if the join ever fans out (for example if a future query joins
    `order_items` as well). Counting rows instead would inflate a customer's
    order count and promote a one-time buyer to a repeat customer.

    No status filter is applied: an order in any status is still an order the
    customer placed. The response says `status_filter: "none"` so that is not
    left implicit.

    The percentage is computed in Python with `Decimal`, not SQL division. MySQL
    and SQLite disagree on integer division and on how many decimals a division
    keeps; doing the arithmetic here gives the same two-decimal, half-up result
    on both. A separate `unique_customers == 0` branch avoids a division by zero
    on an empty database and reports `0.00`, not `null`.
    """
    per_customer = (
        select(
            Customer.customer_unique_id.label("customer_unique_id"),
            func.count(func.distinct(Order.order_id)).label("order_count"),
        )
        .select_from(Customer)
        .join(Order, Order.customer_id == Customer.customer_id)
        .group_by(Customer.customer_unique_id)
        .subquery()
    )

    is_repeat = per_customer.c.order_count >= REPEAT_ORDER_THRESHOLD

    statement = select(
        func.count(per_customer.c.customer_unique_id),
        func.coalesce(func.sum(case((is_repeat, 1), else_=0)), 0),
        func.coalesce(
            func.sum(case((is_repeat, per_customer.c.order_count), else_=0)), 0
        ),
    )

    unique_customers, repeat_customers, orders_from_repeat = session.execute(
        statement
    ).one()

    unique_customers = int(unique_customers)
    repeat_customers = int(repeat_customers)
    orders_from_repeat = int(orders_from_repeat)

    if unique_customers == 0:
        rate = Decimal("0.00")
    else:
        rate = (
            Decimal(repeat_customers) / Decimal(unique_customers) * Decimal(100)
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    return RepeatCustomerSummary(
        unique_customers=unique_customers,
        repeat_customers=repeat_customers,
        repeat_customer_rate_percent=rate,
        orders_from_repeat_customers=orders_from_repeat,
    )


def _category_ranking(order_status: Optional[str]):
    """Build the grouped category revenue ranking, optionally filtered by status.

    Shared by the page and the count query for the same reason as the product
    ranking: one definition of which categories match. `orders` is joined only
    when a status is requested, so the historical all-status query keeps its
    exact shape and still adds up to `/revenue`.
    """
    revenue = func.coalesce(func.sum(OrderItem.price), 0)

    statement = (
        select(
            Product.product_category_name,
            CategoryTranslation.product_category_name_english,
            revenue.label("total_revenue"),
            func.count(OrderItem.order_id).label("item_count"),
        )
        .select_from(OrderItem)
        .join(Product, Product.product_id == OrderItem.product_id)
        .outerjoin(
            CategoryTranslation,
            CategoryTranslation.product_category_name
            == Product.product_category_name,
        )
    )
    if order_status is not None:
        statement = statement.join(
            Order, Order.order_id == OrderItem.order_id
        ).where(Order.order_status == order_status)

    return (
        statement.group_by(
            Product.product_category_name,
            CategoryTranslation.product_category_name_english,
        ),
        revenue,
    )


def revenue_by_category(
    session: Session,
    limit: int = 20,
    offset: int = 0,
    order_status: Optional[str] = None,
) -> List[CategoryRevenue]:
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
    the same data always returns the same rows in the same order. `offset`
    continues that same ordering on the next page, and the Portuguese name is a
    unique grouping key, so pages cannot overlap.

    `order_status` is optional: `None` keeps the all-status metric unchanged,
    while a status joins `orders` and restricts the ranking to that status. The
    matching-group count is reported separately by `count_categories`.
    """
    grouped, revenue = _category_ranking(order_status)

    statement = (
        grouped.order_by(revenue.desc(), Product.product_category_name.asc())
        .limit(limit)
        .offset(offset)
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


def count_categories(
    session: Session, order_status: Optional[str] = None
) -> int:
    """Number of category groups matching the filter, before pagination."""
    grouped, _ = _category_ranking(order_status)
    statement = select(func.count()).select_from(grouped.subquery())
    return int(session.execute(statement).scalar_one())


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
