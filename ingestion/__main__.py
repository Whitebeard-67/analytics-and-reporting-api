"""Command-line entry point for the ingestion pipeline.

Usage:
    python -m ingestion                     # load every table, then verify
    python -m ingestion --dry-run           # validate CSVs without writing
    python -m ingestion --tables products   # load a subset (dependency order kept)
    python -m ingestion --verify-only       # re-check an existing load
"""

import argparse
import logging
import sys
from pathlib import Path
from typing import List, Optional, Sequence

import pymysql

from .config import DEFAULT_BATCH_SIZE, DEFAULT_DATA_DIR, DatabaseConfig
from .db import connect
from .loader import IngestionError, LoadResult, count_csv_rows, load_table
from .tables import BY_NAME, LOAD_ORDER, TableSpec
from .verify import verify

LOG_FORMAT = "%(asctime)s %(levelname)-7s %(message)s"


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m ingestion",
        description="Load the Olist CSV files into MySQL with validation.",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=DEFAULT_DATA_DIR,
        help="directory containing the nine CSV files (default: %(default)s)",
    )
    parser.add_argument(
        "--tables",
        nargs="+",
        choices=[spec.table for spec in LOAD_ORDER],
        metavar="TABLE",
        help="load only these tables; foreign-key order is still respected",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=DEFAULT_BATCH_SIZE,
        help="rows per INSERT batch (default: %(default)s)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="validate and convert every row without writing to MySQL",
    )
    parser.add_argument(
        "--skip-invalid",
        action="store_true",
        help="log and skip invalid rows instead of aborting",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="only run the row-count and foreign-key checks",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
    )
    return parser.parse_args(argv)


def selected_specs(names: Optional[List[str]]) -> List[TableSpec]:
    if not names:
        return list(LOAD_ORDER)
    wanted = set(names)
    # Always iterate in dependency order regardless of the order typed.
    return [spec for spec in LOAD_ORDER if spec.table in wanted]


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format=LOG_FORMAT,
        datefmt="%H:%M:%S",
        stream=sys.stdout,
    )
    log = logging.getLogger("ingestion")
    specs = selected_specs(args.tables)
    cfg = DatabaseConfig.from_env()
    log.info("target database: %s@%s:%s/%s", cfg.user, cfg.host, cfg.port, cfg.name)

    try:
        conn = connect(cfg)
    except pymysql.MySQLError as exc:
        log.error("cannot connect to MySQL: %s", exc)
        return 1

    try:
        if args.verify_only:
            expected = {
                spec.table: count_csv_rows(args.data_dir / spec.csv_file) for spec in specs
            }
            with conn.cursor() as cursor:
                return 0 if verify(cursor, expected, log) else 1

        if args.batch_size < 1:
            log.error("--batch-size must be at least 1")
            return 1

        results: List[LoadResult] = []
        for spec in specs:
            log.info("--- %s (%s)", spec.table, spec.csv_file)
            results.append(
                load_table(
                    conn,
                    spec,
                    args.data_dir,
                    args.batch_size,
                    dry_run=args.dry_run,
                    skip_invalid=args.skip_invalid,
                    logger=log,
                )
            )

        if args.dry_run:
            log.info("dry run complete: %d table(s) validated, nothing written",
                     len(results))
            return 0

        expected = {result.table: result.rows_loaded for result in results}
        with conn.cursor() as cursor:
            ok = verify(cursor, expected, log)
        return 0 if ok else 1
    except IngestionError as exc:
        log.error("%s", exc)
        return 1
    except pymysql.MySQLError as exc:
        log.error("database error: %s", exc)
        return 1
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
