"""Response models for the HTTP layer.

Pydantic models are the API's contract. They document the exact JSON shape,
validate outgoing data, and appear in the generated OpenAPI docs. Keeping them
separate from the ORM models means a database column rename cannot silently
change the public API.

Money is serialised as a **string** such as `"13591643.70"`. JSON numbers are
IEEE-754 doubles in most clients, and `0.1 + 0.2 != 0.3` in that world; sending
decimals as strings preserves exactness and lets the client choose how to parse
them.
"""

from decimal import Decimal
from typing import List, Optional

from pydantic import BaseModel, Field, field_serializer


def _money(value: Decimal) -> str:
    """Render money with exactly two decimals, e.g. `30.75`, as a JSON string."""
    return f"{value:.2f}"


class HealthResponse(BaseModel):
    status: str = Field(examples=["ok"])
    database: str = Field(examples=["ok"])


class RevenueResponse(BaseModel):
    """Total revenue from order line items.

    Definition: `SUM(order_items.price)` over every row in `order_items`, with
    no status filter. `order_items.price` is the item price only; freight lives
    in `freight_value` and is excluded. The figure therefore answers "what did
    line items sell for", not "what did customers pay in total" (see the README
    for the difference, which is a deliberate modelling decision).
    """

    total_revenue: Decimal = Field(examples=["13591643.70"])
    order_items_counted: int = Field(examples=[112650])
    currency: str = Field(default="BRL", examples=["BRL"])
    definition: str = Field(
        default="SUM(order_items.price)", examples=["SUM(order_items.price)"]
    )

    @field_serializer("total_revenue")
    def _serialise_money(self, value: Decimal) -> str:
        """Always render two decimal places, e.g. `30.75`, never `30.75 float`."""
        return _money(value)


class DeliveredRevenueResponse(BaseModel):
    """Realised revenue: only orders whose status is `delivered`.

    Definition: `SUM(order_items.price)` over `delivered` orders, freight
    excluded. A separate model (rather than an extra field on `RevenueResponse`)
    because the two endpoints return different metrics with different meanings;
    sharing one schema would invite callers to treat them as interchangeable.
    """

    total_revenue: Decimal = Field(examples=["13221498.11"])
    order_items_counted: int = Field(examples=[110197])
    currency: str = Field(default="BRL", examples=["BRL"])
    definition: str = Field(
        default="SUM(order_items.price) for orders with order_status = 'delivered'",
        examples=["SUM(order_items.price) for orders with order_status = 'delivered'"],
    )
    status_filter: str = Field(
        default="delivered",
        examples=["delivered"],
        description="Only `delivered` orders are counted by this endpoint.",
    )

    @field_serializer("total_revenue")
    def _serialise_money(self, value: Decimal) -> str:
        return _money(value)


class MonthlyRevenuePoint(BaseModel):
    """One purchase month of the monthly revenue series."""

    month: str = Field(examples=["2018-01"], description="Order purchase month, `YYYY-MM`.")
    total_revenue: Decimal = Field(examples=["987654.32"])
    order_items_counted: int = Field(examples=[4321])

    @field_serializer("total_revenue")
    def _serialise_money(self, value: Decimal) -> str:
        return _money(value)


class RepeatCustomerResponse(BaseModel):
    """Repeat-purchase summary of the customer base.

    Customers are counted by `customers.customer_unique_id`, the column that
    identifies one real person across orders; `customers.customer_id` is one row
    per order and would make every buyer look like a new customer.

    All order statuses count: an order the customer placed is an order, whether
    it was delivered, canceled or still in flight. Empty database behaviour is
    defined, not an error: all counts are `0` and the rate is `"0.00"`.
    """

    unique_customers: int = Field(
        examples=[96096],
        description="Distinct `customer_unique_id` values with at least one order.",
    )
    repeat_customers: int = Field(
        examples=[2997],
        description="Customers with two or more distinct orders.",
    )
    repeat_customer_rate_percent: Decimal = Field(
        examples=["3.12"],
        description="`repeat_customers / unique_customers * 100`, two decimal places.",
    )
    orders_from_repeat_customers: int = Field(
        examples=[6342],
        description="Every order (any status) belonging to a repeat customer.",
    )
    definition: str = Field(
        default=(
            "Distinct customers by customers.customer_unique_id with at least one "
            "order; a repeat customer has two or more distinct orders. All order "
            "statuses are counted."
        ),
        examples=[
            "Distinct customers by customers.customer_unique_id with at least one "
            "order; a repeat customer has two or more distinct orders. All order "
            "statuses are counted."
        ],
    )
    status_filter: str = Field(
        default="none",
        examples=["none"],
        description="`none` means every order status is counted, not just delivered.",
    )

    @field_serializer("repeat_customer_rate_percent")
    def _serialise_rate(self, value: Decimal) -> str:
        return f"{value:.2f}"


