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
from ..repositories.analytics import (
    CategoryRevenue,
    CategoryRevenuePage,
    DeliverySummary,
    MonthlyRevenue,
    OrderSummary,
    PaymentMethodsSummary,
    RepeatCustomerSummary,
    ReviewDistribution,
    RevenueTotals,
    TopProduct,
    TopProductsPage,
)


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

    def order_summary(self) -> OrderSummary:
        """Average order value: all-status merchandise value per order with items.

        Freight is excluded, and an order with several item rows counts once in
        the denominator.
        """
        return analytics_queries.order_summary(self._session)

    def top_products(
        self,
        limit: int = 20,
        offset: int = 0,
        order_status: Optional[str] = None,
    ) -> TopProductsPage:
        """Best-selling products by units sold, with merchandise revenue.

        Each `order_items` row is one item, freight is excluded, and every order
        status is counted by default, so revenue reconciles with `/revenue`. A
        supplied `order_status` narrows the ranking to that status instead.
        `total_results` counts matching products before `limit`/`offset`.
        """
        rows = analytics_queries.top_products(
            self._session,
            limit=limit,
            offset=offset,
            order_status=order_status,
        )
        total_results = analytics_queries.count_top_products(
            self._session, order_status=order_status
        )
        return TopProductsPage(rows=rows, total_results=total_results)

    def delivery_summary(self) -> DeliverySummary:
        """Delivery performance for delivered orders: durations and lateness.

        Orders missing a timestamp are excluded from the affected denominator
        rather than counted as a zero-day delivery.
        """
        return analytics_queries.delivery_summary(self._session)

    def payment_methods(self) -> PaymentMethodsSummary:
        """Payment-method usage and value from `order_payments` rows.

        Not merchandise revenue: one order can have several payment rows and
        several methods, and no order-status filter is applied.
        """
        return analytics_queries.payment_methods(self._session)

    def review_distribution(self) -> ReviewDistribution:
        """Satisfaction: distribution of `order_reviews` rows across scores 1-5.

        Counts review rows with no order-status filter, and always returns all
        five buckets so a caller never has to infer a missing score.
        """
        return analytics_queries.review_distribution(self._session)

    def repeat_customer_summary(self) -> RepeatCustomerSummary:
        """Repeat-purchase behaviour, grouped by the real customer identity.

        Uses `customers.customer_unique_id`, never `customer_id`: one person can
        own several customer records and grouping by the per-order id would
        report every buyer as a one-time customer.
        """
        return analytics_queries.repeat_customer_summary(self._session)

    def revenue_by_category(
        self,
        limit: int = 20,
        offset: int = 0,
        order_status: Optional[str] = None,
    ) -> CategoryRevenuePage:
        """Merchandise revenue per product category, all order statuses by default.

        Same money definition as `total_revenue` (`SUM(order_items.price)`,
        freight excluded), split by the original Portuguese category name. Rows
        are ordered by revenue descending; `limit`/`offset` page that ordering
        and `total_results` reports the number of matching categories before
        pagination.
        """
        rows = analytics_queries.revenue_by_category(
            self._session,
            limit=limit,
            offset=offset,
            order_status=order_status,
        )
        total_results = analytics_queries.count_categories(
            self._session, order_status=order_status
        )
        return CategoryRevenuePage(rows=rows, total_results=total_results)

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
