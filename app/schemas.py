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
from typing import List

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
