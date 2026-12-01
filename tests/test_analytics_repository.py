"""Tests for the revenue query, at the repository level.

These assert on the SQL result itself, with no HTTP involved, so a failure point
straight at the aggregation rather than at serialisation.
"""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models import Customer, Order, OrderReview
from app.repositories.analytics import (
    UNCATEGORIZED_LABEL,
    delivered_revenue,
    delivery_summary,
    count_categories,
    count_top_products,
    monthly_revenue,
    order_summary,
    payment_methods,
    repeat_customer_summary,
    review_distribution,
    top_products,
    revenue_by_category,
    total_revenue,
)
from tests.factories import (
    seed_category_rows,
    seed_customer_orders,
    seed_delivery_rows,
    seed_monthly_rows,
    seed_order_item_rows,
    seed_payment_rows,
    seed_product_rows,
    seed_revenue_rows,
    seed_review_rows,
)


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


def test_order_summary_counts_a_multi_item_order_once(session: Session) -> None:
    """Three items on one order are one order for average-order-value purposes."""
    seed_order_item_rows(
        session,
        [
            ("a", "p1", "10.00", "3.00"),
            ("a", "p2", "20.00", "4.00"),
            ("a", "p3", "30.00", "5.00"),
            ("b", "p1", "10.00", "0.00"),
        ],
    )

    summary = order_summary(session)

    assert summary.orders_with_items == 2
    assert summary.order_items_counted == 4
    assert summary.total_merchandise_revenue == Decimal("70.00")
    assert summary.average_order_value == Decimal("35.00")
    assert summary.average_items_per_order == Decimal("2.00")


def test_order_summary_averages_across_orders_with_different_totals(
    session: Session,
) -> None:
    seed_order_item_rows(
        session,
        [
            ("a", "p1", "10.00", "0.00"),
            ("b", "p1", "20.00", "0.00"),
            ("b", "p2", "10.00", "0.00"),
        ],
    )

    summary = order_summary(session)

    assert summary.orders_with_items == 2
    assert summary.total_merchandise_revenue == Decimal("40.00")
    assert summary.average_order_value == Decimal("20.00")
    assert summary.average_items_per_order == Decimal("1.50")


def test_order_summary_rounds_both_averages(session: Session) -> None:
    """30.01 / 3 = 10.003… -> 10.00 and 4 / 3 = 1.333… -> 1.33."""
    seed_order_item_rows(
        session,
        [
            ("a", "p1", "10.00", "0.00"),
            ("b", "p1", "10.00", "0.00"),
            ("c", "p1", "5.00", "0.00"),
            ("c", "p2", "5.01", "0.00"),
        ],
    )

    summary = order_summary(session)

    assert summary.total_merchandise_revenue == Decimal("30.01")
    assert summary.average_order_value == Decimal("10.00")
    assert summary.average_items_per_order == Decimal("1.33")
    assert isinstance(summary.average_order_value, Decimal)
    assert isinstance(summary.average_items_per_order, Decimal)


def test_order_summary_excludes_freight(session: Session) -> None:
    seed_order_item_rows(
        session,
        [("a", "p1", "10.00", "99.99"), ("a", "p2", "5.00", "0.01")],
    )

    summary = order_summary(session)

    assert summary.total_merchandise_revenue == Decimal("15.00")
    assert summary.average_order_value == Decimal("15.00")


def test_order_summary_empty_dataset(session: Session) -> None:
    summary = order_summary(session)

    assert summary.orders_with_items == 0
    assert summary.order_items_counted == 0
    assert summary.total_merchandise_revenue == Decimal("0.00")
    assert summary.average_order_value == Decimal("0.00")
    assert summary.average_items_per_order == Decimal("0.00")


