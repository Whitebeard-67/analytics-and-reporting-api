"""Liveness/readiness endpoint.

The health check executes `SELECT 1` rather than only returning a static 200.
A static 200 says "the Python process is up", which is the least useful thing to
know; a query proves the API can actually reach MySQL, which is what a load
balancer or container orchestrator needs before sending traffic.

On failure it answers 503 Service Unavailable, the conventional signal that this
instance should be taken out of rotation.
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ...db import get_session
from ...schemas import HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse, summary="Service and database health")
def health(
    request: Request, session: Session = Depends(get_session)
) -> HealthResponse:
    try:
        session.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        # No log call here: the request middleware owns the single completion
        # line. Mark the error class so it is logged at ERROR with a 503.
        request.state.error_type = type(exc).__name__
        raise HTTPException(status_code=503, detail="database unavailable") from exc
    return HealthResponse(status="ok", database="ok")