class OrderSummaryResponse(BaseModel):
    """Average order value over merchandise value, all order statuses.

    `orders_with_items` is `COUNT(DISTINCT order_id)` in `order_items`, so an
    order with several item rows counts once. `order_items_counted` is the raw
    row count. Only orders represented in `order_items` enter the denominator;
    orders with no items never do. Freight is excluded. Empty database
    behaviour: zero counts and `"0.00"` for both averages.
    """

    orders_with_items: int = Field(
        examples=[98666],
        description="Distinct `order_id` values present in `order_items`.",
    )
    order_items_counted: int = Field(
        examples=[112650], description="Total rows in `order_items`."
    )
    total_merchandise_revenue: Decimal = Field(
        examples=["13591643.70"],
        description="`SUM(order_items.price)`, freight excluded, all statuses.",
    )
    average_order_value: Decimal = Field(
        examples=["137.75"],
        description="`total_merchandise_revenue / orders_with_items`, two decimals.",
    )
    average_items_per_order: Decimal = Field(
        examples=["1.14"],
        description="`order_items_counted / orders_with_items`, two decimals.",
    )
    definition: str = Field(
        default=(
            "All-status merchandise value from order_items: SUM(price) with freight "
            "excluded. The denominator is orders represented in order_items "
            "(COUNT(DISTINCT order_id)); an order with multiple item rows counts "
            "once for average order value. No order-status filter is applied."
        ),
        examples=[
            "All-status merchandise value from order_items: SUM(price) with freight "
            "excluded. The denominator is orders represented in order_items "
            "(COUNT(DISTINCT order_id)); an order with multiple item rows counts "
            "once for average order value. No order-status filter is applied."
        ],
    )
    status_filter: str = Field(
        default="none",
        examples=["none"],
        description="`none` means every order status is counted.",
    )

    @field_serializer(
        "total_merchandise_revenue",
        "average_order_value",
        "average_items_per_order",
    )
    def _serialise_decimals(self, value: Decimal) -> str:
        return f"{value:.2f}"


class TopProductRow(BaseModel):
    """One ranked product in the top-sellers list."""

    product_id: str = Field(examples=["aca2eb7d00ea1a7b8ebd4e68314663af"])
    category_name: Optional[str] = Field(
        default=None,
        examples=["moveis_decoracao"],
        description="Original Portuguese category, or `null`.",
    )
    category_name_english: Optional[str] = Field(
        default=None,
        examples=["furniture_decor"],
        description="English translation, or `null` when untranslated/uncategorised.",
    )
    display_category: str = Field(
        examples=["furniture_decor"],
        description="English, else Portuguese, else `Uncategorized`.",
    )
    units_sold: int = Field(
        examples=[527], description="`order_items` rows for this product."
    )
    total_revenue: Decimal = Field(
        examples=["37608.90"], description="`SUM(order_items.price)`, freight excluded."
    )
    average_unit_price: Decimal = Field(
        examples=["71.36"],
        description="`total_revenue / units_sold`, two decimal places.",
    )

    @field_serializer("total_revenue", "average_unit_price")
    def _serialise_money(self, value: Decimal) -> str:
        return f"{value:.2f}"