def test_top_products_counts_multiple_items_of_one_product(
    session: Session,
) -> None:
    seed_product_rows(
        session,
        [
            ("p1", "beleza_saude", "health_beauty", "10.00"),
            ("p1", "beleza_saude", "health_beauty", "15.00"),
            ("p2", "cama_mesa_banho", "bed_bath_table", "20.00"),
        ],
    )

    products = top_products(session)

    assert len(products) == 2
    first, second = products
    assert first.units_sold == 2
    assert first.total_revenue == Decimal("25.00")
    assert first.average_unit_price == Decimal("12.50")
    assert second.units_sold == 1
    assert second.total_revenue == Decimal("20.00")


def test_top_products_ranks_units_then_revenue_then_id(session: Session) -> None:
    seed_product_rows(
        session,
        [
            ("pd", "utilidades_domesticas", "housewares", "1.00"),
            ("pd", "utilidades_domesticas", "housewares", "1.00"),
            ("pd", "utilidades_domesticas", "housewares", "1.00"),
            ("pb", "moveis_decoracao", "furniture_decor", "10.00"),
            ("pb", "moveis_decoracao", "furniture_decor", "20.00"),
            ("pc", "moveis_decoracao", "furniture_decor", "15.00"),
            ("pc", "moveis_decoracao", "furniture_decor", "15.00"),
            ("pa", "moveis_decoracao", "furniture_decor", "5.00"),
            ("pa", "moveis_decoracao", "furniture_decor", "5.00"),
        ],
    )

    products = top_products(session)

    assert [(p.units_sold, p.total_revenue) for p in products] == [
        (3, Decimal("3.00")),
        (2, Decimal("30.00")),
        (2, Decimal("30.00")),
        (2, Decimal("10.00")),
    ]
    # Equal units and equal revenue: the lower product_id must come first.
    assert products[1].product_id < products[2].product_id


def test_top_products_rounds_average_unit_price(session: Session) -> None:
    seed_product_rows(
        session,
        [
            ("pr", "beleza_saude", "health_beauty", "10.00"),
            ("pr", "beleza_saude", "health_beauty", "10.00"),
            ("pr", "beleza_saude", "health_beauty", "10.02"),
        ],
    )

    product = top_products(session)[0]

    assert product.total_revenue == Decimal("30.02")
    assert product.average_unit_price == Decimal("10.01")
    assert isinstance(product.average_unit_price, Decimal)


def test_top_products_category_display_rules(session: Session) -> None:
    seed_product_rows(
        session,
        [
            ("translated", "beleza_saude", "health_beauty", "10.00"),
            ("untranslated", "pc_gamer", None, "10.00"),
            ("uncategorised", None, None, "10.00"),
        ],
    )

    by_id = {p.product_id: p for p in top_products(session)}
    translated = by_id["t0000000000000000000000000000001"]
    untranslated = by_id["t0000000000000000000000000000002"]
    uncategorised = by_id["t0000000000000000000000000000003"]

    assert translated.display_category == "health_beauty"
    assert untranslated.display_category == "pc_gamer"
    assert untranslated.category_name_english is None
    assert uncategorised.display_category == "Uncategorized"
    assert uncategorised.category_name is None
    assert uncategorised.category_name_english is None


def test_top_products_respects_limit(session: Session) -> None:
    seed_product_rows(
        session,
        [
            ("a", None, None, "1.00"),
            ("b", None, None, "1.00"),
            ("b", None, None, "1.00"),
            ("c", None, None, "1.00"),
            ("c", None, None, "1.00"),
            ("c", None, None, "1.00"),
        ],
    )

    assert len(top_products(session, limit=1)) == 1
    assert len(top_products(session, limit=2)) == 2
    assert len(top_products(session)) == 3


def test_top_products_empty_dataset(session: Session) -> None:
    assert top_products(session) == []


