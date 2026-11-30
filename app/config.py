"""Environment-based application configuration.

No credentials live in code. Settings come from environment variables, falling
back to a git-ignored `.env` file for local development. We deliberately reuse
the `DB_*` variable names that `ingestion/config.py` already reads, so a single
`.env` configures both the loader and the API.

`load_dotenv(..., override=False)` means a real environment variable (Docker,
CI, a shell export) always wins over the file. That is the behaviour you want:
deployment configuration should never be silently overridden by a stray file.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent

load_dotenv(PROJECT_ROOT / ".env", override=False)


@dataclass(frozen=True)
class Settings:
    """Everything the application needs to reach MySQL, plus pool tuning."""

    db_host: str
    db_port: int
    db_user: str
    db_password: str
    db_name: str
    # How many idle connections to keep alive per process.
    db_pool_size: int = 5
    # Recycle pooled connections after this many seconds (see README: MySQL
    # closes idle connections after `wait_timeout`, default 8 hours, and a
    # recycled connection avoids "server has gone away" errors).
    db_pool_recycle: int = 1800

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            db_host=os.getenv("DB_HOST", "127.0.0.1"),
            db_port=int(os.getenv("DB_PORT", "3306")),
            db_user=os.getenv("DB_USER", "root"),
            db_password=os.getenv("DB_PASSWORD", ""),
            db_name=os.getenv("DB_NAME", "projecthree"),
            db_pool_size=int(os.getenv("DB_POOL_SIZE", "5")),
            db_pool_recycle=int(os.getenv("DB_POOL_RECYCLE", "1800")),
        )
