"""Explicit, immutable exchange sessions. No weekday or holiday guesses."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from typing import Any, Mapping, Sequence


class DataError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


def utc(value: str | datetime) -> datetime:
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
        if not isinstance(result, datetime) or result.tzinfo is None or result.utcoffset() is None:
            raise ValueError("timezone required")
        return result.astimezone(timezone.utc)
    except (TypeError, ValueError, AttributeError) as exc:
        raise DataError("INVALID_TIME", "An aware ISO timestamp is required") from exc


def iso(value: str | datetime) -> str:
    return utc(value).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class Session:
    session_id: str
    open: datetime
    close: datetime
    settlement_at: datetime | None = None

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "Session":
        session = cls(str(row["session_id"]), utc(row["open"]), utc(row["close"]),
                      utc(row["settlement_at"]) if row.get("settlement_at") else None)
        if not session.session_id or session.close <= session.open:
            raise DataError("INVALID_CALENDAR", "Session open must precede close")
        if session.settlement_at is not None and session.settlement_at <= session.close:
            raise DataError("INVALID_SETTLEMENT", "Settlement must follow its trading session")
        return session

    def row(self) -> dict[str, Any]:
        return {"session_id": self.session_id, "open": iso(self.open), "close": iso(self.close),
                "settlement_at": iso(self.settlement_at) if self.settlement_at else None}


@dataclass(frozen=True, init=False)
class VersionedCalendar:
    """Calendar whose declared coverage makes missing session dates CLOSED.

    Outside coverage the result is UNKNOWN, never an inferred trading day.
    Settlement timestamps are separate explicit evidence, not next midnight.
    """
    version: str
    source: str
    authoritative: bool
    coverage_start: datetime
    coverage_end: datetime
    sessions: tuple[Session, ...]
    snapshot_hash: str

    def __init__(self, sessions: Sequence[Mapping[str, Any] | Session], *, version: str,
                 source: str, coverage_start: str | datetime,
                 coverage_end: str | datetime, authoritative: bool = False):
        if not isinstance(version, str) or not version or not isinstance(source, str) or not source or not isinstance(authoritative, bool):
            raise DataError("INVALID_CALENDAR", "Version and provenance are required")
        object.__setattr__(self, "version", version)
        object.__setattr__(self, "source", source)
        object.__setattr__(self, "authoritative", authoritative)
        object.__setattr__(self, "coverage_start", utc(coverage_start))
        object.__setattr__(self, "coverage_end", utc(coverage_end))
        if self.coverage_start >= self.coverage_end:
            raise DataError("INVALID_CALENDAR", "Invalid coverage")
        parsed = tuple(Session.from_row(s.row() if isinstance(s, Session) else s) for s in sessions)
        if not parsed or list(parsed) != sorted(parsed, key=lambda s: s.open):
            raise DataError("INVALID_CALENDAR", "Sessions must be nonempty and chronological")
        if len({s.session_id for s in parsed}) != len(parsed):
            raise DataError("INVALID_CALENDAR", "Duplicate session ID")
        for i, session in enumerate(parsed):
            if session.open < self.coverage_start or session.close > self.coverage_end:
                raise DataError("INVALID_CALENDAR", "Session outside declared coverage")
            if i and parsed[i - 1].close > session.open:
                raise DataError("INVALID_CALENDAR", "Overlapping sessions")
        object.__setattr__(self, "sessions", parsed)
        object.__setattr__(self, "snapshot_hash", sha256(json.dumps(self.to_dict(), sort_keys=True,
                                               separators=(",", ":")).encode()).hexdigest())

    def to_dict(self) -> dict[str, Any]:
        return {"version": self.version, "source": self.source,
                "authoritative": self.authoritative, "coverage_start": iso(self.coverage_start),
                "coverage_end": iso(self.coverage_end), "sessions": [s.row() for s in self.sessions]}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "VersionedCalendar":
        return cls(**dict(value))

    def session_at(self, at: str | datetime) -> dict[str, Any]:
        now = utc(at)
        base = {"session_id": None, "open": None, "close": None,
                "calendar_version": self.version, "calendar_hash": self.snapshot_hash,
                "calendar_source": self.source, "authoritative": self.authoritative}
        if not self.coverage_start <= now < self.coverage_end:
            return {**base, "state": "UNKNOWN"}
        for session in self.sessions:
            if session.open <= now < session.close:
                return {**base, **session.row(), "state": "OPEN"}
        return {**base, "state": "CLOSED"}

    def session_for_bar(self, start: str | datetime, end: str | datetime) -> Session:
        beginning, finish = utc(start), utc(end)
        for session in self.sessions:
            if session.open <= beginning < finish <= session.close:
                return session
        raise DataError("OUTSIDE_SESSION", "Bar is not contained in one declared session")

    def next_settlement(self, trade_at: str | datetime) -> str:
        at = utc(trade_at)
        for session in self.sessions:
            if session.open <= at <= session.close:
                if session.settlement_at is None:
                    raise DataError("SETTLEMENT_UNKNOWN", "Session lacks settlement evidence")
                return iso(session.settlement_at)
        raise DataError("SETTLEMENT_UNKNOWN", "Trade is outside declared trading sessions")


def synthetic_calendar() -> VersionedCalendar:
    """Invented fixed fixture schedule; never official exchange verification."""
    dates = ["2026-11-23", "2026-11-24", "2026-11-25", "2026-11-27",
             "2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"]
    settlement_dates = ["2026-11-24", "2026-11-25", "2026-11-27", "2026-11-30",
                        "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07"]
    rows = [{"session_id": f"SYNTHETIC-{date}", "open": f"{date}T14:30:00Z",
             "close": f"{date}T{'18' if date == '2026-11-27' else '21'}:00:00Z",
             "settlement_at": f"{settlement}T14:30:00Z"}
            for date, settlement in zip(dates, settlement_dates)]
    return VersionedCalendar(rows, version="synthetic-sessions-v1",
                             source="INVENTED_SOFTWARE_FIXTURE_NOT_EXCHANGE_VERIFIED",
                             coverage_start="2026-11-23T00:00:00Z",
                             coverage_end="2026-12-05T00:00:00Z")
