"""Pure value validation for the single-account execution core. No I/O on import."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

CENT = Decimal("0.01")
ZERO = Decimal("0")
TERMINAL = frozenset({"FILLED", "CANCELED", "REJECTED", "EXPIRED"})
ORDER_STATES = TERMINAL | frozenset({"PREPARED", "DISPATCHING", "SUBMISSION_UNKNOWN", "ACKNOWLEDGED", "PARTIALLY_FILLED", "CANCEL_PENDING"})


class DomainError(ValueError):
    def __init__(self, code: str, detail: str = ""):
        self.code = code
        super().__init__(code + (": " + detail if detail else ""))


def decimal(value: Any, *, positive: bool = False, nonnegative: bool = False, name: str = "amount") -> Decimal:
    if isinstance(value, (bool, float)) or not isinstance(value, (str, int, Decimal)):
        raise DomainError("INVALID_DECIMAL", name)
    try:
        result = Decimal(value)
    except InvalidOperation as exc:
        raise DomainError("INVALID_DECIMAL", name) from exc
    if not result.is_finite() or (positive and result <= 0) or (nonnegative and result < 0):
        raise DomainError("INVALID_DECIMAL", name)
    return result


def money(value: Any) -> Decimal:
    try:
        return decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise DomainError("DECIMAL_OUT_OF_RANGE") from exc


def amount(value: Any) -> str:
    return format(money(value), ".2f")


def quantity(value: Any, *, allow_zero: bool = False) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < (0 if allow_zero else 1):
        raise DomainError("INVALID_QUANTITY")
    return value


def timestamp(value: str | datetime) -> datetime:
    try:
        dt = value if isinstance(value, datetime) else datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError) as exc:
        raise DomainError("INVALID_TIMESTAMP") from exc
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise DomainError("NAIVE_TIMESTAMP")
    return dt.astimezone(timezone.utc)


def iso(value: str | datetime) -> str:
    return timestamp(value).isoformat().replace("+00:00", "Z")


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def rejected(code: str, **extra: Any) -> dict:
    return {"accepted": False, "code": code, **extra}
