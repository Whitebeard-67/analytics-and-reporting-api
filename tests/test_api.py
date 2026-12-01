"""End-to-end tests over HTTP, using FastAPI's TestClient.

TestClient calls the ASGI app in-process: real routing, real dependency
injection, real response serialisation, but no network socket and no uvicorn.
"""

from datetime import datetime
from decimal import Decimal
from typing import Iterator

from fastapi.testclient import TestClient
from sqlalchemy.exc import InterfaceError, OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from app.db import get_session
from app.main import app
from tests.factories import (
    seed_category_rows,
    seed_customer_orders,
    seed_delivery_rows,
    seed_monthly_rows,
    seed_order_item_rows,
    seed_payment_rows,
    seed_product_rows,
    seed_review_rows,
    seed_revenue_rows,
)


def test_health_reports_database_ok(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_revenue_endpoint_returns_documented_payload(
    client: TestClient, session: Session
) -> None:
    seed_revenue_rows(session, prices=["10.50", "20.00", "0.25"])

    response = client.get("/api/v1/analytics/revenue")

    assert response.status_code == 200
    body = response.json()
    assert body["total_revenue"] == "30.75"
    assert body["order_items_counted"] == 3
    assert body["currency"] == "BRL"
    assert body["definition"] == "SUM(order_items.price)"


def test_revenue_endpoint_on_empty_dataset(client: TestClient) -> None:
    response = client.get("/api/v1/analytics/revenue")

    assert response.status_code == 200
    assert response.json()["total_revenue"] == "0.00"
    assert response.json()["order_items_counted"] == 0


def test_delivered_revenue_endpoint_returns_delivered_only_payload(
    client: TestClient, session: Session
) -> None:
    seed_revenue_rows(
        session,
        prices=["10.50", "20.00", "0.25"],
        statuses=["delivered", "canceled", "shipped"],
    )

    response = client.get("/api/v1/analytics/revenue/delivered")

    assert response.status_code == 200
    assert response.json() == {
        "total_revenue": "10.50",
        "order_items_counted": 1,
        "currency": "BRL",
        "definition": (
            "SUM(order_items.price) for orders with order_status = 'delivered'"
        ),
        "status_filter": "delivered",
    }


def test_delivered_revenue_endpoint_on_empty_dataset(client: TestClient) -> None:
    response = client.get("/api/v1/analytics/revenue/delivered")

    assert response.status_code == 200
    body = response.json()
    assert body["total_revenue"] == "0.00"
    assert body["order_items_counted"] == 0
    assert body["status_filter"] == "delivered"


def test_total_revenue_endpoint_still_counts_every_status(
    client: TestClient, session: Session
) -> None:
    """Adding the delivered metric must not narrow the original endpoint."""
    seed_revenue_rows(
        session,
        prices=["10.50", "20.00", "0.25"],
        statuses=["delivered", "canceled", "shipped"],
    )

    response = client.get("/api/v1/analytics/revenue")

    assert response.status_code == 200
    assert response.json()["total_revenue"] == "30.75"
    assert response.json()["order_items_counted"] == 3


def test_monthly_revenue_endpoint_returns_chronological_series(
    client: TestClient, session: Session
) -> None:
    seed_monthly_rows(
        session,
        [
            (datetime(2018, 2, 3, 9, 0), ["20.00"]),
            (datetime(2018, 1, 4, 9, 0), ["10.50", "0.25"]),
        ],
    )

    response = client.get("/api/v1/analytics/revenue/monthly")

    assert response.status_code == 200
    body = response.json()
    assert body["months"] == [
        {"month": "2018-01", "total_revenue": "10.75", "order_items_counted": 2},
        {"month": "2018-02", "total_revenue": "20.00", "order_items_counted": 1},
    ]
    assert body["currency"] == "BRL"
    assert body["definition"] == "SUM(order_items.price)"
    assert body["status_filter"] == "none"


def test_monthly_revenue_endpoint_on_empty_dataset(client: TestClient) -> None:
    response = client.get("/api/v1/analytics/revenue/monthly")

    assert response.status_code == 200
    assert response.json()["months"] == []


def test_monthly_revenue_endpoint_applies_date_filter(
    client: TestClient, session: Session
) -> None:
    seed_monthly_rows(
        session,
        [
            (datetime(2018, 1, 15, 12, 0), ["1.00"]),
            (datetime(2018, 2, 15, 12, 0), ["2.00"]),
            (datetime(2018, 3, 15, 12, 0), ["3.00"]),
        ],
    )

    response = client.get(
        "/api/v1/analytics/revenue/monthly",
        params={"start_date": "2018-02-01", "end_date": "2018-03-01"},
    )

    assert response.status_code == 200
    assert response.json()["months"] == [
        {"month": "2018-02", "total_revenue": "2.00", "order_items_counted": 1}
    ]


def test_monthly_revenue_endpoint_rejects_inverted_range(client: TestClient) -> None:
    response = client.get(
        "/api/v1/analytics/revenue/monthly",
        params={"start_date": "2018-03-01", "end_date": "2018-03-01"},
    )

    assert response.status_code == 422
    assert "start_date must be earlier than end_date" in response.json()["detail"]


def test_monthly_revenue_endpoint_rejects_unparseable_date(client: TestClient) -> None:
    response = client.get(
        "/api/v1/analytics/revenue/monthly", params={"start_date": "February"}
    )

    assert response.status_code == 422


def test_category_revenue_endpoint_returns_documented_payload(
    client: TestClient, session: Session
) -> None:
    seed_category_rows(
        session,
        [
            ("10.10", "beleza_saude", "health_beauty", "delivered"),
            ("5.05", "beleza_saude", "health_beauty", "canceled"),
            ("0.20", "pc_gamer", None, "shipped"),
            ("1.00", None, None, "delivered"),
        ],
    )

    response = client.get("/api/v1/analytics/revenue/categories")

    assert response.status_code == 200
    body = response.json()
    assert body["categories"] == [
        {
            "category_name": "beleza_saude",
            "category_name_english": "health_beauty",
            "display_name": "health_beauty",
            "total_revenue": "15.15",
            "order_items_counted": 2,
        },
        {
            "category_name": None,
            "category_name_english": None,
            "display_name": "Uncategorized",
            "total_revenue": "1.00",
            "order_items_counted": 1,
        },
        {
            "category_name": "pc_gamer",
            "category_name_english": None,
            "display_name": "pc_gamer",
            "total_revenue": "0.20",
            "order_items_counted": 1,
        },
    ]
    assert body["currency"] == "BRL"
    assert body["definition"] == (
        "SUM(order_items.price) grouped by products.product_category_name"
    )
    assert body["status_filter"] == "none"


def test_category_revenue_endpoint_applies_limit(
    client: TestClient, session: Session
) -> None:
    seed_category_rows(
        session,
        [
            ("1.00", "a", "A", "delivered"),
            ("3.00", "b", "B", "delivered"),
            ("2.00", "c", "C", "delivered"),
        ],
    )

    response = client.get(
        "/api/v1/analytics/revenue/categories", params={"limit": 2}
    )

    assert response.status_code == 200
    assert [row["category_name"] for row in response.json()["categories"]] == [
        "b",
        "c",
    ]


def test_category_revenue_endpoint_defaults_to_twenty(
    client: TestClient, session: Session
) -> None:
    seed_category_rows(
        session,
        [(f"1.00", f"cat_{index:02d}", f"Cat {index}", "delivered") for index in range(25)],
    )

    response = client.get("/api/v1/analytics/revenue/categories")

    assert response.status_code == 200
    assert len(response.json()["categories"]) == 20


def test_category_revenue_endpoint_rejects_limit_outside_bounds(
    client: TestClient,
) -> None:
    for limit in (0, 101):
        response = client.get(
            "/api/v1/analytics/revenue/categories", params={"limit": limit}
        )
        assert response.status_code == 422, limit


def test_category_revenue_endpoint_accepts_boundary_limits(
    client: TestClient, session: Session
) -> None:
    seed_category_rows(session, [("1.00", "a", "A", "delivered")])

    for limit in (1, 100):
        response = client.get(
            "/api/v1/analytics/revenue/categories", params={"limit": limit}
        )
        assert response.status_code == 200, limit


def test_category_revenue_endpoint_on_empty_dataset(client: TestClient) -> None:
    response = client.get("/api/v1/analytics/revenue/categories")

    assert response.status_code == 200
    body = response.json()
    assert body["categories"] == []
    assert body["status_filter"] == "none"


def test_total_revenue_matches_sum_of_categories(
    client: TestClient, session: Session
) -> None:
    """The category breakdown must not change the total-revenue definition."""
    seed_category_rows(
        session,
        [
            ("10.50", "a", "A", "delivered"),
            ("20.00", "b", "B", "canceled"),
            ("0.25", None, None, "shipped"),
        ],
    )

    total = client.get("/api/v1/analytics/revenue").json()
    categories = client.get(
        "/api/v1/analytics/revenue/categories", params={"limit": 100}
    ).json()["categories"]

    assert total["total_revenue"] == "30.75"
    assert total["order_items_counted"] == 3
    assert sum(Decimal(row["total_revenue"]) for row in categories) == Decimal(
        "30.75"
    )
    assert sum(row["order_items_counted"] for row in categories) == 3


ORDER_SUMMARY_DEFINITION = (
    "All-status merchandise value from order_items: SUM(price) with freight "
    "excluded. The denominator is orders represented in order_items "
    "(COUNT(DISTINCT order_id)); an order with multiple item rows counts "
    "once for average order value. No order-status filter is applied."
)


def test_order_summary_endpoint_returns_documented_payload(
    client: TestClient, session: Session
) -> None:
    seed_order_item_rows(
        session,
        [
            ("a", "p1", "10.00", "2.00"),
            ("a", "p2", "20.00", "3.00"),
            ("b", "p1", "30.00", "1.00"),
        ],
    )

    response = client.get("/api/v1/analytics/orders/summary")

    assert response.status_code == 200
    assert response.json() == {
        "orders_with_items": 2,
        "order_items_counted": 3,
        "total_merchandise_revenue": "60.00",
        "average_order_value": "30.00",
        "average_items_per_order": "1.50",
        "definition": ORDER_SUMMARY_DEFINITION,
        "status_filter": "none",
    }


def test_order_summary_endpoint_on_empty_dataset(client: TestClient) -> None:
    response = client.get("/api/v1/analytics/orders/summary")

    assert response.status_code == 200
    assert response.json() == {
        "orders_with_items": 0,
        "order_items_counted": 0,
        "total_merchandise_revenue": "0.00",
        "average_order_value": "0.00",
        "average_items_per_order": "0.00",
        "definition": ORDER_SUMMARY_DEFINITION,
        "status_filter": "none",
    }


def test_order_summary_endpoint_preserves_existing_endpoints(
    client: TestClient, session: Session
) -> None:
    seed_order_item_rows(
        session,
        [("a", "p1", "10.00", "0.00"), ("a", "p2", "5.00", "0.00")],
    )

    summary = client.get("/api/v1/analytics/orders/summary").json()

    assert summary["orders_with_items"] == 1
    assert client.get("/api/v1/analytics/revenue").json()["total_revenue"] == (
        "15.00"
    )
    assert client.get("/api/v1/analytics/revenue").json()[
        "order_items_counted"
    ] == 2
    assert client.get("/api/v1/analytics/revenue/delivered").json()[
        "total_revenue"
    ] == "15.00"
    assert client.get("/api/v1/analytics/products/top").json()["products"][0][
        "units_sold"
    ] == 1
    assert client.get("/api/v1/analytics/reviews/distribution").json()[
        "total_reviews"
    ] == 0
    assert client.get("/api/v1/analytics/payments/methods").json()[
        "total_payment_records"
    ] == 0


PRODUCTS_DEFINITION = (
    "Each order_items row is one sold item; freight is excluded and every "
    "order status is counted, so revenue matches the all-status total. "
    "Sorted by units_sold descending, then total_revenue descending, then "
    "product_id ascending."
)


def test_top_products_endpoint_returns_documented_payload(
    client: TestClient, session: Session
) -> None:
    seed_product_rows(
        session,
        [
            ("a", "beleza_saude", "health_beauty", "10.00"),
            ("a", "beleza_saude", "health_beauty", "15.00"),
            ("b", None, None, "20.00"),
        ],
    )

    response = client.get("/api/v1/analytics/products/top")

    assert response.status_code == 200
    assert response.json() == {
        "products": [
            {
                "product_id": "t0000000000000000000000000000001",
                "category_name": "beleza_saude",
                "category_name_english": "health_beauty",
                "display_category": "health_beauty",
                "units_sold": 2,
                "total_revenue": "25.00",
                "average_unit_price": "12.50",
            },
            {
                "product_id": "t0000000000000000000000000000002",
                "category_name": None,
                "category_name_english": None,
                "display_category": "Uncategorized",
                "units_sold": 1,
                "total_revenue": "20.00",
                "average_unit_price": "20.00",
            },
        ],
        "definition": PRODUCTS_DEFINITION,
        "status_filter": "none",
        "limit": 20,
        "offset": 0,
        "total_results": 2,
        "returned_results": 2,
    }


def test_top_products_endpoint_limit_validation(
    client: TestClient, session: Session
) -> None:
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

    assert len(client.get("/api/v1/analytics/products/top").json()["products"]) == 3
    assert (
        len(
            client.get("/api/v1/analytics/products/top?limit=1").json()["products"]
        )
        == 1
    )
    assert client.get("/api/v1/analytics/products/top?limit=0").status_code == 422
    assert client.get("/api/v1/analytics/products/top?limit=101").status_code == 422


def test_top_products_endpoint_on_empty_dataset(client: TestClient) -> None:
    response = client.get("/api/v1/analytics/products/top")

    assert response.status_code == 200
    assert response.json() == {
        "products": [],
        "definition": PRODUCTS_DEFINITION,
        "status_filter": "none",
        "limit": 20,
        "offset": 0,
        "total_results": 0,
        "returned_results": 0,
    }


def test_top_products_endpoint_preserves_existing_endpoints(
    client: TestClient, session: Session
) -> None:
    seed_product_rows(
        session,
        [("a", "beleza_saude", "health_beauty", "10.00")],
    )

    top = client.get("/api/v1/analytics/products/top").json()

    assert top["products"][0]["units_sold"] == 1
    assert client.get("/api/v1/analytics/revenue").json()["total_revenue"] == (
        "10.00"
    )
    assert client.get("/api/v1/analytics/revenue/delivered").json()[
        "total_revenue"
    ] == "10.00"
    assert len(
        client.get("/api/v1/analytics/revenue/categories").json()["categories"]
    ) == 1
    assert client.get("/api/v1/analytics/customers/repeat").json()[
        "unique_customers"
    ] == 1
    assert client.get("/api/v1/analytics/reviews/distribution").json()[
        "total_reviews"
    ] == 0
    assert client.get("/api/v1/analytics/delivery/summary").json()[
        "delivered_orders"
    ] == 1


DELIVERY_DEFINITION = (
    "Delivered orders only. average_delivery_days is the mean elapsed time "
    "from order_purchase_timestamp to order_delivered_customer_date over "
    "delivered orders with both timestamps; average_days_vs_estimate is the "
    "mean of order_delivered_customer_date minus "
    "order_estimated_delivery_date (negative = early) over delivered orders "
    "with both timestamps and an estimate. Orders missing a timestamp are "
    "excluded from the affected denominator, never counted as zero days."
)


def test_delivery_summary_endpoint_returns_documented_payload(
    client: TestClient, session: Session
) -> None:
    seed_delivery_rows(
        session,
        [
            ("delivered", datetime(2018, 1, 1), datetime(2018, 1, 10), datetime(2018, 1, 15)),
            ("delivered", datetime(2018, 1, 1), datetime(2018, 1, 10), datetime(2018, 1, 10)),
            ("delivered", datetime(2018, 1, 1), datetime(2018, 1, 12), datetime(2018, 1, 10)),
            ("canceled", datetime(2018, 1, 1), datetime(2018, 1, 30), datetime(2018, 1, 5)),
        ],
    )

    response = client.get("/api/v1/analytics/delivery/summary")

    assert response.status_code == 200
    assert response.json() == {
        "delivered_orders": 3,
        "orders_with_delivery_duration": 3,
        "average_delivery_days": "9.67",
        "orders_with_delivery_estimate": 3,
        "average_days_vs_estimate": "-1.00",
        "late_deliveries": 1,
        "on_time_or_early_deliveries": 2,
        "late_delivery_rate_percent": "33.33",
        "definition": DELIVERY_DEFINITION,
        "status_filter": "delivered",
    }


def test_delivery_summary_endpoint_on_empty_dataset(client: TestClient) -> None:
    response = client.get("/api/v1/analytics/delivery/summary")

    assert response.status_code == 200
    assert response.json() == {
        "delivered_orders": 0,
        "orders_with_delivery_duration": 0,
        "average_delivery_days": "0.00",
        "orders_with_delivery_estimate": 0,
        "average_days_vs_estimate": "0.00",
        "late_deliveries": 0,
        "on_time_or_early_deliveries": 0,
        "late_delivery_rate_percent": "0.00",
        "definition": DELIVERY_DEFINITION,
        "status_filter": "delivered",
    }


def test_delivery_summary_endpoint_preserves_existing_endpoints(
    client: TestClient, session: Session
) -> None:
    seed_delivery_rows(
        session,
        [("delivered", datetime(2018, 1, 1), datetime(2018, 1, 4), datetime(2018, 1, 5))],
    )

    summary = client.get("/api/v1/analytics/delivery/summary").json()

    assert summary["delivered_orders"] == 1
    assert client.get("/api/v1/analytics/revenue").json()["total_revenue"] == (
        "0.00"
    )
    assert client.get("/api/v1/analytics/revenue/delivered").json()[
        "total_revenue"
    ] == "0.00"
    assert client.get("/api/v1/analytics/revenue/categories").json()["categories"] == []
    assert client.get("/api/v1/analytics/revenue/monthly").json()["months"] == []
    assert client.get("/api/v1/analytics/customers/repeat").json()[
        "repeat_customers"
    ] == 0
    assert client.get("/api/v1/analytics/reviews/distribution").json()[
        "total_reviews"
    ] == 0
    assert client.get("/api/v1/analytics/payments/methods").json()[
        "total_payment_records"
    ] == 0


def test_payment_methods_endpoint_returns_documented_payload(
    client: TestClient, session: Session
) -> None:
    seed_payment_rows(
        session,
        [
            ("o1", "credit_card", 2, "100.00"),
            ("o2", "boleto", 1, "50.00"),
            ("o2", "voucher", 1, "10.00"),
        ],
    )

    response = client.get("/api/v1/analytics/payments/methods")

    assert response.status_code == 200
    assert response.json() == {
        "total_payment_records": 3,
        "total_payment_value": "160.00",
        "methods": [
            {
                "payment_type": "boleto",
                "payment_records": 1,
                "orders_using_method": 1,
                "total_payment_value": "50.00",
                "payment_value_percent": "31.25",
                "average_installments": "1.00",
            },
            {
                "payment_type": "credit_card",
                "payment_records": 1,
                "orders_using_method": 1,
                "total_payment_value": "100.00",
                "payment_value_percent": "62.50",
                "average_installments": "2.00",
            },
            {
                "payment_type": "voucher",
                "payment_records": 1,
                "orders_using_method": 1,
                "total_payment_value": "10.00",
                "payment_value_percent": "6.25",
                "average_installments": "1.00",
            },
        ],
        "definition": (
            "Rows in order_payments grouped by payment_type: payment records, not "
            "merchandise revenue (order_items.price). A single order may have "
            "multiple payment records and multiple payment types. No order-status "
            "filter is applied."
        ),
        "status_filter": "none",
    }


def test_payment_methods_endpoint_on_empty_dataset(client: TestClient) -> None:
    response = client.get("/api/v1/analytics/payments/methods")

    assert response.status_code == 200
    assert response.json() == {
        "total_payment_records": 0,
        "total_payment_value": "0.00",
        "methods": [],
        "definition": (
            "Rows in order_payments grouped by payment_type: payment records, not "
            "merchandise revenue (order_items.price). A single order may have "
            "multiple payment records and multiple payment types. No order-status "
            "filter is applied."
        ),
        "status_filter": "none",
    }


def test_payment_methods_endpoint_sorting_is_deterministic(
    client: TestClient, session: Session
) -> None:
    seed_payment_rows(
        session,
        [
            ("o1", "credit_card", 1, "1.00"),
            ("o2", "boleto", 1, "1.00"),
            ("o3", "boleto", 1, "1.00"),
        ],
    )

    body = client.get("/api/v1/analytics/payments/methods").json()

    assert [row["payment_type"] for row in body["methods"]] == [
        "boleto",
        "credit_card",
    ]
    assert body["methods"][0]["payment_records"] == 2


def test_payment_methods_endpoint_preserves_existing_endpoints(
    client: TestClient, session: Session
) -> None:
    seed_payment_rows(
        session,
        [("o1", "credit_card", 1, "100.00"), ("o1", "voucher", 1, "5.00")],
    )

    payments = client.get("/api/v1/analytics/payments/methods").json()

    assert client.get("/api/v1/analytics/revenue").json()["total_revenue"] == (
        "0.00"
    )
    assert client.get("/api/v1/analytics/revenue/delivered").json()[
        "total_revenue"
    ] == "0.00"
    assert client.get("/api/v1/analytics/revenue/categories").json()["categories"] == []
    assert client.get("/api/v1/analytics/revenue/monthly").json()["months"] == []
    assert client.get("/api/v1/analytics/customers/repeat").json()[
        "repeat_customers"
    ] == 0
    assert client.get("/api/v1/analytics/reviews/distribution").json()[
        "total_reviews"
    ] == 0
    assert payments["total_payment_value"] == "105.00"


def test_review_distribution_endpoint_returns_documented_payload(
    client: TestClient, session: Session
) -> None:
    seed_review_rows(session, [5, 4, 4])

    response = client.get("/api/v1/analytics/reviews/distribution")

    assert response.status_code == 200
    assert response.json() == {
        "total_reviews": 3,
        "average_review_score": "4.33",
        "scores": [
            {"score": 1, "review_count": 0, "percentage": "0.00"},
            {"score": 2, "review_count": 0, "percentage": "0.00"},
            {"score": 3, "review_count": 0, "percentage": "0.00"},
            {"score": 4, "review_count": 2, "percentage": "66.67"},
            {"score": 5, "review_count": 1, "percentage": "33.33"},
        ],
        "definition": (
            "Distribution of rows in order_reviews grouped by review_score, with no "
            "order-status filter: every review row counts regardless of its order's "
            "status. Percentages use total_reviews as the denominator."
        ),
    }


def test_review_distribution_endpoint_on_empty_dataset(client: TestClient) -> None:
    body = client.get("/api/v1/analytics/reviews/distribution").json()

    assert body["total_reviews"] == 0
    assert body["average_review_score"] == "0.00"
    assert len(body["scores"]) == 5
    assert [row["score"] for row in body["scores"]] == [1, 2, 3, 4, 5]
    assert all(row["review_count"] == 0 for row in body["scores"])
    assert all(row["percentage"] == "0.00" for row in body["scores"])


def test_repeat_customers_openapi_example_matches_verified_value(
    client: TestClient,
) -> None:
    """Docs must not drift from the live figure: 6342 orders, not the old 6240."""
    schema = client.get("/openapi.json").json()
    properties = schema["components"]["schemas"]["RepeatCustomerResponse"][
        "properties"
    ]

    assert properties["orders_from_repeat_customers"]["examples"] == [6342]


def test_review_distribution_does_not_change_existing_endpoints(
    client: TestClient, session: Session
) -> None:
    seed_review_rows(session, [1, 5, 5])

    review_body = client.get("/api/v1/analytics/reviews/distribution").json()

    assert client.get("/api/v1/analytics/revenue").json()["total_revenue"] == (
        "0.00"
    )
    assert client.get("/api/v1/analytics/revenue/delivered").json()[
        "total_revenue"
    ] == "0.00"
    assert client.get("/api/v1/analytics/revenue/categories").json()["categories"] == []
    assert client.get("/api/v1/analytics/revenue/monthly").json()["months"] == []
    assert client.get("/api/v1/analytics/customers/repeat").json()[
        "unique_customers"
    ] == 3
    assert review_body["total_reviews"] == 3


def test_repeat_customers_endpoint_returns_documented_payload(
    client: TestClient, session: Session
) -> None:
    seed_customer_orders(
        session,
        [
            ("alice", ["delivered"]),
            ("bob", ["delivered", "canceled"]),
            ("carol", ["shipped"]),
        ],
    )

    response = client.get("/api/v1/analytics/customers/repeat")

    assert response.status_code == 200
    assert response.json() == {
        "unique_customers": 3,
        "repeat_customers": 1,
        "repeat_customer_rate_percent": "33.33",
        "orders_from_repeat_customers": 2,
        "definition": (
            "Distinct customers by customers.customer_unique_id with at least one "
            "order; a repeat customer has two or more distinct orders. All order "
            "statuses are counted."
        ),
        "status_filter": "none",
    }


def test_repeat_customers_endpoint_counts_one_person_once(
    client: TestClient, session: Session
) -> None:
    """Several `customer_id` records for one `customer_unique_id` are one person."""
    seed_customer_orders(
        session, [("alice", ["delivered", "shipped", "canceled"])]
    )

    body = client.get("/api/v1/analytics/customers/repeat").json()

    assert body["unique_customers"] == 1
    assert body["repeat_customers"] == 1
    assert body["repeat_customer_rate_percent"] == "100.00"
    assert body["orders_from_repeat_customers"] == 3


def test_repeat_customers_endpoint_on_empty_dataset(client: TestClient) -> None:
    response = client.get("/api/v1/analytics/customers/repeat")

    assert response.status_code == 200
    body = response.json()
    assert body["unique_customers"] == 0
    assert body["repeat_customers"] == 0
    assert body["repeat_customer_rate_percent"] == "0.00"
    assert body["orders_from_repeat_customers"] == 0


def test_repeat_customers_endpoint_does_not_narrow_revenue_metrics(
    client: TestClient, session: Session
) -> None:
    """Seeding orders must not change the existing revenue endpoints."""
    seed_customer_orders(session, [("alice", ["delivered", "shipped"])])

    repeat_body = client.get("/api/v1/analytics/customers/repeat").json()
    revenue = client.get("/api/v1/analytics/revenue").json()
    delivered = client.get("/api/v1/analytics/revenue/delivered").json()
    monthly = client.get("/api/v1/analytics/revenue/monthly").json()
    categories = client.get("/api/v1/analytics/revenue/categories").json()

    assert repeat_body["repeat_customers"] == 1
    assert revenue["total_revenue"] == "0.00"
    assert revenue["order_items_counted"] == 0
    assert delivered["total_revenue"] == "0.00"
    assert monthly["months"] == []
    assert categories["categories"] == []


def test_revenue_endpoints_unaffected_by_repeat_summary(
    client: TestClient, session: Session
) -> None:
    seed_revenue_rows(session, prices=["10.50", "20.00", "0.25"])

    repeat_body = client.get("/api/v1/analytics/customers/repeat").json()

    assert repeat_body["unique_customers"] == 1
    assert repeat_body["repeat_customers"] == 1
    assert repeat_body["orders_from_repeat_customers"] == 3
    assert client.get("/api/v1/analytics/revenue").json()["total_revenue"] == (
        "30.75"
    )


def test_analytics_returns_503_when_database_is_unavailable() -> None:
    """A dependency outage is a 503 on every endpoint, not a generic 500."""

    class BrokenSession:
        def execute(self, *args, **kwargs):
            raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    def broken_session() -> Iterator[BrokenSession]:
        yield BrokenSession()

    app.dependency_overrides[get_session] = broken_session
    try:
        with TestClient(app) as test_client:
            response = test_client.get("/api/v1/analytics/revenue/monthly")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
    assert response.json() == {"detail": "database unavailable"}


def test_interface_error_is_also_a_503() -> None:
    """An unusable driver connection is an availability failure too."""

    class BrokenSession:
        def execute(self, *args, **kwargs):
            raise InterfaceError("connection already closed", None, Exception())

    def broken_session() -> Iterator[BrokenSession]:
        yield BrokenSession()

    app.dependency_overrides[get_session] = broken_session
    try:
        with TestClient(app) as test_client:
            response = test_client.get("/api/v1/analytics/revenue/delivered")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
    assert response.json() == {"detail": "database unavailable"}


def test_query_bug_is_a_500_not_a_database_outage() -> None:
    """A malformed query is our bug: it must not be disguised as an outage."""

    class BuggySession:
        def execute(self, *args, **kwargs):
            raise ProgrammingError(
                "SELECT broken", {}, Exception("Unknown column 'nope'")
            )

    def buggy_session() -> Iterator[BuggySession]:
        yield BuggySession()

    app.dependency_overrides[get_session] = buggy_session
    try:
        # raise_server_exceptions=False so the re-raised error becomes the 500
        # response Starlette would send, instead of bubbling into the test.
        with TestClient(app, raise_server_exceptions=False) as test_client:
            response = test_client.get("/api/v1/analytics/revenue")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 500
    assert "database unavailable" not in response.text
    assert "SELECT broken" not in response.text


def _seed_five_ranked_products(session: Session) -> None:
    seed_product_rows(
        session,
        [("p1", None, None, "1.00")]
        + [("p2", None, None, "1.00")] * 2
        + [("p3", None, None, "1.00")] * 3
        + [("p4", None, None, "1.00")] * 4
        + [("p5", None, None, "1.00")] * 5,
    )


def test_top_products_pagination_is_backward_compatible(
    client: TestClient, session: Session
) -> None:
    _seed_five_ranked_products(session)

    body = client.get("/api/v1/analytics/products/top").json()

    assert body["limit"] == 20
    assert body["offset"] == 0
    assert body["total_results"] == 5
    assert body["returned_results"] == 5
    assert body["status_filter"] == "none"
    assert body["definition"] == PRODUCTS_DEFINITION


def test_top_products_offset_pages_are_stable(
    client: TestClient, session: Session
) -> None:
    _seed_five_ranked_products(session)

    full = client.get("/api/v1/analytics/products/top?limit=100").json()["products"]
    paged = []
    for offset in range(5):
        body = client.get(
            "/api/v1/analytics/products/top", params={"limit": 1, "offset": offset}
        ).json()
        assert body["returned_results"] == 1
        assert body["total_results"] == 5
        paged.extend(body["products"])

    assert [row["product_id"] for row in paged] == [
        row["product_id"] for row in full
    ]
    assert [row["units_sold"] for row in full] == [5, 4, 3, 2, 1]


def test_top_products_rejects_out_of_range_pagination(client: TestClient) -> None:
    for params in ({"limit": 0}, {"limit": 101}, {"offset": -1}):
        assert (
            client.get("/api/v1/analytics/products/top", params=params).status_code
            == 422
        )


def test_top_products_filters_by_status(client: TestClient, session: Session) -> None:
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

    all_status = client.get("/api/v1/analytics/products/top").json()
    delivered = client.get(
        "/api/v1/analytics/products/top", params={"order_status": "delivered"}
    ).json()

    assert all_status["total_results"] == 2
    assert all_status["status_filter"] == "none"
    assert all_status["products"][0]["units_sold"] == 3
    assert delivered["status_filter"] == "delivered"
    assert delivered["total_results"] == 2
    assert delivered["returned_results"] == 2
    assert delivered["products"][0]["units_sold"] == 2
    assert delivered["products"][0]["total_revenue"] == "25.00"
    assert delivered["products"][1]["units_sold"] == 1
    assert "order_status = 'delivered'" in delivered["definition"]
    assert client.get("/api/v1/analytics/revenue").json()["total_revenue"] == (
        "180.00"
    )


def test_top_products_rejects_unknown_status(client: TestClient) -> None:
    response = client.get(
        "/api/v1/analytics/products/top", params={"order_status": "refunded"}
    )

    assert response.status_code == 422


def test_category_pagination_and_status_filter(
    client: TestClient, session: Session
) -> None:
    seed_category_rows(
        session,
        [
            ("4.00", "a", "A", "delivered"),
            ("3.00", "b", "B", "delivered"),
            ("2.00", "c", "C", "canceled"),
            ("1.00", "d", "D", "canceled"),
        ],
    )

    first = client.get("/api/v1/analytics/revenue/categories").json()
    second = client.get(
        "/api/v1/analytics/revenue/categories", params={"limit": 1, "offset": 1}
    ).json()
    delivered = client.get(
        "/api/v1/analytics/revenue/categories",
        params={"order_status": "delivered", "limit": 100},
    ).json()

    assert first["limit"] == 20
    assert first["offset"] == 0
    assert first["total_results"] == 4
    assert first["returned_results"] == 4
    assert [row["category_name"] for row in first["categories"]] == [
        "a",
        "b",
        "c",
        "d",
    ]
    assert second["returned_results"] == 1
    assert second["total_results"] == 4
    assert [row["category_name"] for row in second["categories"]] == ["b"]
    assert delivered["status_filter"] == "delivered"
    assert delivered["total_results"] == 2
    assert [row["category_name"] for row in delivered["categories"]] == ["a", "b"]
    assert "order_status = 'delivered'" in delivered["definition"]
    assert client.get("/api/v1/analytics/revenue").json()["total_revenue"] == (
        "10.00"
    )


def test_category_rejects_invalid_pagination_and_status(client: TestClient) -> None:
    for params in ({"limit": 0}, {"limit": 101}, {"offset": -1}):
        assert (
            client.get(
                "/api/v1/analytics/revenue/categories", params=params
            ).status_code
            == 422
        )
    assert (
        client.get(
            "/api/v1/analytics/revenue/categories",
            params={"order_status": "refunded"},
        ).status_code
        == 422
    )