def test_delivery_summary_considers_delivered_orders_only(session: Session) -> None:
    seed_delivery_rows(
        session,
        [
            ("delivered", datetime(2018, 1, 1), datetime(2018, 1, 11), datetime(2018, 1, 15)),
            ("canceled", datetime(2018, 1, 1), datetime(2018, 1, 21), datetime(2018, 1, 10)),
            ("shipped", datetime(2018, 1, 1), datetime(2018, 1, 31), datetime(2018, 1, 10)),
        ],
    )

    summary = delivery_summary(session)

    assert summary.delivered_orders == 1
    assert summary.orders_with_delivery_duration == 1
    assert summary.average_delivery_days == Decimal("10.00")
    assert summary.orders_with_delivery_estimate == 1
    assert summary.average_days_vs_estimate == Decimal("-4.00")
    assert summary.late_deliveries == 0
    assert summary.on_time_or_early_deliveries == 1
    assert summary.late_delivery_rate_percent == Decimal("0.00")


def test_delivery_summary_excludes_missing_timestamps_from_denominators(
    session: Session,
) -> None:
    """A missing timestamp is not a zero-day delivery; it leaves that denominator."""
    seed_delivery_rows(
        session,
        [
            ("delivered", datetime(2018, 1, 1), None, datetime(2018, 1, 5)),
            ("delivered", datetime(2018, 1, 1), datetime(2018, 1, 3), None),
            ("delivered", None, datetime(2018, 1, 3), datetime(2018, 1, 5)),
        ],
    )

    summary = delivery_summary(session)

    assert summary.delivered_orders == 3
    assert summary.orders_with_delivery_duration == 1
    assert summary.average_delivery_days == Decimal("2.00")
    assert summary.orders_with_delivery_estimate == 0
    assert summary.average_days_vs_estimate == Decimal("0.00")
    assert summary.late_deliveries == 0
    assert summary.on_time_or_early_deliveries == 0
    assert summary.late_delivery_rate_percent == Decimal("0.00")


def test_delivery_summary_counts_early_on_time_and_late(session: Session) -> None:
    seed_delivery_rows(
        session,
        [
            ("delivered", datetime(2018, 1, 1), datetime(2018, 1, 10), datetime(2018, 1, 15)),
            ("delivered", datetime(2018, 1, 1), datetime(2018, 1, 10), datetime(2018, 1, 10)),
            ("delivered", datetime(2018, 1, 1), datetime(2018, 1, 12), datetime(2018, 1, 10)),
        ],
    )

    summary = delivery_summary(session)

    # Durations 9, 9, 11 days -> 9.666... -> 9.67; variance (-5 + 0 + 2) / 3 = -1.
    assert summary.average_delivery_days == Decimal("9.67")
    assert summary.average_days_vs_estimate == Decimal("-1.00")
    assert summary.late_deliveries == 1
    assert summary.on_time_or_early_deliveries == 2
    assert summary.late_delivery_rate_percent == Decimal("33.33")
    assert summary.late_deliveries + summary.on_time_or_early_deliveries == (
        summary.orders_with_delivery_estimate
    )


def test_delivery_summary_rounds_durations_and_variance(session: Session) -> None:
    """56 hours is 2.333... days and 8 hours is 0.333... days."""
    seed_delivery_rows(
        session,
        [
            (
                "delivered",
                datetime(2018, 1, 1, 0, 0),
                datetime(2018, 1, 3, 8, 0),
                datetime(2018, 1, 3, 0, 0),
            )
        ],
    )

    summary = delivery_summary(session)

    assert summary.average_delivery_days == Decimal("2.33")
    assert summary.average_days_vs_estimate == Decimal("0.33")
    assert summary.late_deliveries == 1
    assert summary.late_delivery_rate_percent == Decimal("100.00")
    assert isinstance(summary.average_delivery_days, Decimal)
    assert isinstance(summary.average_days_vs_estimate, Decimal)


def test_delivery_summary_empty_dataset(session: Session) -> None:
    summary = delivery_summary(session)

    assert summary.delivered_orders == 0
    assert summary.orders_with_delivery_duration == 0
    assert summary.average_delivery_days == Decimal("0.00")
    assert summary.orders_with_delivery_estimate == 0
    assert summary.average_days_vs_estimate == Decimal("0.00")
    assert summary.late_deliveries == 0
    assert summary.on_time_or_early_deliveries == 0
    assert summary.late_delivery_rate_percent == Decimal("0.00")