class TopProductsResponse(BaseModel):
    """Best-selling products, ranked.

    Each row in `order_items` is one sold item (`order_items` has no quantity
    column), `freight_value` is excluded, and every order status is counted, so
    `total_revenue` sums to the all-status `/revenue` figure. Products with an
    untranslated category or no category stay visible.

    Empty database behaviour: an empty `products` list.
    """

    products: List[TopProductRow]
    definition: str = Field(
        default=(
            "Each order_items row is one sold item; freight is excluded and every "
            "order status is counted, so revenue matches the all-status total. "
            "Sorted by units_sold descending, then total_revenue descending, then "
            "product_id ascending."
        ),
        examples=[
            "Each order_items row is one sold item; freight is excluded and every "
            "order status is counted, so revenue matches the all-status total. "
            "Sorted by units_sold descending, then total_revenue descending, then "
            "product_id ascending."
        ],
    )
    status_filter: str = Field(
        default="none",
        examples=["none"],
        description=(
            "`none` means every order status is counted; otherwise the single "
            "`order_status` the ranking was filtered to."
        ),
    )
    limit: int = Field(
        ge=1,
        le=100,
        examples=[20],
        description="Maximum number of products returned in this page.",
    )
    offset: int = Field(
        ge=0, examples=[0], description="Number of ranked products skipped."
    )
    total_results: int = Field(
        examples=[32951],
        description="Matching products before `limit` and `offset`.",
    )
    returned_results: int = Field(
        examples=[20], description="Products included in this response."
    )


class DeliverySummaryResponse(BaseModel):
    """Delivery performance, restricted to `order_status = 'delivered'`.

    Timestamps are nullable facts, not zeros: a delivered order without an
    actual-delivery timestamp counts in `delivered_orders` but not in
    `orders_with_delivery_duration`, and one without an estimated date is also
    excluded from `orders_with_delivery_estimate`. That is why there are two
    denominators.

    `average_days_vs_estimate` is `actual - estimated`: negative means early on
    average, positive means late. `average_delivery_days` is measured from
    purchase to actual customer delivery. Both are elapsed days, not calendar
    dates, and both are exact two-decimal strings.

    Empty database behaviour: every count is `0` and every decimal is `"0.00"`.
    """

    delivered_orders: int = Field(
        examples=[96478], description="Orders with `order_status = 'delivered'`."
    )
    orders_with_delivery_duration: int = Field(
        examples=[96470],
        description=(
            "Delivered orders with both purchase and actual-delivery timestamps."
        ),
    )
    average_delivery_days: Decimal = Field(
        examples=["12.56"],
        description="Mean days from purchase to actual customer delivery.",
    )
    orders_with_delivery_estimate: int = Field(
        examples=[96470],
        description=(
            "Delivered orders with purchase, actual-delivery and estimated dates."
        ),
    )
    average_days_vs_estimate: Decimal = Field(
        examples=["-11.18"],
        description=(
            "Mean actual minus estimated days; negative is early, positive is late."
        ),
    )
    late_deliveries: int = Field(
        examples=[7826],
        description="Eligible delivered orders delivered after the estimate.",
    )
    on_time_or_early_deliveries: int = Field(
        examples=[88644],
        description="Eligible delivered orders delivered on or before the estimate.",
    )
    late_delivery_rate_percent: Decimal = Field(
        examples=["8.11"],
        description=(
            "`late_deliveries / orders_with_delivery_estimate * 100`, two decimals."
        ),
    )
    definition: str = Field(
        default=(
            "Delivered orders only. average_delivery_days is the mean elapsed time "
            "from order_purchase_timestamp to order_delivered_customer_date over "
            "delivered orders with both timestamps; average_days_vs_estimate is the "
            "mean of order_delivered_customer_date minus "
            "order_estimated_delivery_date (negative = early) over delivered orders "
            "with both timestamps and an estimate. Orders missing a timestamp are "
            "excluded from the affected denominator, never counted as zero days."
        ),
        examples=[
            "Delivered orders only. average_delivery_days is the mean elapsed time "
            "from order_purchase_timestamp to order_delivered_customer_date over "
            "delivered orders with both timestamps; average_days_vs_estimate is the "
            "mean of order_delivered_customer_date minus "
            "order_estimated_delivery_date (negative = early) over delivered orders "
            "with both timestamps and an estimate. Orders missing a timestamp are "
            "excluded from the affected denominator, never counted as zero days."
        ],
    )
    status_filter: str = Field(
        default="delivered",
        examples=["delivered"],
        description="Fixed to `delivered`: no other status contributes.",
    )

    @field_serializer(
        "average_delivery_days",
        "average_days_vs_estimate",
        "late_delivery_rate_percent",
    )
    def _serialise_decimals(self, value: Decimal) -> str:
        return f"{value:.2f}"


