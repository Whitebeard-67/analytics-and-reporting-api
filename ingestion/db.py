"""MySQL connection handling for the ingestion pipeline.

We deliberately use a raw driver (PyMySQL) here instead of SQLAlchemy. Ingestion
is bulk, set-oriented ETL: parameterized INSERT statements and explicit
transactions are simpler to reason about than ORM units of work, and they keep
the ORM out of the hot path for ~1.4 million rows. SQLAlchemy is introduced
later for the application/query layer, where its value is higher.
"""

import pymysql

from .config import DatabaseConfig


def connect(cfg: DatabaseConfig) -> pymysql.connections.Connection:
    """Open a non-autocommit connection to the application database."""
    return pymysql.connect(
        host=cfg.host,
        port=cfg.port,
        user=cfg.user,
        password=cfg.password,
        database=cfg.name,
        charset=cfg.charset,
        autocommit=False,
        # Keep DECIMAL as Decimal and DATETIME as datetime on the way out.
        cursorclass=pymysql.cursors.Cursor,
    )