def test_payment_methods_groups_types_with_orders_and_values(
    session: Session,
) -> None:
    seed_payment_rows(
        session,
        [
            ("o1", "credit_card", 1, "100.00"),
            ("o2", "credit_card", 1, "50.00"),
            ("o3", "boleto", 1, "50.00"),
        ],
    )

    summary = payment_methods(session)

    assert summary.total_payment_records == 3
    assert summary.total_payment_value == Decimal("200.00")
    credit, boleto = summary.methods
    assert credit.payment_type == "credit_card"
    assert credit.payment_records == 2
    assert credit.orders_using_method == 2
    assert credit.total_payment_value == Decimal("150.00")
    assert credit.payment_value_percent == Decimal("75.00")
    assert credit.average_installments == Decimal("1.00")
    assert boleto.payment_type == "boleto"
    assert boleto.payment_records == 1
    assert boleto.payment_value_percent == Decimal("25.00")


def test_payment_methods_multiple_rows_for_one_order(session: Session) -> None:
    """One order paid with two methods appears under both, once each."""
    seed_payment_rows(
        session,
        [
            ("o1", "credit_card", 1, "100.00"),
            ("o1", "voucher", 1, "20.00"),
        ],
    )

    summary = payment_methods(session)

    assert summary.total_payment_records == 2
    assert summary.total_payment_value == Decimal("120.00")
    by_type = {method.payment_type: method for method in summary.methods}
    assert by_type["credit_card"].orders_using_method == 1
    assert by_type["voucher"].orders_using_method == 1
    assert by_type["credit_card"].payment_value_percent == Decimal("83.33")
    assert by_type["voucher"].payment_value_percent == Decimal("16.67")


def test_payment_methods_counts_distinct_orders_per_method(session: Session) -> None:
    """Two credit-card rows on one order are two records but one order."""
    seed_payment_rows(
        session,
        [
            ("o1", "credit_card", 1, "10.00"),
            ("o1", "credit_card", 2, "20.00"),
        ],
    )

    summary = payment_methods(session)

    method = summary.methods[0]
    assert method.payment_records == 2
    assert method.orders_using_method == 1
    assert method.total_payment_value == Decimal("30.00")
    assert method.average_installments == Decimal("1.50")
    assert method.payment_value_percent == Decimal("100.00")


def test_payment_methods_round_percentages_and_averages(session: Session) -> None:
    """200/300 is 66.666…%; mean installments 2.5 must print as 2.50."""
    seed_payment_rows(
        session,
        [
            ("o1", "credit_card", 2, "100.00"),
            ("o2", "credit_card", 3, "100.00"),
            ("o3", "boleto", 1, "100.00"),
        ],
    )

    summary = payment_methods(session)

    by_type = {method.payment_type: method for method in summary.methods}
    assert by_type["credit_card"].payment_value_percent == Decimal("66.67")
    assert by_type["boleto"].payment_value_percent == Decimal("33.33")
    assert by_type["credit_card"].average_installments == Decimal("2.50")
    assert by_type["boleto"].average_installments == Decimal("1.00")
    assert summary.total_payment_value == Decimal("300.00")
    assert all(
        isinstance(getattr(method, field), Decimal)
        for method in summary.methods
        for field in (
            "total_payment_value",
            "payment_value_percent",
            "average_installments",
        )
    )


def test_payment_methods_sums_money_exactly(session: Session) -> None:
    """0.10 + 0.20 is 0.30, not 0.30000000000000004."""
    seed_payment_rows(
        session,
        [
            ("o1", "credit_card", 1, "0.10"),
            ("o2", "boleto", 1, "0.20"),
        ],
    )

    summary = payment_methods(session)

    assert summary.total_payment_value == Decimal("0.30")
    by_type = {method.payment_type: method for method in summary.methods}
    assert by_type["credit_card"].total_payment_value == Decimal("0.10")
    assert by_type["boleto"].total_payment_value == Decimal("0.20")


