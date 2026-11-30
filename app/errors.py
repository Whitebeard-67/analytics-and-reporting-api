"""Telling a database *outage* apart from an application *bug*.

Both arrive as `SQLAlchemyError`, but they mean opposite things to a caller:

* **Outage** — MySQL is down, the pool is exhausted, the socket was dropped.
  Retrying or another replica may help, so it must be `503 Service Unavailable`.
* **Bug** — a malformed query, a column that no longer exists, a bad type.
  Retrying will never help; it is our code that is wrong and it must stay a
  normal `500` with a traceback in the server log.

`SQLAlchemyError` is the root of both families, so handling that class alone
would disguise every query bug as an outage. The classification lives here, in a
pure function, so it can be unit-tested without HTTP and used by any future
handler (background job, CLI) that needs the same distinction.
"""

from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError, SQLAlchemyError


def is_database_unavailable(exc: SQLAlchemyError) -> bool:
    """True when `exc` means the database cannot be reached or is unusable now.

    The two DBAPI classes that signal this are:

    * `OperationalError` — the canonical "lost connection / server went away /
      too many connections" error.
    * `InterfaceError` — the driver itself is unusable (bad socket, closed
      connection), also a transport-level failure rather than a SQL mistake.

    `DBAPIError.connection_invalidated` is checked as well because SQLAlchemy
    marks this flag on errors where the pool had to discard the connection,
    which by definition means the connection was not healthy.

    Everything else — `ProgrammingError`, `IntegrityError`, `DataError`,
    `StatementError` from the ORM's own compilation — is a bug in this
    application and is deliberately *not* reported as an outage.
    """
    if isinstance(exc, (OperationalError, InterfaceError)):
        return True
    return isinstance(exc, DBAPIError) and bool(exc.connection_invalidated)
