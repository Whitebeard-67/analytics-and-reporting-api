"""Dependency-free structured request logging.

Every completed HTTP request produces exactly one JSON object on one line. The
standard library's `logging` plus `json` is enough for that, so this module adds
no dependency to the project.

What is logged and what is not
------------------------------
Only metadata that is safe to keep: a timestamp, the level, an event name, a
request id, the method, the path, the status code and the duration. Deliberately
absent are request bodies, query strings, headers (so `Authorization` and
cookies can never reach a log), database URLs and SQL. An unhandled exception is
logged with its type and server-side traceback — that is the point of a server
log — while the client only ever receives a generic message.

The one-line contract
---------------------
A request that reaches the middleware and finishes (successfully or not)
produces exactly one record. Failure handlers do not log on their own: they
attach metadata to `request.state` and the middleware folds it into that one
completion record. A database outage is therefore a single
`http_request_completed` line at `ERROR` with `status_code: 503` and
`error_type`, not a pair of lines.

Request ids
-----------
A caller-supplied `X-Request-ID` is honoured when it is 1-128 characters of
`A-Z a-z 0-9 . _ : -`. Anything else (empty, spaces, control characters, an
oversized value) is replaced by a fresh UUID4 rather than reflected into logs
and headers: log injection and unbounded values both start with "just echo what
the client sent". The chosen id is returned in the `X-Request-ID` response
header so a client can quote it when reporting a problem.

The id is also stored on `request.state.request_id`, which is what lets the
database-outage handler mark its error type on the same request.
"""

import json
import logging
import re
import sys
import time
import uuid
from datetime import datetime, timezone
from typing import Optional

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

REQUEST_ID_HEADER = "X-Request-ID"
LOGGER_NAME = "app.requests"

# One request id, bounded and restricted to characters that cannot break a log
# line or a header. Anything outside this set is replaced, never sanitised.
_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")

logger = logging.getLogger(LOGGER_NAME)
logger.setLevel(logging.INFO)
# Keep request lines out of the root logger: uvicorn configures root handlers,
# and duplicating every line (or letting a library reformat it) helps nobody.
logger.propagate = False


class JsonFormatter(logging.Formatter):
    """Render one `LogRecord` as a single line of JSON.

    Structured values travel as `extra=` fields on the record. Only the known
    fields are copied into the payload, so an accidental `extra` (or a record
    from a library) cannot leak something the format does not promise.
    """

    _OPTIONAL_FIELDS = (
        "request_id",
        "method",
        "path",
        "status_code",
        "duration_ms",
        "error_type",
    )

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.fromtimestamp(
                record.created, timezone.utc
            ).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "level": record.levelname,
            "event": getattr(record, "event", record.getMessage()),
        }
        for field in self._OPTIONAL_FIELDS:
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value
        if record.exc_info:
            # Server-side only: the traceback never reaches the HTTP response.
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _configure_handler() -> None:
    """Attach exactly one stdout handler, even if the module is imported twice."""
    if logger.handlers:
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)


def normalise_request_id(value: Optional[str]) -> Optional[str]:
    """Return a usable caller request id, or `None` when one must be generated."""
    if value is None:
        return None
    candidate = value.strip()
    if not _REQUEST_ID_PATTERN.match(candidate):
        return None
    return candidate


def _event_fields(
    request: Request,
    request_id: str,
    status_code: int,
    duration_ms: float,
    error_type: Optional[str] = None,
) -> dict:
    fields = {
        "request_id": request_id,
        "method": request.method,
        # Path only: the query string can carry user input and does not belong
        # in a log line by default.
        "path": request.url.path,
        "status_code": status_code,
        "duration_ms": duration_ms,
    }
    if error_type is not None:
        fields["error_type"] = error_type
    return fields


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    """Log one structured line per request and echo the request id back."""

    async def dispatch(self, request: Request, call_next) -> Response:
        request_id = (
            normalise_request_id(request.headers.get(REQUEST_ID_HEADER))
            or str(uuid.uuid4())
        )
        request.state.request_id = request_id
        started = time.perf_counter()

        try:
            response = await call_next(request)
        except Exception as exc:  # noqa: BLE001 - we log and return a generic 500
            duration_ms = round((time.perf_counter() - started) * 1000, 3)
            logger.error(
                "http_request_failed",
                extra={
                    "event": "http_request_failed",
                    "error_type": type(exc).__name__,
                    **_event_fields(request, request_id, 500, duration_ms),
                },
                exc_info=True,
            )
            # A generic body: no exception text, SQL or driver detail. The
            # traceback went to the server log above.
            response = JSONResponse(
                status_code=500, content={"detail": "internal server error"}
            )
        else:
            duration_ms = round((time.perf_counter() - started) * 1000, 3)
            # A failure handler (database outage, health check) reports the
            # exception class through request state instead of logging a second
            # line; this completion record is the only one for the request.
            error_type = getattr(request.state, "error_type", None)
            extra = {
                "event": "http_request_completed",
                **_event_fields(
                    request,
                    request_id,
                    response.status_code,
                    duration_ms,
                    error_type,
                ),
            }
            # A 5xx is an operational problem and must not hide at INFO.
            log = logger.error if response.status_code >= 500 else logger.info
            log("http_request_completed", extra=extra)

        response.headers[REQUEST_ID_HEADER] = request_id
        return response


_configure_handler()
