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
from tests.factories import seed_category_rows, seed_monthly_rows, seed_revenue_rows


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
