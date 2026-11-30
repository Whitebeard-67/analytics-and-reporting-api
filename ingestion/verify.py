"""Post-load verification: row counts and foreign-key integrity.

Loading successfully is not the same as loading correctly. These checks confirm
that every table holds the expected number of rows and that no child row points
at a missing parent. They run on the database, so they validate what MySQL
actually stored, not what the pipeline believed it sent.
"""

import logging
from typing import Dict, Optional

import pymysql

# (description, query) pairs. Each query must return a single count that should be 0.
INTEGRITY_CHECKS = (
    (
        "orders -> customers",
        "SELECT COUNT(*) FROM orders o "
        "LEFT JOIN customers c ON c.customer_id = o.customer_id "
        "WHERE c.customer_id IS NULL",
    ),
    (
        "order_items -> orders",
        "SELECT COUNT(*) FROM order_items i "
        "LEFT JOIN orders o ON o.order_id = i.order_id "
        "WHERE o.order_id IS NULL",
    ),
    (
        "order_items -> products",
        "SELECT COUNT(*) FROM order_items i "
        "LEFT JOIN products p ON p.product_id = i.product_id "
        "WHERE p.product_id IS NULL",
    ),
    (
        "order_items -> sellers",
        "SELECT COUNT(*) FROM order_items i "
        "LEFT JOIN sellers s ON s.seller_id = i.seller_id "
        "WHERE s.seller_id IS NULL",
    ),
    (
        "order_payments -> orders",
        "SELECT COUNT(*) FROM order_payments p "
        "LEFT JOIN orders o ON o.order_id = p.order_id "
        "WHERE o.order_id IS NULL",
    ),
    (
        "order_reviews -> orders",
        "SELECT COUNT(*) FROM order_reviews r "
        "LEFT JOIN orders o ON o.order_id = r.order_id "
        "WHERE o.order_id IS NULL",
    ),
)


def table_counts(cursor: pymysql.cursors.Cursor) -> Dict[str, int]:
    cursor.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = DATABASE() ORDER BY table_name"
    )
    tables = [row[0] for row in cursor.fetchall()]
    counts = {}
    for table in tables:
        cursor.execute(f"SELECT COUNT(*) FROM {table}")
        counts[table] = cursor.fetchone()[0]
    return counts


def verify(
    cursor: pymysql.cursors.Cursor,
    expected: Optional[Dict[str, int]] = None,
    logger: Optional[logging.Logger] = None,
) -> bool:
    """Report stored row counts and referential integrity. Returns True if all pass."""
    log = logger or logging.getLogger(__name__)
    ok = True

    counts = table_counts(cursor)
    log.info("stored row counts:")
    for table in sorted(counts):
        stored = counts[table]
        if expected is not None and table in expected:
            wanted = expected[table]
            status = "ok" if stored == wanted else "MISMATCH"
            if stored != wanted:
                ok = False
            log.info("  %-20s %9d / %9d  %s", table, stored, wanted, status)
        else:
            log.info("  %-20s %9d", table, stored)

    if expected is not None:
        for table, wanted in expected.items():
            if wanted and counts.get(table, 0) == 0:
                ok = False
                log.error("%s is empty but %d rows were expected", table, wanted)

    log.info("foreign-key integrity:")
    for description, query in INTEGRITY_CHECKS:
        cursor.execute(query)
        orphans = cursor.fetchone()[0]
        if orphans:
            ok = False
            log.error("  %-28s %d orphan row(s)", description, orphans)
        else:
            log.info("  %-28s ok", description)

    log.info("verification: %s", "PASSED" if ok else "FAILED")
    return ok