def test_payment_methods_sorts_by_records_then_name(session: Session) -> None:
    seed_payment_rows(
        session,
        [
            ("o1", "debit_card", 1, "1.00"),
            ("o2", "debit_card", 1, "1.00"),
            ("o3", "boleto", 1, "1.00"),
            ("o4", "credit_card", 1, "1.00"),
        ],
    )

    summary = payment_methods(session)

    assert [method.payment_type for method in summary.methods] == [
        "debit_card",
        "boleto",
        "credit_card",
    ]


def test_payment_methods_empty_dataset(session: Session) -> None:
    summary = payment_methods(session)

    assert summary.total_payment_records == 0
    assert summary.total_payment_value == Decimal("0.00")
    assert summary.methods == []


def test_review_distribution_returns_all_five_buckets(session: Session) -> None:
    seed_review_rows(session, [1, 2, 3, 4, 5])

    distribution = review_distribution(session)

    assert distribution.total_reviews == 5
    assert [bucket.score for bucket in distribution.scores] == [1, 2, 3, 4, 5]
    assert [bucket.review_count for bucket in distribution.scores] == [1, 1, 1, 1, 1]
    assert [bucket.percentage for bucket in distribution.scores] == [
        Decimal("20.00") for _ in range(5)
    ]
    assert distribution.average_review_score == Decimal("3.00")


def test_review_distribution_missing_scores_are_zero(session: Session) -> None:
    """Scores 2, 3 and 4 are absent from the data but must still be returned."""
    seed_review_rows(session, [1, 5])

    distribution = review_distribution(session)

    by_score = {bucket.score: bucket for bucket in distribution.scores}
    assert sorted(by_score) == [1, 2, 3, 4, 5]
    assert by_score[2].review_count == 0
    assert by_score[2].percentage == Decimal("0.00")
    assert by_score[3].review_count == 0
    assert by_score[4].review_count == 0
    assert by_score[5].review_count == 1
    assert by_score[5].percentage == Decimal("50.00")


def test_review_distribution_rounds_to_two_decimals(session: Session) -> None:
    """3 reviews: 66.667% and 33.333% become 66.67 and 33.33; mean 4.333 -> 4.33."""
    seed_review_rows(session, [5, 4, 4])

    distribution = review_distribution(session)

    by_score = {bucket.score: bucket for bucket in distribution.scores}
    assert by_score[4].percentage == Decimal("66.67")
    assert by_score[5].percentage == Decimal("33.33")
    assert isinstance(by_score[4].percentage, Decimal)
    assert distribution.average_review_score == Decimal("4.33")
    assert isinstance(distribution.average_review_score, Decimal)


def test_review_distribution_counts_rows_not_distinct_orders(
    session: Session,
) -> None:
    """Two review rows on one order are two reviews, not one."""
    session.add(Customer(customer_id="c" * 32, customer_unique_id="c" * 32))
    session.add(
        Order(order_id="o" * 32, customer_id="c" * 32, order_status="delivered")
    )
    session.add(OrderReview(review_id="a" * 32, order_id="o" * 32, review_score=5))
    session.add(OrderReview(review_id="b" * 32, order_id="o" * 32, review_score=3))
    session.commit()

    distribution = review_distribution(session)

    assert distribution.total_reviews == 2
    assert distribution.average_review_score == Decimal("4.00")


def test_review_distribution_empty_dataset(session: Session) -> None:
    distribution = review_distribution(session)

    assert distribution.total_reviews == 0
    assert distribution.average_review_score == Decimal("0.00")
    assert [bucket.score for bucket in distribution.scores] == [1, 2, 3, 4, 5]
    assert all(bucket.review_count == 0 for bucket in distribution.scores)
    assert all(
        bucket.percentage == Decimal("0.00") for bucket in distribution.scores
    )


