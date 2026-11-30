"""Tests for the revenue query, at the repository level.

These assert on the SQL result itself, with no HTTP involved, so a failure point
straight at the aggregation rather than at serialisation.
"""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from app.repositories.analytics import (
    delivered_revenue,
    monthly_revenue,
    total_revenue,
)
from tests.factories import seed_monthly_rows, seed_revenue_rows


def test_sums_every_order_item_price(session: Session) -> None:
    seed_revenue_rows(
        session,
        prices=["10.50", "20.00", "0.25"],
        statuses=["delivered", "canceled", "shipped"],
    )

    totals = total_revenue(session)

    assert totals.total == Decimal("30.75")
    assert totals.item_count == 3


def test_empty_table_returns_zero_not_null(session: Session) -> None:
    totals = total_revenue(session)

    assert totals.total == Decimal("0")
    assert totals.item_count == 0


def test_result_is_decimal_not_float(session: Session) -> None:
    """Money must survive as an exact decimal, so 0.10 x 3 is 0.30, not 0.30000000000000004."""
    seed_revenue_rows(session, prices=["0.10", "0.10", "0.10"])

    totals = total_revenue(session)

    assert isinstance(totals.total, Decimal)
    assert totals.total == Decimal("0.30")


def test_delivered_revenue_counts_only_delivered_orders(session: Session) -> None:
    """Canceled, unavailable and shipped items are priced but not delivered."""
    seed_revenue_rows(
        session,
        prices=["100.00", "50.00", "25.00", "10.00", "5.00"],
        statuses=["delivered", "canceled", "unavailable", "shipped", "delivered"],
    )

    totals = delivered_revenue(session)

    assert totals.total == Decimal("105.00")
    assert totals.item_count == 2


def test_delivered_revenue_keeps_exact_decimals(session: Session) -> None:
    seed_revenue_rows(
        session,
        prices=["0.10", "0.10", "0.10", "999.99"],
        statuses=["delivered", "delivered", "delivered", "shipped"],
    )

    totals = delivered_revenue(session)

    assert isinstance(totals.total, Decimal)
    assert totals.total == Decimal("0.30")
    assert totals.item_count == 3


def test_delivered_revenue_empty_dataset_returns_zero(session: Session) -> None:
    totals = delivered_revenue(session)

    assert totals.total == Decimal("0")
    assert totals.item_count == 0


def test_delivered_revenue_is_zero_when_nothing_was_delivered(
    session: Session,
) -> None:
    seed_revenue_rows(
        session, prices=["10.00", "20.00"], statuses=["canceled", "shipped"]
    )

    totals = delivered_revenue(session)

    assert totals.total == Decimal("0")
    assert totals.item_count == 0


def test_monthly_revenue_groups_by_purchase_month(session: Session) -> None:
    seed_monthly_rows(
        session,
        [
            (datetime(2018, 1, 5, 10, 0), ["10.50", "1.25"]),
            (datetime(2018, 1, 31, 23, 59), ["3.00"]),
            (datetime(2018, 2, 1, 0, 0), ["100.00"]),
            (datetime(2017, 12, 31, 23, 0), ["7.00"]),
        ],
    )

    rows = monthly_revenue(session)

    assert [row.month for row in rows] == ["2017-12", "2018-01", "2018-02"]
    assert [(row.total, row.item_count) for row in rows] == [
        (Decimal("7.00"), 1),
        (Decimal("14.75"), 3),
        (Decimal("100.00"), 1),
    ]


def test_monthly_revenue_empty_dataset_returns_no_months(session: Session) -> None:
    assert monthly_revenue(session) == []


def test_monthly_revenue_counts_every_status(session: Session) -> None:
    """No status filter: canceled and unavailable items still count."""
    seed_monthly_rows(
        session,
        [
            (datetime(2018, 1, 5, 12, 0), ["10.00"]),
            (datetime(2018, 1, 6, 12, 0), ["20.00"]),
            (datetime(2018, 1, 7, 12, 0), ["30.00"]),
        ],
        statuses=["canceled", "unavailable", "delivered"],
    )

    rows = monthly_revenue(session)

    assert rows[0].total == Decimal("60.00")
    assert rows[0].item_count == 3


def test_monthly_revenue_date_filter_is_inclusive_start_exclusive_end(
    session: Session,
) -> None:
    seed_monthly_rows(
        session,
        [
            (datetime(2018, 1, 31, 23, 59), ["1.00"]),  # before start_date
            (datetime(2018, 2, 1, 0, 0), ["2.00"]),  # exactly at start_date: in
            (datetime(2018, 2, 28, 23, 59), ["3.00"]),  # in
            (datetime(2018, 3, 1, 0, 0), ["4.00"]),  # exactly at end_date: out
            (datetime(2018, 3, 5, 12, 0), ["5.00"]),  # after end_date
        ],
    )

    rows = monthly_revenue(
        session, start_date=date(2018, 2, 1), end_date=date(2018, 3, 1)
    )

    assert [row.month for row in rows] == ["2018-02"]
    assert rows[0].total == Decimal("5.00")
    assert rows[0].item_count == 2


def test_monthly_revenue_keeps_exact_decimals(session: Session) -> None:
    seed_monthly_rows(
        session,
        [(datetime(2018, 5, 10, 8, 0), ["0.10", "0.10", "0.10"])],
    )

    rows = monthly_revenue(session)

    assert isinstance(rows[0].total, Decimal)
    assert rows[0].total == Decimal("0.30")
