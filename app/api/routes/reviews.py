"""Customer-satisfaction endpoints.

Separate router from revenue and customer behaviour because this reads
`order_reviews` rather than orders or money. Like the other routes it only maps
the service result onto the response schema.
"""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ...db import get_session
from ...schemas import ReviewDistributionResponse, ReviewScoreRow
from ...services.analytics import AnalyticsService

router = APIRouter(prefix="/reviews", tags=["reviews"])


@router.get(
    "/distribution",
    response_model=ReviewDistributionResponse,
    summary="Review-score distribution",
    description=(
        "Distribution of every row in `order_reviews` across scores 1 through 5. "
        "Counts review rows, not orders or customers, and applies **no order-status "
        "filter** — a review on a canceled order counts like any other.\n\n"
        "`scores` always contains all five buckets in ascending order; a score with "
        "no reviews is returned as `review_count: 0` and `\"0.00\"`. Percentages are "
        "`review_count / total_reviews * 100` as `Decimal`, rounded half-up to two "
        "places. On an empty dataset: `total_reviews: 0`, "
        "`average_review_score: \"0.00\"` and five zero rows."
    ),
)
def get_review_distribution(
    session: Session = Depends(get_session),
) -> ReviewDistributionResponse:
    distribution = AnalyticsService(session).review_distribution()
    return ReviewDistributionResponse(
        total_reviews=distribution.total_reviews,
        average_review_score=distribution.average_review_score,
        scores=[
            ReviewScoreRow(
                score=bucket.score,
                review_count=bucket.review_count,
                percentage=bucket.percentage,
            )
            for bucket in distribution.scores
        ],
    )