def test_repeat_customers_groups_by_unique_id_not_customer_id(
    session: Session,
) -> None:
    """Three `customer_id` records / orders for one person are one repeat customer."""
    seed_customer_orders(
        session, [("alice", ["delivered", "delivered", "shipped"])]
    )

    summary = repeat_customer_summary(session)

    assert summary.unique_customers == 1
    assert summary.repeat_customers == 1
    assert summary.orders_from_repeat_customers == 3
    assert summary.repeat_customer_rate_percent == Decimal("100.00")


def test_repeat_customers_splits_one_time_from_repeat(session: Session) -> None:
    seed_customer_orders(
        session,
        [
            ("alice", ["delivered"]),  # one-time
            ("bob", ["delivered", "canceled"]),  # repeat
            ("carol", ["shipped", "delivered", "unavailable"]),  # repeat
        ],
    )

    summary = repeat_customer_summary(session)

    assert summary.unique_customers == 3
    assert summary.repeat_customers == 2
    assert summary.orders_from_repeat_customers == 5  # 2 + 3, first orders included
    assert summary.repeat_customer_rate_percent == Decimal("66.67")


def test_repeat_customer_rate_is_an_exact_two_decimal_decimal(
    session: Session,
) -> None:
    """1 of 3 is 33.333...%: the response must be 33.33, not a float."""
    seed_customer_orders(
        session,
        [
            ("alice", ["delivered"]),
            ("bob", ["delivered"]),
            ("carol", ["delivered", "delivered"]),
        ],
    )

    summary = repeat_customer_summary(session)

    assert isinstance(summary.repeat_customer_rate_percent, Decimal)
    assert summary.repeat_customer_rate_percent == Decimal("33.33")


def test_repeat_customer_rate_keeps_trailing_zeros(session: Session) -> None:
    """1 of 8 is exactly 12.5%: it must still be reported as 12.50."""
    seed_customer_orders(
        session,
        [
            ("c1", ["delivered"]),
            ("c2", ["delivered"]),
            ("c3", ["delivered"]),
            ("c4", ["delivered"]),
            ("c5", ["delivered"]),
            ("c6", ["delivered"]),
            ("c7", ["delivered"]),
            ("c8", ["delivered", "delivered"]),
        ],
    )

    summary = repeat_customer_summary(session)

    assert summary.repeat_customer_rate_percent == Decimal("12.50")
    assert f"{summary.repeat_customer_rate_percent:.2f}" == "12.50"


def test_repeat_customers_counts_every_order_status(session: Session) -> None:
    """A canceled and an unavailable order are still two orders placed."""
    seed_customer_orders(session, [("alice", ["canceled", "unavailable"])])

    summary = repeat_customer_summary(session)

    assert summary.repeat_customers == 1
    assert summary.orders_from_repeat_customers == 2
    assert summary.repeat_customer_rate_percent == Decimal("100.00")


def test_single_order_customers_are_never_repeat(session: Session) -> None:
    seed_customer_orders(
        session,
        [("alice", ["delivered"]), ("bob", ["canceled"])],
    )

    summary = repeat_customer_summary(session)

    assert summary.unique_customers == 2
    assert summary.repeat_customers == 0
    assert summary.orders_from_repeat_customers == 0
    assert summary.repeat_customer_rate_percent == Decimal("0.00")


def test_repeat_customers_empty_dataset_returns_zeroes(session: Session) -> None:
    summary = repeat_customer_summary(session)

    assert summary.unique_customers == 0
    assert summary.repeat_customers == 0
    assert summary.orders_from_repeat_customers == 0
    assert summary.repeat_customer_rate_percent == Decimal("0.00")


def test_repeat_customers_ignores_customers_without_orders(session: Session) -> None:
    seed_customer_orders(session, [("alice", ["delivered", "delivered"])])
    session.add(Customer(customer_id="z" * 32, customer_unique_id="z" * 32))
    session.commit()

    summary = repeat_customer_summary(session)

    assert summary.unique_customers == 1
    assert summary.repeat_customers == 1


