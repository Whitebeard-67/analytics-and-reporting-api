"""Order-level endpoints.

Separate router from revenue and products because this metric is a per-order
average rather than a total. The route only maps the service result onto the
response schema.
"""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ...db import get_session
from ...schemas import OrderSummaryResponse
from ...services.analytics import AnalyticsService

router = APIRouter(prefix="/orders", tags=["orders"])


@router.get(
    "/summary",
    response_model=OrderSummaryResponse,
    summary="Average order value",
    description=(
        "Merchandise value per order across **all order statuses**. "
        "`total_merchandise_revenue` is `SUM(order_items.price)` with freight "
        "excluded, so it equals the all-status `/revenue` total.\n\n"
        "The denominator is `COUNT(DISTINCT order_id)` from `order_items`, so an "
        "order with several item rows counts once for average order value, and "
        "orders with no items are excluded. `order_items` is queried directly; "
        "`orders` is never joined.\n\n"
        "On an empty database: zero counts and `\"0.00\"` for both averages."
    ),
)
def get_order_summary(
    session: Session = Depends(get_session),
) -> OrderSummaryResponse:
    summary = AnalyticsService(session).order_summary()
    return OrderSummaryResponse(
        orders_with_items=summary.orders_with_items,
        order_items_counted=summary.order_items_counted,
        total_merchandise_revenue=summary.total_merchandise_revenue,
        average_order_value=summary.average_order_value,
        average_items_per_order=summary.average_items_per_order,
    )