class PaymentMethodRow(BaseModel):
    """One `payment_type` in the payment-method breakdown."""

    payment_type: str = Field(
        examples=["credit_card"], description="`order_payments.payment_type`."
    )
    payment_records: int = Field(
        examples=[76795], description="Rows in `order_payments` with this type."
    )
    orders_using_method: int = Field(
        examples=[76505],
        description="Distinct `order_id`s with at least one record of this type.",
    )
    total_payment_value: Decimal = Field(
        examples=["12542084.19"], description="`SUM(payment_value)` for this type."
    )
    payment_value_percent: Decimal = Field(
        examples=["78.34"],
        description="Share of `total_payment_value`, two decimal places.",
    )
    average_installments: Decimal = Field(
        examples=["3.51"],
        description="Mean `payment_installments` for this type, two decimal places.",
    )

    @field_serializer(
        "total_payment_value",
        "payment_value_percent",
        "average_installments",
    )
    def _serialise_decimals(self, value: Decimal) -> str:
        return f"{value:.2f}"


class PaymentMethodsResponse(BaseModel):
    """Payment-method usage and recorded value.

    This analyses rows in `order_payments`, **not merchandise revenue**:
    `payment_value` is what the customer tendered, and one order may have
    several payment rows and several payment types, so the per-method rows do
    not partition orders. No order-status filter is applied.

    Empty database behaviour: `total_payment_records: 0`,
    `total_payment_value: "0.00"` and an empty `methods` list.
    """

    total_payment_records: int = Field(
        examples=[103886], description="Total rows in `order_payments`."
    )
    total_payment_value: Decimal = Field(
        examples=["16008872.12"],
        description="`SUM(order_payments.payment_value)` across all records.",
    )
    methods: List[PaymentMethodRow]
    definition: str = Field(
        default=(
            "Rows in order_payments grouped by payment_type: payment records, not "
            "merchandise revenue (order_items.price). A single order may have "
            "multiple payment records and multiple payment types. No order-status "
            "filter is applied."
        ),
        examples=[
            "Rows in order_payments grouped by payment_type: payment records, not "
            "merchandise revenue (order_items.price). A single order may have "
            "multiple payment records and multiple payment types. No order-status "
            "filter is applied."
        ],
    )
    status_filter: str = Field(
        default="none",
        examples=["none"],
        description="`none` means every order status is counted.",
    )

    @field_serializer("total_payment_value")
    def _serialise_total(self, value: Decimal) -> str:
        return f"{value:.2f}"


class ReviewScoreRow(BaseModel):
    """One bucket of the review-score distribution."""

    score: int = Field(examples=[5], description="Review score, 1 through 5.")
    review_count: int = Field(
        examples=[57328], description="Rows in `order_reviews` with this score."
    )
    percentage: Decimal = Field(
        examples=["57.78"],
        description="`review_count / total_reviews * 100`, two decimal places.",
    )

    @field_serializer("percentage")
    def _serialise_percentage(self, value: Decimal) -> str:
        return f"{value:.2f}"