def test_category_revenue_sums_exact_decimals_and_sorts_by_revenue(
    session: Session,
) -> None:
    seed_category_rows(
        session,
        [
            ("10.10", "a", "A", "delivered"),
            ("0.20", "b", "B", "delivered"),
            ("5.05", "a", "A", "delivered"),  # second product, same category
        ],
    )

    rows = revenue_by_category(session)

    assert [(row.category_name, row.total, row.item_count) for row in rows] == [
        ("a", Decimal("15.15"), 2),
        ("b", Decimal("0.20"), 1),
    ]


def test_category_revenue_keeps_exact_decimals(session: Session) -> None:
    seed_category_rows(
        session,
        [
            ("0.10", "a", "A", "delivered"),
            ("0.10", "a", "A", "delivered"),
            ("0.10", "a", "A", "delivered"),
        ],
    )

    rows = revenue_by_category(session)

    assert isinstance(rows[0].total, Decimal)
    assert rows[0].total == Decimal("0.30")


def test_category_revenue_returns_translated_and_untranslated_names(
    session: Session,
) -> None:
    seed_category_rows(
        session,
        [
            ("3.00", "beleza_saude", "health_beauty", "delivered"),
            ("2.00", "pc_gamer", None, "delivered"),  # no translation row
        ],
    )

    rows = revenue_by_category(session)

    assert [
        (row.category_name, row.category_name_english, row.display_name)
        for row in rows
    ] == [
        ("beleza_saude", "health_beauty", "health_beauty"),
        ("pc_gamer", None, "pc_gamer"),
    ]


def test_category_revenue_groups_products_without_category(
    session: Session,
) -> None:
    """A product with no category is one explicit `Uncategorized` bucket."""
    seed_category_rows(
        session,
        [
            ("4.00", "moveis", "furniture_decor", "delivered"),
            ("1.50", None, None, "delivered"),
            ("0.50", None, None, "canceled"),
        ],
    )

    rows = revenue_by_category(session)

    assert [
        (row.category_name, row.category_name_english, row.display_name)
        for row in rows
    ] == [
        ("moveis", "furniture_decor", "furniture_decor"),
        (None, None, UNCATEGORIZED_LABEL),
    ]
    assert rows[1].total == Decimal("2.00")
    assert rows[1].item_count == 2


def test_category_revenue_counts_every_status(session: Session) -> None:
    seed_category_rows(
        session,
        [
            ("1.00", "a", "A", "delivered"),
            ("2.00", "a", "A", "canceled"),
            ("3.00", "a", "A", "unavailable"),
        ],
    )

    rows = revenue_by_category(session)

    assert rows[0].total == Decimal("6.00")
    assert rows[0].item_count == 3


def test_category_revenue_limits_to_top_categories(session: Session) -> None:
    seed_category_rows(
        session,
        [
            ("1.00", "a", "A", "delivered"),
            ("3.00", "b", "B", "delivered"),
            ("2.00", "c", "C", "delivered"),
        ],
    )

    rows = revenue_by_category(session, limit=2)

    assert [row.category_name for row in rows] == ["b", "c"]


def test_category_revenue_empty_dataset_returns_no_rows(session: Session) -> None:
    assert revenue_by_category(session) == []


def test_category_revenue_rows_add_up_to_total_revenue(session: Session) -> None:
    """Cross-check: per-category sums must reproduce the all-status total."""
    seed_category_rows(
        session,
        [
            ("10.50", "a", "A", "delivered"),
            ("20.00", "b", "B", "canceled"),
            ("0.25", None, None, "shipped"),
            ("1.75", "a", "A", "unavailable"),
        ],
    )

    rows = revenue_by_category(session, limit=100)
    totals = total_revenue(session)

    assert sum(row.total for row in rows) == totals.total
    assert sum(row.item_count for row in rows) == totals.item_count
    assert totals.total == Decimal("32.50")
    assert totals.item_count == 4


