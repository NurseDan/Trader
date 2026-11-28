"""Thin acceptance adapter: arrange trusted inputs, delegate to production Engine.

The deterministic broker supplied by the unchanged acceptance suite remains an
in-process dependency. This module contains no allocator, ledger, OMS, execution
decisions, expected outcomes, automatic preflight or automatic paper arming.
"""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from dobar_quant.config import RuntimeInputs
from dobar_quant.domain import iso, timestamp
from dobar_quant.engine import Engine


class FixtureCalendar:
    """Explicit, bounded synthetic sessions, including a supplied clock failure."""
    version = "acceptance-fixture-1"
    source = "SYNTHETIC"
    sessions = (
        ("2026-11-23", "2026-11-23T14:30:00Z", "2026-11-23T21:00:00Z"),
        ("2026-11-24", "2026-11-24T14:30:00Z", "2026-11-24T21:00:00Z"),
        ("2026-11-25", "2026-11-25T14:30:00Z", "2026-11-25T21:00:00Z"),
        ("2026-11-27", "2026-11-27T14:30:00Z", "2026-11-27T18:00:00Z"),
        ("2026-11-30", "2026-11-30T14:30:00Z", "2026-11-30T21:00:00Z"),
    )

    def __init__(self, state="OPEN"):
        self.state = state

    def session_at(self, now):
        now = timestamp(now)
        if self.state == "UNKNOWN":
            return {"state": "UNKNOWN"}
        for sid, opened, closed in self.sessions:
            if timestamp(opened) <= now < timestamp(closed):
                return {"state": self.state, "session_id": sid, "open": opened, "close": closed}
        return {"state": "CLOSED"}

    def next_settlement(self, trade_at):
        day = timestamp(trade_at).date()
        for _, opened, _ in self.sessions:
            if timestamp(opened).date() > day:
                return opened
        raise ValueError("Fixture settlement coverage exhausted")


def create_driver(*, workdir: Path, config, broker):
    configured = dict(config)
    # Only these two keys describe test dependency state rather than policy.
    clock_state = configured.pop("clock_state", "OPEN")
    age = configured.pop("quote_age_seconds", 0)
    if not configured:
        return Engine(workdir, configured, broker=broker)
    now = timestamp(configured.get("now", "2026-11-23T14:30:00Z"))
    quote_at = iso(now - timedelta(seconds=age))
    symbols = configured.get("symbols", ["XONE", "XTWO"])
    # Fixture proposal identifiers are declared completed evidence. The harness
    # does not generate orders, allocate capital or answer production decisions.
    watermarks = {symbol: {"bar_id": f"{symbol}-20261123-1435", "available_at": iso(now)} for symbol in symbols}
    inputs = RuntimeInputs(
        calendar=FixtureCalendar(clock_state), initial_now=iso(now),
        quotes={symbol: {"bid": "99.99", "ask": "100.01", "observed_at": quote_at,
                         "received_at": quote_at, "source": "SYNTHETIC"} for symbol in symbols},
        initial_watermarks=watermarks, account_registry_dir=Path(workdir).parent / "account_registry",
        settled_cash_verified=True, allow_fixture_provenance=True,
    )
    return Engine(workdir, configured, broker=broker, inputs=inputs)
