"""Customer-behaviour endpoints.

Separate router from `/analytics` revenue routes because these answer a question
about people rather than about money. The route stays dumb: no SQL and no
arithmetic, just the service result mapped onto the response schema.
"""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ...db import get_session
from ...schemas import RepeatCustomerResponse
from ...services.analytics import AnalyticsService

router = APIRouter(prefix="/customers", tags=["customers"])


@router.get(
    "/repeat",
    response_model=RepeatCustomerResponse,
    summary="Repeat-customer behaviour",
    description=(
        "Counts distinct customers by `customers.customer_unique_id` — the "
        "column that identifies one real person across orders — and reports how "
        "many placed **two or more distinct orders**. `customers.customer_id` is "
        "one record per order and is deliberately never used as the grouping key.\n\n"
        "Every order status is counted, so this is not a delivered-only metric. "
        "`orders_from_repeat_customers` includes all orders belonging to a repeat "
        "customer, including their first one. An empty database returns zeros and "
        "`\"0.00\"`, not an error."
    ),
)
def get_repeat_customers(
    session: Session = Depends(get_session),
) -> RepeatCustomerResponse:
    summary = AnalyticsService(session).repeat_customer_summary()
    return RepeatCustomerResponse(
        unique_customers=summary.unique_customers,
        repeat_customers=summary.repeat_customers,
        repeat_customer_rate_percent=summary.repeat_customer_rate_percent,
        orders_from_repeat_customers=summary.orders_from_repeat_customers,
    )
