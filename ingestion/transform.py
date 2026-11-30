"""Row-level validation and type conversion.

Every CSV value arrives as a string (or `None` for a short row). This module is
the single place where strings become the Python types MySQL expects, so that a
bad record fails with a message naming the column and reason instead of
surfacing later as an opaque driver error in the middle of a batch.

The conversion kinds mirror the SQL column types in `sql/schema.sql`. Where the
schema is deliberately looser than the data (e.g. `review_score TINYINT UNSIGNED`),
the domain rule is enforced here as well.
"""

import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Optional, Pattern

TEXT = "text"
ID = "id"
INT = "int"
MONEY = "money"
DECIMAL = "decimal"
DATETIME = "datetime"

# Olist identifiers are 32-character lowercase hexadecimal hashes.
_ID_PATTERN = re.compile(r"^[0-9a-f]{32}$")
_INT_PATTERN = re.compile(r"^\d+$")
_ZIP_PATTERN = re.compile(r"^\d{5}$")


class ValidationError(ValueError):
    """A single CSV value violates a column rule."""


@dataclass(frozen=True)
class Column:
    """How one CSV field maps onto one database column."""

    name: str  # column name in MySQL
    source: str  # header name in the CSV
    kind: str = TEXT
    required: bool = False
    max_length: Optional[int] = None
    min_value: Optional[int] = None
    max_value: Optional[int] = None
    scale: int = 2
    zip_code: bool = False

    def convert(self, raw: Optional[str]) -> object:
        value = (raw or "").strip()
        if not value:
            if self.required:
                raise ValidationError(f"{self.name}: required value is empty")
            return None
        if self.kind == ID:
            return self._convert_id(value)
        if self.kind == INT:
            return self._convert_int(value)
        if self.kind == MONEY:
            return self._convert_decimal(value, self.scale)
        if self.kind == DECIMAL:
            return self._convert_decimal(value, self.scale)
        if self.kind == DATETIME:
            return self._convert_datetime(value)
        return self._convert_text(value)

    def _convert_text(self, value: str) -> str:
        if self.zip_code and not _ZIP_PATTERN.match(value):
            raise ValidationError(f"{self.name}: {value!r} is not a 5-digit zip prefix")
        if self.max_length is not None and len(value) > self.max_length:
            raise ValidationError(
                f"{self.name}: {value!r} exceeds {self.max_length} characters"
            )
        return value

    def _convert_id(self, value: str) -> str:
        if not _ID_PATTERN.match(value):
            raise ValidationError(f"{self.name}: {value!r} is not a 32-char hex id")
        return value

    def _convert_int(self, value: str) -> int:
        if not _INT_PATTERN.match(value):
            raise ValidationError(f"{self.name}: {value!r} is not a positive integer")
        number = int(value)
        if self.min_value is not None and number < self.min_value:
            raise ValidationError(f"{self.name}: {number} is below {self.min_value}")
        if self.max_value is not None and number > self.max_value:
            raise ValidationError(f"{self.name}: {number} is above {self.max_value}")
        return number

    def _convert_decimal(self, value: str, scale: int) -> Decimal:
        try:
            number = Decimal(value)
        except InvalidOperation as exc:
            raise ValidationError(f"{self.name}: {value!r} is not a number") from exc
        quantum = Decimal(1).scaleb(-scale)
        quantized = number.quantize(quantum)
        # Refuse to silently lose precision on money; for coordinates the source
        # carries more decimals than DECIMAL(10,7) stores, so rounding is expected.
        if self.kind == MONEY and quantized != number:
            raise ValidationError(f"{self.name}: {value!r} has more than {scale} decimals")
        return quantized

    def _convert_datetime(self, value: str) -> datetime:
        try:
            return datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
        except ValueError as exc:
            raise ValidationError(f"{self.name}: {value!r} is not YYYY-MM-DD HH:MM:SS") from exc


def convert_row(columns: "tuple[Column, ...]", raw: "dict[str, Optional[str]]") -> tuple:
    """Convert one CSV record, raising `ValidationError` on the first bad field."""
    values = []
    for column in columns:
        try:
            values.append(column.convert(raw.get(column.source)))
        except ValidationError as exc:
            raise ValidationError(f"{column.name}: {exc}") from None
    return tuple(values)