def test_monthly_revenue_keeps_exact_decimals(session: Session) -> None:
    seed_monthly_rows(
        session,
        [(datetime(2018, 5, 10, 8, 0), ["0.10", "0.10", "0.10"])],
    )

    rows = monthly_revenue(session)

    assert isinstance(rows[0].total, Decimal)
    assert rows[0].total == Decimal("0.30")


def _seed_ranked_products(session: Session) -> None:
    """Five products with distinct unit counts, so ranking is unambiguous."""
    seed_product_rows(
        session,
        [("p1", None, None, "1.00")]
        + [("p2", None, None, "1.00")] * 2
        + [("p3", None, None, "1.00")] * 3
        + [("p4", None, None, "1.00")] * 4
        + [("p5", None, None, "1.00")] * 5,
    )


def test_top_products_offset_walks_the_same_ranking(session: Session) -> None:
    _seed_ranked_products(session)

    full = [p.product_id for p in top_products(session, limit=100)]
    paged = []
    for offset in range(5):
        paged.extend(
            p.product_id for p in top_products(session, limit=1, offset=offset)
        )

    assert len(full) == 5
    assert paged == full
    assert [p.units_sold for p in top_products(session, limit=2, offset=2)] == [3, 2]


def test_count_top_products_reports_groups_before_pagination(session: Session) -> None:
    _seed_ranked_products(session)

    assert count_top_products(session) == 5
    assert len(top_products(session, limit=2, offset=4)) == 1


def test_top_products_filters_by_order_status(session: Session) -> None:
    seed_product_rows(
        session,
        [
            ("p1", "beleza_saude", "health_beauty", "10.00"),
            ("p1", "beleza_saude", "health_beauty", "15.00"),
            ("p1", "beleza_saude", "health_beauty", "100.00"),
            ("p2", None, None, "50.00"),
            ("p2", None, None, "5.00"),
        ],
        statuses=["delivered", "delivered", "canceled", "canceled", "delivered"],
    )

    all_status = top_products(session)
    delivered = top_products(session, order_status="delivered")
    canceled = top_products(session, order_status="canceled")

    assert [(p.product_id, p.units_sold, p.total_revenue) for p in all_status] == [
        ("t0000000000000000000000000000001", 3, Decimal("125.00")),
        ("t0000000000000000000000000000002", 2, Decimal("55.00")),
    ]
    assert [(p.product_id, p.units_sold, p.total_revenue) for p in delivered] == [
        ("t0000000000000000000000000000001", 2, Decimal("25.00")),
        ("t0000000000000000000000000000002", 1, Decimal("5.00")),
    ]
    assert [(p.product_id, p.units_sold, p.total_revenue) for p in canceled] == [
        ("t0000000000000000000000000000001", 1, Decimal("100.00")),
        ("t0000000000000000000000000000002", 1, Decimal("50.00")),
    ]
    assert count_top_products(session, order_status="delivered") == 2
    assert count_top_products(session, order_status="unavailable") == 0
    assert top_products(session, order_status="unavailable") == []


def test_category_revenue_offset_and_filter(session: Session) -> None:
    seed_category_rows(
        session,
        [
            ("4.00", "a", "A", "delivered"),
            ("3.00", "b", "B", "delivered"),
            ("2.00", "c", "C", "canceled"),
            ("1.00", "d", "D", "canceled"),
        ],
    )

    all_rows = revenue_by_category(session, limit=100)
    middle = revenue_by_category(session, limit=1, offset=1)
    delivered = revenue_by_category(session, limit=100, order_status="delivered")
    canceled = revenue_by_category(session, limit=1, order_status="canceled")

    assert [row.category_name for row in all_rows] == ["a", "b", "c", "d"]
    assert [row.category_name for row in middle] == ["b"]
    assert count_categories(session) == 4
    assert [row.category_name for row in delivered] == ["a", "b"]
    assert count_categories(session, order_status="delivered") == 2
    assert [row.category_name for row in canceled] == ["c"]
    assert count_categories(session, order_status="shipped") == 0
