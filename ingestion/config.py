"""Environment-based configuration.

Nothing in this package hard-codes credentials: the database connection is
described by environment variables, loaded from a git-ignored `.env` file during
local development. The same code works in Docker or CI by supplying real
environment variables instead.
"""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = PROJECT_ROOT / "data" / "raw"
DEFAULT_BATCH_SIZE = 5000

# `override=False` keeps variables that already exist in the real environment
# (Docker, CI) authoritative over the local .env file.
load_dotenv(PROJECT_ROOT / ".env", override=False)


@dataclass(frozen=True)
class DatabaseConfig:
    host: str
    port: int
    user: str
    password: str
    name: str
    charset: str = "utf8mb4"

    @classmethod
    def from_env(cls) -> "DatabaseConfig":
        return cls(
            host=os.getenv("DB_HOST", "127.0.0.1"),
            port=int(os.getenv("DB_PORT", "3306")),
            user=os.getenv("DB_USER", "root"),
            password=os.getenv("DB_PASSWORD", ""),
            name=os.getenv("DB_NAME", "projecthree"),
        )
