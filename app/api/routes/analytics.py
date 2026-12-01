"""Analytics endpoints.

The route is intentionally dumb: parse the request, call the service, map the
result onto a response schema. No SQL and no arithmetic here, which keeps the
work of defining a metric testable without HTTP.
"""

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ...db import get_session
from ...enums import OrderStatus
from ...schemas import (
    CategoryRevenueResponse,
    CategoryRevenueRow,
    DeliveredRevenueResponse,
    MonthlyRevenuePoint,
    MonthlyRevenueResponse,
    RevenueResponse,
)
from ...services.analytics import AnalyticsService

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get(
    "/revenue",
    response_model=RevenueResponse,
    summary="Total order-item revenue",
    description=(
        "Returns `SUM(order_items.price)` across all line items, plus the number "
        "of items counted. Freight (`freight_value`) is excluded on purpose."
    ),
)
def get_total_revenue(session: Session = Depends(get_session)) -> RevenueResponse:
    totals = AnalyticsService(session).total_revenue()
    return RevenueResponse(
        total_revenue=totals.total,
        order_items_counted=totals.item_count,
    )


@router.get(
    "/revenue/delivered",
    response_model=DeliveredRevenueResponse,
    summary="Delivered-only order-item revenue",
    description=(
        "Realised revenue: `SUM(order_items.price)` for orders whose "
        "`order_status` is `delivered`. Freight is excluded. Canceled, "
        "unavailable, shipped and in-flight orders are **not** counted.\n\n"
        "This is a different metric from `GET /analytics/revenue`, which "
        "deliberately counts every status."
    ),
)
def get_delivered_revenue(
    session: Session = Depends(get_session),
) -> DeliveredRevenueResponse:
    totals = AnalyticsService(session).delivered_revenue()
    return DeliveredRevenueResponse(
        total_revenue=totals.total,
        order_items_counted=totals.item_count,
    )


@router.get(
    "/revenue/categories",
    response_model=CategoryRevenueResponse,
    summary="Merchandise revenue by product category",
    description=(
        "Returns `SUM(order_items.price)` grouped by the original Portuguese "
        "`products.product_category_name`, largest category first. Freight is "
        "excluded. Every order status is counted, so this is **all-status "
        "merchandise revenue, not delivered-only revenue** (see "
        "`GET /analytics/revenue/delivered`).\n\n"
        "Products without a category appear as one `Uncategorized` group. "
        "Categories without a row in `category_translation` keep their "
        "Portuguese name and report `category_name_english: null`.\n\n"
        "Supplying `order_status` joins `orders` and counts only that status; "
        "omitting it keeps the all-status metric. `limit` (default 20, maximum "
        "100) and `offset` (default 0) paginate the sorted ranking, and "
        "`total_results` reports how many categories matched before pagination."
    ),
    responses={
        422: {
            "description": (
                "limit outside 1..100, offset below 0, or an unknown order_status"
            )
        }
    },
)
def get_revenue_by_category(
    limit: int = Query(
        20,
        ge=1,
        le=100,
        description="Maximum number of categories to return, largest revenue first.",
    ),
    offset: int = Query(
        0,
        ge=0,
        description="Number of ranked categories to skip, for pagination.",
    ),
    order_status: Optional[OrderStatus] = Query(
        default=None,
        description=(
            "Count only orders in this status. Omit it to keep the all-status "
            "ranking. Values are the statuses present in the dataset."
        ),
    ),
    session: Session = Depends(get_session),
) -> CategoryRevenueResponse:
    status = order_status.value if order_status is not None else None
    page = AnalyticsService(session).revenue_by_category(
        limit=limit, offset=offset, order_status=status
    )
    definition = "SUM(order_items.price) grouped by products.product_category_name"
    if status is not None:
        definition = (
            "SUM(order_items.price) grouped by products.product_category_name "
            f"for orders with order_status = '{status}'"
        )
    return CategoryRevenueResponse(
        categories=[
            CategoryRevenueRow(
                category_name=row.category_name,
                category_name_english=row.category_name_english,
                display_name=row.display_name,
                total_revenue=row.total,
                order_items_counted=row.item_count,
            )
            for row in page.rows
        ],
        limit=limit,
        offset=offset,
        total_results=page.total_results,
        returned_results=len(page.rows),
        definition=definition,
        status_filter=status if status is not None else "none",
    )


@router.get(
    "/revenue/monthly",
    response_model=MonthlyRevenueResponse,
    summary="Monthly merchandise revenue",
    description=(
        "Returns `SUM(order_items.price)` grouped by the order purchase month "
        "(`orders.order_purchase_timestamp`), oldest month first. Freight is "
        "excluded. Every order status is counted: this is merchandise revenue, "
        "not realised/delivered revenue.\n\n"
        "`start_date` is inclusive and `end_date` is exclusive; both are optional "
        "and are compared against the order purchase timestamp."
    ),
    responses={422: {"description": "Invalid date range or unparseable date"}},
)
def get_monthly_revenue(
    start_date: Optional[date] = Query(
        None,
        description="Inclusive lower bound on order_purchase_timestamp, `YYYY-MM-DD`.",
        examples=["2018-01-01"],
    ),
    end_date: Optional[date] = Query(
        None,
        description=(
            "Exclusive upper bound on order_purchase_timestamp, `YYYY-MM-DD`. "
            "Use the first day of the month *after* the last month you want."
        ),
        examples=["2018-04-01"],
    ),
    session: Session = Depends(get_session),
) -> MonthlyRevenueResponse:
    # FastAPI already turns an unparseable date into a 422. An empty or inverted
    # range is a request mistake too, so it gets the same status rather than a
    # silently empty series.
    if start_date is not None and end_date is not None and start_date >= end_date:
        raise HTTPException(
            status_code=422,
            detail=(
                "start_date must be earlier than end_date: start_date is "
                "inclusive and end_date is exclusive"
            ),
        )

    months = AnalyticsService(session).monthly_revenue(
        start_date=start_date, end_date=end_date
    )
    return MonthlyRevenueResponse(
        months=[
            MonthlyRevenuePoint(
                month=row.month,
                total_revenue=row.total,
                order_items_counted=row.item_count,
            )
            for row in months
        ]
    )
