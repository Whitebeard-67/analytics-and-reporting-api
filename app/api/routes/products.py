"""Product-performance endpoints.

Separate router from the revenue endpoints because this is a ranked catalogue
view rather than a single total. The route validates the query parameters and
maps the service result onto the response schema.
"""

from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ...db import get_session
from ...enums import OrderStatus
from ...schemas import TopProductRow, TopProductsResponse
from ...services.analytics import AnalyticsService

router = APIRouter(prefix="/products", tags=["products"])

DEFAULT_DEFINITION = (
    "Each order_items row is one sold item; freight is excluded and every "
    "order status is counted, so revenue matches the all-status total. "
    "Sorted by units_sold descending, then total_revenue descending, then "
    "product_id ascending."
)


def _definition(order_status: Optional[OrderStatus]) -> str:
    """State the ordering and, when filtered, exactly which orders counted."""
    if order_status is None:
        return DEFAULT_DEFINITION
    return (
        "Each order_items row is one sold item; freight is excluded. Only "
        f"orders with order_status = '{order_status.value}' are counted. "
        "Sorted by units_sold descending, then total_revenue descending, then "
        "product_id ascending."
    )


@router.get(
    "/top",
    response_model=TopProductsResponse,
    summary="Top-selling products",
    description=(
        "Products ranked by units sold, with merchandise revenue and average unit "
        "price. Each `order_items` row is one sold item and `freight_value` is "
        "excluded.\n\n"
        "With no `order_status`, every order status is counted — `orders` is "
        "never joined — so revenue reconciles with the all-status `/revenue` "
        "total. Supplying `order_status` joins `orders` and counts only that "
        "status; the response says which one in `status_filter`.\n\n"
        "Products with an untranslated category or no category are still "
        "returned; `display_category` falls back from English to Portuguese to "
        "`Uncategorized`.\n\n"
        "Sorted by `units_sold` descending, then `total_revenue` descending, "
        "then `product_id` ascending, and paginated after sorting. "
        "`total_results` counts matching products before `limit`/`offset`."
    ),
    responses={
        422: {
            "description": (
                "limit outside 1..100, offset below 0, or an unknown order_status"
            )
        }
    },
)
def get_top_products(
    limit: int = Query(
        default=20,
        ge=1,
        le=100,
        description="Maximum number of products to return.",
    ),
    offset: int = Query(
        default=0,
        ge=0,
        description="Number of ranked products to skip, for pagination.",
    ),
    order_status: Optional[OrderStatus] = Query(
        default=None,
        description=(
            "Count only orders in this status. Omit it to keep the all-status "
            "ranking. Values are the statuses present in the dataset."
        ),
    ),
    session: Session = Depends(get_session),
) -> TopProductsResponse:
    page = AnalyticsService(session).top_products(
        limit=limit,
        offset=offset,
        order_status=order_status.value if order_status is not None else None,
    )
    return TopProductsResponse(
        products=[
            TopProductRow(
                product_id=product.product_id,
                category_name=product.category_name,
                category_name_english=product.category_name_english,
                display_category=product.display_category,
                units_sold=product.units_sold,
                total_revenue=product.total_revenue,
                average_unit_price=product.average_unit_price,
            )
            for product in page.rows
        ],
        limit=limit,
        offset=offset,
        total_results=page.total_results,
        returned_results=len(page.rows),
        definition=_definition(order_status),
        status_filter=order_status.value if order_status is not None else "none",
    )
