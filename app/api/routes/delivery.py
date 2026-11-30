"""Delivery-performance endpoints.

Separate router because this metric is about time-to-customer rather than
revenue, customers or payments. The route only maps the service result onto the
response schema.
"""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ...db import get_session
from ...schemas import DeliverySummaryResponse
from ...services.analytics import AnalyticsService

router = APIRouter(prefix="/delivery", tags=["delivery"])


@router.get(
    "/summary",
    response_model=DeliverySummaryResponse,
    summary="Delivery performance",
    description=(
        "Delivery durations and estimate accuracy for orders with "
        "`order_status = 'delivered'`.\n\n"
        "`average_delivery_days` is the mean elapsed time from "
        "`order_purchase_timestamp` to `order_delivered_customer_date`. "
        "`average_days_vs_estimate` is the mean of actual minus estimated delivery "
        "date: **negative means early**, positive means late.\n\n"
        "Timestamps are nullable, so the two metrics have separate denominators: "
        "duration needs purchase and actual delivery, the estimate comparison also "
        "needs the estimate. An order missing a timestamp is excluded from that "
        "denominator and is never treated as a zero-day delivery.\n\n"
        "On an empty database every count is `0` and every decimal is `\"0.00\"`."
    ),
)
def get_delivery_summary(
    session: Session = Depends(get_session),
) -> DeliverySummaryResponse:
    summary = AnalyticsService(session).delivery_summary()
    return DeliverySummaryResponse(
        delivered_orders=summary.delivered_orders,
        orders_with_delivery_duration=summary.orders_with_delivery_duration,
        average_delivery_days=summary.average_delivery_days,
        orders_with_delivery_estimate=summary.orders_with_delivery_estimate,
        average_days_vs_estimate=summary.average_days_vs_estimate,
        late_deliveries=summary.late_deliveries,
        on_time_or_early_deliveries=summary.on_time_or_early_deliveries,
        late_delivery_rate_percent=summary.late_delivery_rate_percent,
    )