class ReviewDistributionResponse(BaseModel):
    """Distribution of review scores across every row in `order_reviews`.

    This counts review rows, not orders and not customers: a review id covering
    several orders is one row per order in the table, and each is counted. No
    order-status filter is applied, so a review on a canceled or undelivered
    order is included exactly like a delivered one.

    `scores` is always five rows, 1 through 5, in ascending order. A score with
    no reviews is returned with `review_count: 0` and `"0.00"` rather than being
    omitted, so a chart can plot the axis without filling gaps client-side.
    Empty database behaviour is defined: `total_reviews: 0`,
    `average_review_score: "0.00"` and five zero rows.
    """

    total_reviews: int = Field(
        examples=[99224], description="Total rows in `order_reviews`."
    )
    average_review_score: Decimal = Field(
        examples=["4.09"],
        description="Mean `review_score` across review rows, two decimal places.",
    )
    scores: List[ReviewScoreRow]
    definition: str = Field(
        default=(
            "Distribution of rows in order_reviews grouped by review_score, with no "
            "order-status filter: every review row counts regardless of its order's "
            "status. Percentages use total_reviews as the denominator."
        ),
        examples=[
            "Distribution of rows in order_reviews grouped by review_score, with no "
            "order-status filter: every review row counts regardless of its order's "
            "status. Percentages use total_reviews as the denominator."
        ],
    )

    @field_serializer("average_review_score")
    def _serialise_average(self, value: Decimal) -> str:
        return f"{value:.2f}"


class CategoryRevenueRow(BaseModel):
    """One product category in the revenue-by-category breakdown.

    `category_name` keeps the original Portuguese value because it is the true
    grouping key; `category_name_english` is `null` when no translation row
    exists. `display_name` is the label a report should print: English if
    translated, otherwise Portuguese, otherwise `Uncategorized`.
    """

    category_name: Optional[str] = Field(
        default=None,
        examples=["beleza_saude"],
        description="Original Portuguese `products.product_category_name`, or null when uncategorized.",
    )
    category_name_english: Optional[str] = Field(
        default=None,
        examples=["health_beauty"],
        description="Translated name, or null when the category has no translation.",
    )
    display_name: str = Field(
        examples=["health_beauty"],
        description=(
            "English name when available, else the Portuguese name, else "
            "`Uncategorized` for products with no category."
        ),
    )
    total_revenue: Decimal = Field(examples=["1412871.99"])
    order_items_counted: int = Field(examples=[9460])

    @field_serializer("total_revenue")
    def _serialise_money(self, value: Decimal) -> str:
        return _money(value)


class CategoryRevenueResponse(BaseModel):
    """Merchandise revenue per product category, largest category first.

    Same definition as `RevenueResponse` — `SUM(order_items.price)`, freight
    excluded, every order status — but grouped by the original Portuguese
    category name. This is **all-status merchandise revenue, not delivered-only
    revenue**; `status_filter: "none"` states that in the payload.

    `limit` trims this to the top N categories by revenue, so summing the
    returned rows only reproduces the total-revenue figure when the limit is at
    least the number of distinct categories.
    """

    categories: List[CategoryRevenueRow]
    currency: str = Field(default="BRL", examples=["BRL"])
    definition: str = Field(
        default="SUM(order_items.price) grouped by products.product_category_name",
        examples=["SUM(order_items.price) grouped by products.product_category_name"],
    )
    status_filter: str = Field(
        default="none",
        examples=["none"],
        description=(
            "`none` means every order status is counted: all-status merchandise "
            "revenue, not delivered-only revenue. Otherwise the single "
            "`order_status` the ranking was filtered to."
        ),
    )
    limit: int = Field(
        ge=1,
        le=100,
        examples=[20],
        description="Maximum number of categories returned in this page.",
    )
    offset: int = Field(
        ge=0, examples=[0], description="Number of ranked categories skipped."
    )
    total_results: int = Field(
        examples=[74],
        description="Matching category groups before `limit` and `offset`.",
    )
    returned_results: int = Field(
        examples=[20], description="Categories included in this response."
    )


class MonthlyRevenueResponse(BaseModel):
    """Merchandise revenue per purchase month, oldest month first.

    Same definition as `RevenueResponse`: `SUM(order_items.price)`, freight
    excluded, and no order-status filter (`status_filter` makes that explicit in
    the payload rather than leaving it implicit). Only orders that have both a
    purchase timestamp and at least one item can appear, because the query joins
    `orders` to `order_items`.
    """

    months: List[MonthlyRevenuePoint]
    currency: str = Field(default="BRL", examples=["BRL"])
    definition: str = Field(
        default="SUM(order_items.price)", examples=["SUM(order_items.price)"]
    )
    status_filter: str = Field(
        default="none",
        examples=["none"],
        description="`none` means every order status is counted, not just delivered.",
    )
