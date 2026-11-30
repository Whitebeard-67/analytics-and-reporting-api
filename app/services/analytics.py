"""Analytics service.

This layer exists so the *definition* of a metric is written down once, in
business terms, and can be reused (or combined) independently of HTTP. Today it
is a thin wrapper around the repository; that is fine. The alternative, calling
the repository straight from the route, pushes metric definitions into transport
code and is the thing that becomes painful once a second consumer (a report
script, a background job) appears.
"""

from datetime import date
from typing import List, Optional

from sqlalchemy.orm import Session

from ..repositories import analytics as analytics_queries
from ..repositories.analytics import MonthlyRevenue, RevenueTotals


class AnalyticsService:
    def __init__(self, session: Session) -> None:
        self._session = session

    def total_revenue(self) -> RevenueTotals:
        """Total value of all order line items (`SUM(order_items.price)`)."""
        return analytics_queries.total_revenue(self._session)

    def delivered_revenue(self) -> RevenueTotals:
        """Realised revenue: `SUM(order_items.price)` where the order was delivered.

        Explicitly *not* the same number as `total_revenue`, which counts every
        status. Keeping them as two named metrics is what stops a report from
        silently changing meaning later.
        """
        return analytics_queries.delivered_revenue(self._session)

    def monthly_revenue(
        self,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
    ) -> List[MonthlyRevenue]:
        """Merchandise revenue per purchase month, all order statuses included.

        Dates are an inclusive `start_date` and an exclusive `end_date`.
        """
        return analytics_queries.monthly_revenue(
            self._session, start_date=start_date, end_date=end_date
        )
