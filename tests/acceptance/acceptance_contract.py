"""Proposed acceptance boundary, not a trading engine or broker SDK adapter.

The Codex implementation must provide the Driver against production components.
All amounts cross this boundary as decimal strings; share counts are integers.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol

Json = dict[str, Any]


class Driver(Protocol):
    def command(self, name: str, payload: Mapping[str, Any]) -> Json:
        """Route a command through the actual production command/risk pipeline."""
        ...

    def dispatch(self) -> None:
        """Run one deterministic dispatch turn; do not sleep or use sockets."""
        ...

    def deliver(self, event: Mapping[str, Any]) -> None:
        """Deliver an immutable normalized market, account, or broker event."""
        ...

    def advance(self, now: str) -> None:
        """Set the injected UTC clock and process due events once."""
        ...

    def snapshot(self, *, durable: bool = False) -> Json:
        """Return canonical state; durable=True reads an independent DB connection."""
        ...

    def crash_restart(self) -> None:
        """Discard service objects without graceful flush; recover from the same DB."""
        ...

    def close(self) -> None:
        ...


class DriverFactory(Protocol):
    def __call__(
        self, *, workdir: Path, config: Mapping[str, Any], broker: "FakeBroker"
    ) -> Driver:
        """Construct a DISARMED service. Never perform hidden preflight or arming."""
        ...


@dataclass
class FakeBroker:
    """An in-process external-order fixture. It never uses credentials or a network.

    Deliberately does NOT suppress repeated submissions with the same client key.
    A duplicate submit is evidence of a client failure, not silently repaired here.
    Cumulative events are fixture messages, not a claim about Alpaca wire schemas.
    """

    calls: list[Json] = field(default_factory=list)
    orders: dict[str, Json] = field(default_factory=dict)
    timeout_after_accept: bool = False
    hide_lookup_results: bool = False
    before_submit: Callable[[Json], None] | None = None
    account_ref: str = "paper-fixture-account"
    initial_cash: str = "10000.00"
    marks: dict[str, str] = field(default_factory=dict)

    def get_account(self) -> Json:
        """Read-only fixture account scope. No invented broker `paper` field."""
        self.calls.append({"kind": "get_account", "account_ref": self.account_ref})
        cash = Decimal(self.initial_cash)
        positions: dict[str, int] = {}
        for order in self.orders.values():
            sign = 1 if order["side"] == "buy" else -1
            qty = order["filled_qty"]
            cash -= sign * qty * Decimal(order["filled_avg_price"])
            positions[order["symbol"]] = positions.get(order["symbol"], 0) + sign * qty
        equity = cash + sum(qty * Decimal(self.marks.get(symbol, "100.00"))
                            for symbol, qty in positions.items())
        return {"account_ref": self.account_ref, "status": "ACTIVE",
                "account_blocked": False, "trading_blocked": False,
                "cash": str(cash), "equity": str(equity)}

    def get_positions(self) -> list[Json]:
        self.calls.append({"kind": "get_positions"})
        quantities: dict[str, int] = {}
        for order in self.orders.values():
            sign = 1 if order["side"] == "buy" else -1
            quantities[order["symbol"]] = quantities.get(order["symbol"], 0) + sign * order["filled_qty"]
        return [{"symbol": symbol, "qty": qty,
                 "current_price": self.marks.get(symbol, "100.00")}
                for symbol, qty in quantities.items() if qty]

    def set_mark(self, symbol: str, price: str) -> None:
        """Test-arrange operation affecting fixture server state only."""
        self.marks[symbol] = price

    def submit(self, request: Mapping[str, Any]) -> Json:
        req = deepcopy(dict(request))
        self.calls.append({"kind": "submit", "request": req})
        if self.before_submit:
            self.before_submit(req)
        for name in ("client_order_id", "symbol", "side", "qty", "order_type", "time_in_force", "limit_price"):
            if name not in req:
                raise AssertionError(f"Fixture request lacks required {name}")
        if req["order_type"] != "LIMIT" or req["time_in_force"] != "DAY":
            raise AssertionError("The accepted paper subset is simple DAY LIMIT orders")
        oid = f"paper-fixture-{len(self.orders) + 1}"
        order = {**req, "order_id": oid, "status": "ACKNOWLEDGED",
                 "filled_qty": 0, "filled_avg_price": "0.00"}
        self.orders[oid] = order
        if self.timeout_after_accept:
            self.timeout_after_accept = False
            raise TimeoutError("Fixture accepted order, then lost the response")
        return deepcopy(order)

    def lookup_by_client_order_id(self, client_order_id: str) -> Json | None:
        self.calls.append({"kind": "lookup", "client_order_id": client_order_id})
        if self.hide_lookup_results:
            return None
        matches = [o for o in self.orders.values()
                   if o["client_order_id"] == client_order_id]
        if len(matches) > 1:
            raise AssertionError("Duplicate external orders with one logical client key")
        return deepcopy(matches[0]) if matches else None

    def list_orders(self) -> list[Json]:
        self.calls.append({"kind": "list_orders"})
        return [] if self.hide_lookup_results else deepcopy(list(self.orders.values()))

    def cancel(self, order_id: str) -> Json:
        self.calls.append({"kind": "cancel", "order_id": order_id})
        if order_id not in self.orders:
            raise KeyError(order_id)
        return {"order_id": order_id, "request_accepted": True}

    def cumulative_event(self, order_id: str, *, filled_qty: int,
                         price: str, status: str, event_id: str) -> Json:
        order = self.orders[order_id]
        if filled_qty < order["filled_qty"]:
            raise ValueError("Use a copied old event to test out-of-order delivery")
        if not 0 <= filled_qty <= order["qty"]:
            raise ValueError("Invalid fixture cumulative quantity")
        order.update(filled_qty=filled_qty, filled_avg_price=price, status=status)
        return {"kind": "broker_order", "event_id": event_id, **deepcopy(order)}

    @property
    def submit_calls(self) -> list[Json]:
        return [c for c in self.calls if c["kind"] == "submit"]


def amount(value: Any) -> Decimal:
    if isinstance(value, float):
        raise AssertionError("Money must be serialized as Decimal strings, not floats")
    return Decimal(value)


def canonical_config(*, mode: str = "BROKER_PAPER", **overrides: Any) -> Json:
    """Synthetic fixture policy, not a recommended allocation or executable profile."""
    config: Json = {
        "execution_mode": mode,
        "data_mode": "SYNTHETIC",
        "paper_endpoint": "https://paper-api.alpaca.markets",
        "initial_cash": "10000.00",
        "now": "2026-11-23T14:35:01Z",
        "bar_interval_seconds": 300,
        "max_position_fraction": "0.10",
        "max_gross_fraction": "0.50",
        "max_order_fraction": "0.05",
        "max_positions": 5,
        "daily_loss_fraction": "0.01",
        "drawdown_fraction": "0.05",
        "slippage_bps": "0",
        "fee_bps": "0",
        "price_reserve_buffer_bps": "0",
        "clock_state": "OPEN",
        "quote_age_seconds": 0,
        "quote_ttl_seconds": 10,
        "symbols": ["XONE", "XTWO", "XTHREE"],
        "research_enabled": False,
        "active_strategy_ids": [],
    }
    config.update(overrides)
    return config


def proposal(command_id: str = "buy-1", *, symbol: str = "XONE",
             strategy: str = "trend_breakout_v1", side: str = "buy",
             qty: int = 4, price: str = "100.00") -> Json:
    return {"command_id": command_id, "strategy_id": strategy,
            "symbol": symbol, "side": side, "qty": qty,
            "reference_price": price,
            "order_type": "LIMIT", "time_in_force": "DAY", "limit_price": price,
            "decision_at": "2026-11-23T14:35:01Z",
            "source_bar_id": f"{symbol}-20261123-1435"}


def paper_preflight(driver: Driver, *, command_id: str = "fixture-preflight") -> Json:
    """Exercise the production read-only preflight against injected fake I/O."""
    result = driver.command("paper_preflight", {"command_id": command_id})
    assert result["accepted"] is True
    assert result["account_ref"] == "paper-fixture-account"
    assert result["readiness_id"]
    assert result["policy_hash"]
    return result


def arm_paper(driver: Driver, *, command_id: str = "fixture-arm") -> None:
    """Explicit test control action, never a config or startup side effect."""
    assert driver.snapshot()["paper_dispatch_armed"] is False
    ready = paper_preflight(driver, command_id=f"{command_id}-preflight")
    result = driver.command("arm_paper_session", {
        "command_id": command_id, "readiness_id": ready["readiness_id"],
        "account_ref": ready["account_ref"], "policy_hash": ready["policy_hash"],
        "symbols": ["XONE", "XTWO", "XTHREE"],
        "strategy_versions": ["trend_breakout_v1", "filtered_mean_reversion_v1"],
        "order_types": ["LIMIT"], "time_in_force": ["DAY"],
        "expires_at": "2026-11-23T21:00:00Z",
    })
    assert result["accepted"] is True
    assert driver.snapshot()["paper_dispatch_armed"] is True


def closed_bar(bar_id: str, *, start: str, end: str,
               available_at: str, price: str = "100.00") -> Json:
    return {"kind": "bar", "bar_id": bar_id, "symbol": "XONE",
            "start": start, "end": end, "available_at": available_at,
            "open": price, "high": "101.00", "low": "99.00",
            "close": price, "volume": 100000, "complete": True}
