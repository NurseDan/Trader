"""Canonical five-minute bars and explicit quality/availability checks."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import math
import random
from typing import Any

from .calendar import DataError, VersionedCalendar, iso, synthetic_calendar, utc


def decimal(value: Any, *, positive: bool = True) -> Decimal:
    if isinstance(value, (bool, float)):
        raise DataError("INVALID_NUMBER", "Use finite decimal strings, not floats or bools")
    try:
        result = Decimal(value)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise DataError("INVALID_NUMBER", "Invalid decimal") from exc
    if not result.is_finite() or (result <= 0 if positive else result < 0):
        raise DataError("INVALID_NUMBER", "Nonpositive or nonfinite decimal")
    return result


def validate_bar(bar: Mapping[str, Any], *, now: str | None = None,
                 calendar: VersionedCalendar | None = None,
                 require_provenance: bool = True) -> dict[str, Any]:
    """Validate one bar without modifying it or reading any external state."""
    value = deepcopy(dict(bar))
    try:
        if value.get("kind", "bar") != "bar" or value.get("complete") is not True:
            raise DataError("INCOMPLETE_BAR", "Only completed bars are admissible")
        if not isinstance(value.get("bar_id"), str) or not value["bar_id"]:
            raise DataError("INVALID_BAR", "A stable bar ID is required")
        if not isinstance(value.get("symbol"), str) or not value["symbol"]:
            raise DataError("INVALID_BAR", "A symbol is required")
        start, end, available = utc(value["start"]), utc(value["end"]), utc(value["available_at"])
        if end - start != timedelta(minutes=5) or start.second or start.microsecond or start.minute % 5:
            raise DataError("INVALID_INTERVAL", "Bars must align to five-minute boundaries")
        if available < end:
            raise DataError("INVALID_AVAILABILITY", "Bar cannot be available before its end")
        if now is not None and (utc(now) < end or utc(now) < available):
            raise DataError("BAR_NOT_AVAILABLE", "Completed bar is not yet observable")
        prices = {key: decimal(value[key]) for key in ("open", "high", "low", "close")}
        if not prices["low"] <= min(prices["open"], prices["close"]) <= max(prices["open"], prices["close"]) <= prices["high"]:
            raise DataError("INVALID_OHLC", "OHLC values are inconsistent")
        volume = value.get("volume")
        if isinstance(volume, bool) or not isinstance(volume, int) or volume <= 0:
            raise DataError("INVALID_VOLUME", "Positive integer observed volume is required")
        if require_provenance:
            for key in ("source", "feed", "adjustment", "snapshot_id", "revision_id", "received_at"):
                if key not in value or value[key] is None or value[key] == "":
                    raise DataError("MISSING_PROVENANCE", f"Missing {key}")
            received = utc(value["received_at"])
            if received < available:
                raise DataError("INVALID_AVAILABILITY", "Received timestamp precedes availability")
            if now is not None and received > utc(now):
                raise DataError("BAR_NOT_AVAILABLE", "Bar has not been received")
            if value["adjustment"] not in {"RAW", "SPLIT", "TOTAL_RETURN"}:
                raise DataError("UNKNOWN_ADJUSTMENT", "Adjustment convention must be declared")
        if value.get("quality", "VALID") != "VALID":
            raise DataError("BAR_QUALITY", "Provider quality flag is not VALID")
        if calendar is not None:
            session = calendar.session_for_bar(start, end)
            if value.get("session_id", session.session_id) != session.session_id:
                raise DataError("SESSION_MISMATCH", "Bar has a different session identifier")
        for key in ("start", "end", "available_at"):
            value[key] = iso(value[key])
        for key, price in prices.items():
            value[key] = str(price)
        return value
    except KeyError as exc:
        raise DataError("INVALID_BAR", f"Missing canonical field {exc.args[0]}") from exc


@dataclass(frozen=True)
class QualityReport:
    state: str
    reasons: tuple[str, ...]
    count: int


def inspect_bars(bars: Sequence[Mapping[str, Any]], *, warmup: int = 100,
                 calendar: VersionedCalendar | None = None,
                 require_provenance: bool = True) -> QualityReport:
    seen, previous, symbol = set(), None, None
    for bar in bars:
        try:
            value = validate_bar(bar, calendar=calendar, require_provenance=require_provenance)
        except DataError as exc:
            return QualityReport("INVALID", (exc.code,), len(bars))
        if value["bar_id"] in seen:
            return QualityReport("INVALID", ("DUPLICATE_BAR",), len(bars))
        seen.add(value["bar_id"])
        if symbol is not None and value["symbol"] != symbol:
            return QualityReport("INVALID", ("MIXED_SYMBOLS",), len(bars))
        symbol = value["symbol"]
        if previous is not None:
            if utc(value["start"]) < utc(previous["end"]):
                return QualityReport("INVALID", ("TIMESTAMP_REGRESSION",), len(bars))
            if utc(value["available_at"]) < utc(previous["available_at"]):
                return QualityReport("INVALID", ("AVAILABILITY_REGRESSION",), len(bars))
            if utc(value["start"]) > utc(previous["end"]):
                if calendar is not None:
                    old = calendar.session_for_bar(previous["start"], previous["end"])
                    new = calendar.session_for_bar(value["start"], value["end"])
                    if old.session_id == new.session_id or utc(previous["end"]) != old.close or utc(value["start"]) != new.open:
                        return QualityReport("INVALID", ("MISSING_BARS",), len(bars))
                    old_index, new_index = calendar.sessions.index(old), calendar.sessions.index(new)
                    if new_index != old_index + 1:
                        return QualityReport("INVALID", ("MISSING_SESSION",), len(bars))
                elif utc(value["start"]).date() == utc(previous["start"]).date():
                    return QualityReport("INVALID", ("MISSING_BARS",), len(bars))
                # Without calendar this is a trusted already-normalized strategy input.
                # Production ingestion must supply explicit session evidence.
        previous = value
    return QualityReport("READY" if len(bars) >= warmup else "WARMUP", (), len(bars))


def synthetic_bars(symbol: str = "XONE", count: int = 160,
                   start: str = "2026-11-23T14:30:00Z", seed: int = 7,
                   pattern: str | None = None,
                   calendar: VersionedCalendar | None = None) -> list[dict[str, Any]]:
    """Seeded invented OHLCV, explicitly labeled, with no network or credentials.

    The default schedule is finite. Unknown dates fail, rather than inventing
    exchange sessions. XONE and XTWO exercise the actual two reference rules.
    """
    if isinstance(count, bool) or not isinstance(count, int) or not 0 <= count <= 100000:
        raise DataError("INVALID_COUNT", "count must be 0..100000")
    if not isinstance(symbol, str) or not symbol or len(symbol) > 64:
        raise DataError("INVALID_SYMBOL", "Invalid synthetic symbol")
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise DataError("INVALID_SEED", "Integer seed required")
    pattern = pattern or ("range" if symbol in {"XTWO", "DEMO_B"} else "trend")
    if pattern not in {"trend", "range", "flat"}:
        raise DataError("INVALID_PATTERN", "Unknown synthetic pattern")
    cal, beginning = calendar or synthetic_calendar(), utc(start)
    slots = [(session, at) for session in cal.sessions
             for at in (session.open + timedelta(minutes=5 * i)
                        for i in range(int((session.close - session.open).total_seconds()) // 300))
             if at >= beginning]
    if count and (not slots or slots[0][1] != beginning or len(slots) < count):
        raise DataError("CALENDAR_EXHAUSTED", "Requested bars exceed explicit synthetic sessions")
    fingerprint = {"symbol": symbol, "start": iso(beginning), "seed": seed,
                   "pattern": pattern, "calendar": cal.snapshot_hash, "generator": "synthetic-v1"}
    snapshot = sha256(json.dumps(fingerprint, sort_keys=True).encode()).hexdigest()
    rng = random.Random(int.from_bytes(sha256(f"{seed}:{symbol}".encode()).digest()[:8], "big"))
    bars, prior = [], Decimal("100.00")
    trend_jump = Decimal("0")
    for i, (session, at) in enumerate(slots[:count]):
        if pattern == "trend":
            if i >= 105 and i % 37 == 31:
                trend_jump += Decimal("1.25")
            close = Decimal("100") + Decimal(i) * Decimal("0.03") + trend_jump + Decimal(rng.randint(-2, 2)) / 100
            width = Decimal("0.30")
        elif pattern == "range":
            cents = round(math.sin(i * 0.7) * 20) + rng.randint(-1, 1)
            close = Decimal("100") + Decimal(cents) / 100
            if i >= 105 and i % 37 == 31:
                close = Decimal("98.80")
            width = Decimal("2.00")
        else:
            close, width = Decimal("100"), Decimal("0")
        opening = prior if i else close
        high, low = max(opening, close) + width, min(opening, close) - width
        end = at + timedelta(minutes=5)
        available = end + timedelta(seconds=1)
        bar = {"kind": "bar", "bar_id": f"{snapshot[:16]}-{symbol}-{i:06d}", "symbol": symbol,
               "start": iso(at), "end": iso(end), "available_at": iso(available),
               "received_at": iso(available), "open": str(opening.quantize(Decimal('.01'))),
               "high": str(high.quantize(Decimal('.01'))), "low": str(low.quantize(Decimal('.01'))),
               "close": str(close.quantize(Decimal('.01'))), "volume": 100000 + rng.randrange(1000),
               "complete": True, "source": "SYNTHETIC", "feed": "SYNTHETIC",
               "adjustment": "RAW", "snapshot_id": snapshot, "revision_id": "0",
               "quality": "VALID", "synthetic": True, "session_id": session.session_id,
               "calendar_version": cal.version}
        bars.append(bar)
        prior = close
    return bars
