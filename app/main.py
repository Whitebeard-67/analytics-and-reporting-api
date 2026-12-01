"""FastAPI application factory and app instance.

Run it with:
    ./.venv/bin/uvicorn app.main:app --reload --host 127.0.0.1 --port 8000

Interactive docs are then at http://127.0.0.1:8000/docs (auto-generated from the
Pydantic schemas and route signatures).
"""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from .api.routes import (
    analytics,
    customers,
    delivery,
    health,
    orders,
    payments,
    products,
    reviews,
)
from .errors import is_database_unavailable
from .request_logging import RequestLoggingMiddleware

DESCRIPTION = """
Read-only analytics over the Olist Brazilian e-commerce dataset.

The API is a reporting layer: `sql/schema.sql` owns the schema and `ingestion/`
owns writes, so no endpoint here creates, updates or deletes data.
"""

app = FastAPI(
    title="Olist Analytics & Reporting API",
    version="0.1.0",
    description=DESCRIPTION,
)

# Outermost user middleware: every response, including the 503 below and a
# generic 500 for an unhandled error, gets a request id and one JSON log line.
app.add_middleware(RequestLoggingMiddleware)


@app.exception_handler(SQLAlchemyError)
async def database_error(request: Request, exc: SQLAlchemyError) -> JSONResponse:
    """Return 503 for a database outage, and let every other error stay a 500.

We register the handler on the broad `SQLAlchemyError` only to be able to
*classify*; `is_database_unavailable` decides whether this really is an
availability problem (connection lost, pool exhausted, driver unusable). Those
become the same 503 the health check returns, so a proxy or orchestrator stops
routing traffic here.

Anything else — a malformed query, a column that no longer exists, a type
mismatch — is a bug in this application. Re-raising hands it back to Starlette's
default error handling: a `500` for the client and a full traceback in the server
log, which is exactly the visibility a developer needs. Reporting those as
"database unavailable" would send someone to check MySQL while the real fault sat
in our SQL.

The 503 body stays generic: no credentials, SQL text or driver internals are
included.
"""
    if not is_database_unavailable(exc):
        raise exc
    # Do not log here: the request middleware emits exactly one completion
    # record per request. Mark the error class so that record is ERROR with
    # `error_type` and `status_code: 503`; the client still gets the same
    # generic body.
    request.state.error_type = type(exc).__name__
    return JSONResponse(status_code=503, content={"detail": "database unavailable"})


app.include_router(health.router)
app.include_router(analytics.router, prefix="/api/v1")
app.include_router(customers.router, prefix="/api/v1/analytics")
app.include_router(reviews.router, prefix="/api/v1/analytics")
app.include_router(payments.router, prefix="/api/v1/analytics")
app.include_router(delivery.router, prefix="/api/v1/analytics")
app.include_router(products.router, prefix="/api/v1/analytics")
app.include_router(orders.router, prefix="/api/v1/analytics")
