"""Tests for the structured JSON request log and request-id handling.

The app logger writes to stdout and does not propagate, so these tests attach a
collecting handler to the same logger and format the captured records with the
production `JsonFormatter`. That checks the real serialised shape — a log line is
only useful if it parses as one JSON object.
"""

import json
import logging
import uuid
from typing import Iterator, List

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError, ProgrammingError

from app.db import get_session
from app.main import app
from app.request_logging import REQUEST_ID_HEADER, JsonFormatter, logger


class _CollectingHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: List[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


@pytest.fixture()
def request_logs() -> Iterator[List[logging.LogRecord]]:
    handler = _CollectingHandler()
    logger.addHandler(handler)
    try:
        yield handler.records
    finally:
        logger.removeHandler(handler)


def _payloads(records: List[logging.LogRecord]) -> List[dict]:
    formatter = JsonFormatter()
    return [json.loads(formatter.format(record)) for record in records]


def _completed(payloads: List[dict]) -> dict:
    matches = [p for p in payloads if p["event"] == "http_request_completed"]
    assert len(matches) == 1, payloads
    return matches[0]


def test_request_id_is_generated_and_logged(
    client: TestClient, request_logs: List[logging.LogRecord]
) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    request_id = response.headers[REQUEST_ID_HEADER]
    assert uuid.UUID(request_id)

    payloads = _payloads(request_logs)
    assert len(payloads) == 1
    payload = payloads[0]
    assert payload["event"] == "http_request_completed"
    assert payload["request_id"] == request_id
    assert payload["level"] == "INFO"
    assert payload["method"] == "GET"
    assert payload["path"] == "/health"
    assert payload["status_code"] == 200
    assert payload["duration_ms"] >= 0
    assert payload["timestamp"].endswith("Z")
    assert set(payload) == {
        "timestamp",
        "level",
        "event",
        "request_id",
        "method",
        "path",
        "status_code",
        "duration_ms",
    }


def test_caller_supplied_request_id_is_echoed_and_logged(
    client: TestClient, request_logs: List[logging.LogRecord]
) -> None:
    response = client.get(
        "/api/v1/analytics/revenue",
        headers={REQUEST_ID_HEADER: "trace-abc.123"},
    )

    assert response.status_code == 200
    assert response.headers[REQUEST_ID_HEADER] == "trace-abc.123"
    assert _completed(_payloads(request_logs))["request_id"] == "trace-abc.123"


def test_invalid_request_id_is_replaced(
    client: TestClient, request_logs: List[logging.LogRecord]
) -> None:
    for supplied in ("bad id with spaces", "x" * 200, ""):
        response = client.get("/health", headers={REQUEST_ID_HEADER: supplied})

        returned = response.headers[REQUEST_ID_HEADER]
        assert returned != supplied
        uuid.UUID(returned)

    payloads = _payloads(request_logs)
    assert len(payloads) == 3
    for payload, record in zip(payloads, request_logs):
        assert payload["request_id"] == record.request_id
        assert " " not in payload["request_id"]


def test_query_string_and_headers_are_not_logged(
    client: TestClient, request_logs: List[logging.LogRecord]
) -> None:
    response = client.get(
        "/api/v1/analytics/revenue/monthly?start_date=2018-01-01",
        headers={"Authorization": "Bearer secret-token"},
    )

    assert response.status_code == 200
    payload = _completed(_payloads(request_logs))
    assert payload["path"] == "/api/v1/analytics/revenue/monthly"
    serialised = json.dumps(payload)
    assert "start_date" not in serialised
    assert "secret-token" not in serialised
    assert "authorization" not in serialised.lower()


def test_database_outage_is_a_503_and_a_structured_error(
    request_logs: List[logging.LogRecord],
) -> None:
    class BrokenSession:
        def execute(self, *args, **kwargs):
            raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    def broken_session() -> Iterator[BrokenSession]:
        yield BrokenSession()

    app.dependency_overrides[get_session] = broken_session
    try:
        with TestClient(app) as test_client:
            response = test_client.get("/api/v1/analytics/revenue")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
    assert response.json() == {"detail": "database unavailable"}
    request_id = response.headers[REQUEST_ID_HEADER]
    assert request_id

    # Exactly one line: the completion record carries the outage detail. No
    # second `database_unavailable` line is emitted for the same request.
    payloads = _payloads(request_logs)
    assert len(payloads) == 1, payloads
    outage = payloads[0]
    assert outage["event"] == "http_request_completed"
    assert outage["level"] == "ERROR"
    assert outage["request_id"] == request_id
    assert outage["error_type"] == "OperationalError"
    assert outage["status_code"] == 503
    assert outage["method"] == "GET"
    assert outage["path"] == "/api/v1/analytics/revenue"
    assert outage["duration_ms"] >= 0
    serialised = json.dumps(payloads)
    assert "SELECT 1" not in serialised
    assert "connection refused" not in serialised
    assert "connection refused" not in response.text
    assert len([p for p in payloads if p["event"] == "database_unavailable"]) == 0


def test_health_outage_is_one_503_line_with_error_type(
    request_logs: List[logging.LogRecord],
) -> None:
    class BrokenSession:
        def execute(self, *args, **kwargs):
            raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    def broken_session() -> Iterator[BrokenSession]:
        yield BrokenSession()

    app.dependency_overrides[get_session] = broken_session
    try:
        with TestClient(app) as test_client:
            response = test_client.get("/health")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
    assert response.json() == {"detail": "database unavailable"}
    assert response.headers[REQUEST_ID_HEADER]

    payloads = _payloads(request_logs)
    assert len(payloads) == 1, payloads
    assert payloads[0]["event"] == "http_request_completed"
    assert payloads[0]["level"] == "ERROR"
    assert payloads[0]["status_code"] == 503
    assert payloads[0]["error_type"] == "OperationalError"
    assert payloads[0]["path"] == "/health"
    assert payloads[0]["request_id"] == response.headers[REQUEST_ID_HEADER]


def test_unhandled_error_is_logged_without_leaking_internals(
    request_logs: List[logging.LogRecord],
) -> None:
    class BuggySession:
        def execute(self, *args, **kwargs):
            raise ProgrammingError(
                "SELECT broken", {}, Exception("Unknown column 'nope'")
            )

    def buggy_session() -> Iterator[BuggySession]:
        yield BuggySession()

    app.dependency_overrides[get_session] = buggy_session
    try:
        with TestClient(app, raise_server_exceptions=False) as test_client:
            response = test_client.get("/api/v1/analytics/revenue")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 500
    assert response.json() == {"detail": "internal server error"}
    request_id = response.headers[REQUEST_ID_HEADER]
    assert request_id
    assert "SELECT broken" not in response.text
    assert "nope" not in response.text

    # One structured error line for the request, and nothing else.
    payloads = _payloads(request_logs)
    assert len(payloads) == 1, payloads
    failed = [p for p in payloads if p["event"] == "http_request_failed"]
    assert len(failed) == 1
    assert failed[0]["level"] == "ERROR"
    assert failed[0]["error_type"] == "ProgrammingError"
    assert failed[0]["status_code"] == 500
    assert "exception" in failed[0]
    assert failed[0]["request_id"] == request_id
    assert set(failed[0]) == {
        "timestamp",
        "level",
        "event",
        "request_id",
        "method",
        "path",
        "status_code",
        "duration_ms",
        "error_type",
        "exception",
    }
