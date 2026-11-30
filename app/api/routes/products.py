"""Product-performance endpoints.

Separate router from the revenue endpoints because this is a ranked catalogue
view rather than a single total. The route only validates `limit` and maps the
service result onto the response schema.
"""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ...db import get_session
from ...schemas import TopProductRow, TopProductsResponse
from ...services.analytics import AnalyticsService

router = APIRouter(prefix="/products", tags=["products"])


@router.get(
    "/top",
    response_model=TopProductsResponse,
    summary="Top-selling products",
    description=(
        "Products ranked by units sold, with merchandise revenue and average unit "
        "price. Each `order_items` row is one sold item, `freight_value` is "
        "excluded, and every order status is counted — `orders` is never joined, so "
        "revenue reconciles with the all-status `/revenue` total.\n\n"
        "Products with an untranslated category or no category are still returned; "
        "`display_category` falls back from English to Portuguese to "
        "`Uncategorized`.\n\n"
        "Sorted by `units_sold` descending, then `total_revenue` descending, then "
        "`product_id` ascending. `limit` defaults to 20 and must be 1–100."
    ),
)
def get_top_products(
    limit: int = Query(
        default=20,
        ge=1,
        le=100,
        description="Maximum number of products to return.",
    ),
    session: Session = Depends(get_session),
) -> TopProductsResponse:
    products = AnalyticsService(session).top_products(limit=limit)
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
            for product in products
        ],
    )
