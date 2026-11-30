"""Payment-method endpoints.

Separate router from revenue because `order_payments` is not a revenue source:
it records how customers paid, and one order can appear under several methods.
The route only maps the service result onto the response schema.
"""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ...db import get_session
from ...schemas import PaymentMethodRow, PaymentMethodsResponse
from ...services.analytics import AnalyticsService

router = APIRouter(prefix="/payments", tags=["payments"])


@router.get(
    "/methods",
    response_model=PaymentMethodsResponse,
    summary="Payment-method usage and value",
    description=(
        "Groups rows in `order_payments` by `payment_type` and reports how many "
        "records and distinct orders used each method, the recorded payment value "
        "and its share of the total, and the average number of installments.\n\n"
        "This is **not merchandise revenue**: `payment_value` is what the customer "
        "tendered, and one order may have multiple payment records and multiple "
        "payment types. `orders` is never joined and no order-status filter is "
        "applied.\n\n"
        "Sorted by `payment_records` descending, then `payment_type` ascending. On "
        "an empty dataset: zero totals and an empty `methods` list."
    ),
)
def get_payment_methods(
    session: Session = Depends(get_session),
) -> PaymentMethodsResponse:
    summary = AnalyticsService(session).payment_methods()
    return PaymentMethodsResponse(
        total_payment_records=summary.total_payment_records,
        total_payment_value=summary.total_payment_value,
        methods=[
            PaymentMethodRow(
                payment_type=method.payment_type,
                payment_records=method.payment_records,
                orders_using_method=method.orders_using_method,
                total_payment_value=method.total_payment_value,
                payment_value_percent=method.payment_value_percent,
                average_installments=method.average_installments,
            )
            for method in summary.methods
        ],
    )
