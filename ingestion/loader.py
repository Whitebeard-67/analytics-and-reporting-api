"""Generic batched loader: one code path for all nine tables.

The loader knows nothing about e-commerce. All dataset-specific knowledge lives
in `tables.py`, so ingesting a new table means adding a `TableSpec`, not writing
another script.

Write strategy:
  * Tables with a natural key use idempotent upserts, so rerunning the pipeline
    repairs a partially loaded table instead of failing on duplicate keys.
  * Tables with only a surrogate key (geolocation) are cleared and reloaded
    inside the same transaction.

Each table is committed once, at the end. A failure rolls back that table
entirely, which keeps the database in a state the next run can safely repair.
"""

import csv
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

import pymysql

from .config import DEFAULT_BATCH_SIZE
from .tables import TableSpec
from .transform import ValidationError, convert_row

PROGRESS_EVERY = 100_000


class IngestionError(RuntimeError):
    """A fatal pipeline error with file/table context."""


@dataclass
class LoadResult:
    table: str
    rows_read: int
    rows_loaded: int
    rows_skipped: int
    seconds: float


def build_insert_sql(spec: TableSpec) -> str:
    """Build an INSERT ... ON DUPLICATE KEY UPDATE statement for one table.

    MySQL 8.0.19+ row-alias syntax (`... VALUES (...) AS new`) replaces the
    deprecated `VALUES(col)` function, so the statement is explicit about which
    column set wins on conflict.
    """
    columns = [column.name for column in spec.columns]
    placeholders = ", ".join(["%s"] * len(columns))
    statement = (
        f"INSERT INTO {spec.table} ({', '.join(columns)}) VALUES ({placeholders})"
    )
    if spec.replace:
        return statement
    updatable = [column for column in columns if column not in spec.key_columns]
    assignments = ", ".join(f"{column} = new.{column}" for column in updatable)
    return f"{statement} AS new ON DUPLICATE KEY UPDATE {assignments}"


def count_csv_rows(path: Path) -> int:
    """Count data records in a CSV, excluding the header row."""
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return max(sum(1 for _ in csv.reader(handle)) - 1, 0)


def _flush(
    cursor: Optional[pymysql.cursors.Cursor],
    sql: str,
    batch: List[tuple],
    spec: TableSpec,
) -> int:
    """Send one batch to MySQL (or simulate it during a dry run)."""
    if cursor is None:
        return len(batch)
    try:
        cursor.executemany(sql, batch)
    except pymysql.MySQLError as exc:
        raise IngestionError(f"{spec.table}: batch insert failed: {exc}") from exc
    return len(batch)


def load_table(
    conn: pymysql.connections.Connection,
    spec: TableSpec,
    data_dir: Path,
    batch_size: int = DEFAULT_BATCH_SIZE,
    *,
    dry_run: bool = False,
    skip_invalid: bool = False,
    logger: Optional[logging.Logger] = None,
) -> LoadResult:
    log = logger or logging.getLogger(__name__)
    path = Path(data_dir) / spec.csv_file
    if not path.exists():
        raise IngestionError(f"{spec.table}: CSV file not found at {path}")

    started = time.perf_counter()
    rows_read = rows_loaded = rows_skipped = 0
    sql = build_insert_sql(spec)

    # utf-8-sig strips the BOM in product_category_name_translation.csv; newline=''
    # lets the csv module handle the CRLF file used by the reviews export.
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        headers = reader.fieldnames or []
        missing = [column.source for column in spec.columns if column.source not in headers]
        if missing:
            raise IngestionError(
                f"{spec.csv_file}: missing expected column(s) {missing}; found {headers}"
            )

        cursor: Optional[pymysql.cursors.Cursor] = None
        try:
            if not dry_run:
                cursor = conn.cursor()
                if spec.replace:
                    cleared = cursor.execute(f"DELETE FROM {spec.table}")
                    if cleared:
                        log.info("%s: cleared %d existing rows", spec.table, cleared)

            batch: List[tuple] = []
            next_progress = PROGRESS_EVERY
            for line_no, raw in enumerate(reader, start=2):
                rows_read += 1
                try:
                    batch.append(convert_row(spec.columns, raw))
                except ValidationError as exc:
                    if not skip_invalid:
                        raise IngestionError(
                            f"{spec.csv_file} line {line_no}: {exc}"
                        ) from exc
                    rows_skipped += 1
                    log.warning("%s line %d skipped: %s", spec.csv_file, line_no, exc)
                    continue

                if len(batch) >= batch_size:
                    rows_loaded += _flush(cursor, sql, batch, spec)
                    batch.clear()
                    if rows_loaded >= next_progress:
                        rate = rows_loaded / max(time.perf_counter() - started, 1e-9)
                        log.info(
                            "%s: %d rows (%.0f rows/s)", spec.table, rows_loaded, rate
                        )
                        next_progress += PROGRESS_EVERY

            if batch:
                rows_loaded += _flush(cursor, sql, batch, spec)

            if cursor is not None:
                conn.commit()
        except Exception:
            if cursor is not None:
                conn.rollback()
                log.error("%s: rolled back", spec.table)
            raise
        finally:
            if cursor is not None:
                cursor.close()

    elapsed = time.perf_counter() - started
    log.info(
        "%s: %d read, %d written, %d skipped in %.1fs",
        spec.table,
        rows_read,
        rows_loaded,
        rows_skipped,
        elapsed,
    )
    return LoadResult(spec.table, rows_read, rows_loaded, rows_skipped, elapsed)
