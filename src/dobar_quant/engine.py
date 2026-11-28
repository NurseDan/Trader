"""Durable, single-authority simulation/paper execution engine.

All financial decisions and replay use this implementation. It has no network
client factory, reads no credentials and starts paper execution DISARMED. Broker
I/O is possible only through an explicitly injected trusted adapter, after the
production preflight/arming flow. No LIVE execution mode exists.
"""
from __future__ import annotations

import sqlite3
import threading
import uuid
from collections.abc import Mapping
from copy import deepcopy
from datetime import timedelta
from decimal import ROUND_DOWN, Decimal
from pathlib import Path
from typing import Any

from .config import STRATEGIES, RuntimeInputs, policy_hash, validate_config
from .domain import (
    ORDER_STATES,
    TERMINAL,
    DomainError,
    amount,
    decimal,
    digest,
    iso,
    money,
    quantity,
    rejected,
    timestamp,
)
from .locks import AccountOwnership, FileLock
from .storage import Store


class Engine:
    def __init__(self, workdir: Path, config=None, *, broker=None, inputs: RuntimeInputs | None = None):
        provided_config = config
        self.config = validate_config(config)
        if inputs is not None and not isinstance(inputs, RuntimeInputs):
            raise DomainError("INVALID_RUNTIME_INPUTS")
        self.inputs = inputs or RuntimeInputs()
        self.workdir = Path(workdir).resolve()
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.database_path = self.workdir / "engine.sqlite"
        self._lock = threading.RLock()
        self._dispatch_lock = threading.Lock()
        self._broker_read_lock = threading.Lock()
        self._database_lock = FileLock(self.workdir / "engine.lock")
        self._account_lock = None
        self._broker = broker if self.config["execution_mode"] == "BROKER_PAPER" else None
        self._arm = None
        self._readiness = None
        self._storage_failed = False
        self._closed = False
        try:
            self.store = Store(self.database_path, fault=self.inputs.fault)
            previous = self.store.read()
            if previous is not None and provided_config is None:
                self.config = validate_config(previous["config"])
                self._broker = broker if self.config["execution_mode"] == "BROKER_PAPER" else None
            if previous is None:
                with self.store.transaction() as state:
                    state.update(self._initial_state())
                    self.store.post("initial-capital", state["now"], "initial simulated or unbound policy capital", [
                        {"account": "cash:settled", "amount": state["settled_cash"]},
                        {"account": "capital", "amount": amount(-decimal(state["settled_cash"]))},
                    ], {"mode": state["execution_mode"], "database_id": state["database_id"]})
            else:
                if previous["execution_mode"] != self.config["execution_mode"] or previous["policy_hash"] != policy_hash(self.config):
                    raise DomainError("DATABASE_POLICY_MISMATCH", "Use a distinct namespace; do not reinterpret active state")
                with self.store.transaction() as state:
                    if state["execution_mode"] == "BROKER_PAPER":
                        state["gate"]["ready"] = False
                        state["gate"]["recovery_required"] = True
                        state["account_binding_valid"] = False
                    for order in state["orders"].values():
                        if order["status"] == "DISPATCHING":
                            order["status"] = "SUBMISSION_UNKNOWN"
                            state["gate"]["recovery_required"] = True
                    for operation in state["outbox"]:
                        if operation["state"] == "DISPATCHING":
                            operation["state"] = "UNKNOWN"
            state = self.store.read()
            if state.get("account_ref"):
                self._account_lock = AccountOwnership(state["account_ref"], state["database_id"], registry_dir=self.inputs.account_registry_dir)
            self._verify_journal(state)
        except BaseException:
            if hasattr(self, "store"):
                self.store.close()
            if self._account_lock:
                self._account_lock.close()
            self._database_lock.close()
            raise

    def _initial_state(self):
        initial = amount(self.config["initial_cash"])
        now = iso(self.inputs.initial_now or self.config["now"])
        quotes = {k: self._quote(dict(v, symbol=k)) for k, v in self.inputs.quotes.items()}
        return {
            "database_id": str(uuid.uuid4()), "state_version": 0,
            "execution_mode": self.config["execution_mode"], "data_mode": self.config["data_mode"],
            "policy_hash": policy_hash(self.config), "config": deepcopy(self.config), "now": now,
            "settled_cash": initial, "unsettled_cash": "0.00", "fees": "0.00",
            "realized_pnl": "0.00", "initial_equity": initial,
            "units": str(decimal(initial) / Decimal("100")), "nav_high": "100",
            "session_open_equity": initial, "session_flows": "0.00", "session_id": self._session({"now": now}).get("session_id"),
            "session_open_cash": initial, "session_open_positions": {}, "session_open_marks": {},
            "session_baseline_pending": False, "session_baseline_at": self._session({"now": now}).get("open"),
            "session_intents": 0, "account_ref": None, "account_binding_valid": False,
            "paper_initialized": False,
            "gate": {"operator_stop": False, "entry_latched": False, "daily_loss_latched": False,
                     "drawdown_latched": False, "recovery_required": False, "ready": False,
                     "exposure_policy": "NORMAL", "paused_strategies": False, "reasons": []},
            "orders": {}, "outbox": [], "positions": {}, "settlements": [],
            "marks": {k: {"price": amount((decimal(v["bid"]) + decimal(v["ask"])) / 2), "at": v["observed_at"]} for k, v in quotes.items()},
            "quotes": quotes, "watermarks": deepcopy(dict(self.inputs.initial_watermarks)),
            "processed_bar_ids": [], "histories": {}, "bar_counts": {}, "cooldown_until": {},
            "pending_events": [], "targets": [], "target_watermarks": {},
            "fill_count": 0, "observations": [], "last_mark_at": None,
            "replay": {"dataset_id": None, "cursor": 0, "total": 0, "running": False,
                       "steps_remaining": 0, "speed_seconds": 0.05, "last_bar_id": None, "source": None},
        }

    @property
    def now(self):
        with self._lock:
            return self.store.read()["now"]

    def _session(self, state):
        calendar = self._calendar()
        if calendar is None:
            return {"state": "UNKNOWN"}
        try:
            session = calendar.session_at(timestamp(state["now"]))
            if not isinstance(session, dict) or session.get("state") not in {"OPEN", "CLOSED", "UNKNOWN"}:
                return {"state": "UNKNOWN"}
            return session
        except (ValueError, KeyError, TypeError):
            return {"state": "UNKNOWN"}

    def _calendar(self):
        if self.inputs.calendar is not None:
            return self.inputs.calendar
        if self.config["data_mode"] == "SYNTHETIC":
            try:
                from .data import synthetic_calendar
                return synthetic_calendar()
            except ImportError:
                return None
        return None

    def _quote(self, event):
        symbol = event.get("symbol")
        bid, ask = decimal(event.get("bid"), positive=True), decimal(event.get("ask"), positive=True)
        if bid > ask:
            raise DomainError("CROSSED_QUOTE")
        observed = iso(event.get("observed_at"))
        received = iso(event.get("received_at", observed))
        return {"symbol": symbol, "bid": str(bid), "ask": str(ask), "observed_at": observed,
                "received_at": received, "source": event.get("source", "SYNTHETIC"), "feed": event.get("feed", "SYNTHETIC")}

    def _health_error(self, state, symbol=None, *, dispatch=False):
        if self._storage_failed:
            return "STORAGE_UNAVAILABLE"
        session = self._session(state)
        if session.get("state") == "UNKNOWN":
            return "CLOCK_UNAVAILABLE"
        if session.get("state") != "OPEN":
            return "SESSION_CLOSED"
        now = timestamp(state["now"])
        if self.config["execution_mode"] == "BROKER_PAPER":
            close = session.get("close")
            if not close:
                return "CLOCK_UNAVAILABLE"
            if now >= timestamp(close) - timedelta(seconds=self.config["paper_dispatch_close_buffer_seconds"]):
                return "DISPATCH_WINDOW_CLOSED"
            symbols = sorted(set([symbol] if symbol else self.config["symbols"]) | {s for s, p in state["positions"].items() if p["qty"]})
            for item in symbols:
                quote = state["quotes"].get(item)
                if not quote:
                    return "QUOTE_UNAVAILABLE"
                if not self.inputs.allow_fixture_provenance and (quote["source"] != "alpaca" or quote["feed"] != "iex"):
                    return "QUOTE_PROVENANCE_UNVERIFIED"
                observed, received = timestamp(quote["observed_at"]), timestamp(quote["received_at"])
                if observed > now or received > now:
                    return "FUTURE_QUOTE"
                if (now - observed).total_seconds() > self.config["quote_ttl_seconds"]:
                    return "STALE_QUOTE"
                if (received - observed).total_seconds() > self.config["quote_receipt_ttl_seconds"] or received < observed:
                    return "DELAYED_QUOTE"
                bid, ask = decimal(quote["bid"]), decimal(quote["ask"])
                spread = (ask - bid) / ((ask + bid) / 2) * 10000
                if spread > decimal(self.config["max_spread_bps"]):
                    return "SPREAD_LIMIT"
        return None

    def _broker_state_error(self, state, symbol=None):
        """External paper evidence is stricter than explicit fixture injection."""
        if state["execution_mode"] != "BROKER_PAPER" or self.inputs.allow_fixture_provenance:
            return None
        if state["data_mode"] != "LIVE":
            return "PAPER_REQUIRES_LIVE_DATA"
        if not getattr(self.inputs.calendar, "authoritative", False):
            return "AUTHORITATIVE_CALENDAR_REQUIRED"
        evidence = state.get("broker_evidence")
        if not evidence:
            return "BROKER_READINESS_UNAVAILABLE"
        now = timestamp(state["now"])
        if not 0 <= (now - timestamp(evidence["at"])).total_seconds() <= self.config["broker_snapshot_ttl_seconds"]:
            return "BROKER_SNAPSHOT_STALE"
        clock = evidence["clock"]
        if clock["state"] != "OPEN":
            return "SESSION_CLOSED"
        if abs((now - timestamp(clock["at"])).total_seconds()) > self.config["clock_max_skew_seconds"]:
            return "BROKER_CLOCK_STALE"
        if timestamp(clock["next_close"]) != timestamp(self._session(state)["close"]):
            return "CALENDAR_CLOCK_DISAGREEMENT"
        for item in [symbol] if symbol else self.config["symbols"]:
            asset = evidence["assets"].get(item)
            if not asset or asset.get("eligible") is not True or asset.get("symbol") != item or asset.get("asset_class") != "us_equity" or asset.get("currency") != "USD" or asset.get("quantity_increment") != 1:
                return "INELIGIBLE_INSTRUMENT"
        return None

    def _verified_settled_cash(self, account, now):
        if self.inputs.allow_fixture_provenance and self.inputs.settled_cash_verified:
            return money(account["settled_cash"] if account.get("settled_cash") is not None else account["cash"])
        evidence = self.inputs.settled_cash_evidence
        if not isinstance(evidence, Mapping) or evidence.get("account_ref") != account.get("account_ref") or not isinstance(evidence.get("source"), str) or not evidence["source"]:
            raise DomainError("SETTLED_CASH_UNVERIFIED")
        try:
            elapsed = (timestamp(now) - timestamp(evidence.get("as_of"))).total_seconds()
            value = money(decimal(evidence.get("amount"), nonnegative=True))
        except DomainError as exc:
            raise DomainError("SETTLED_CASH_UNVERIFIED") from exc
        if not 0 <= elapsed <= self.config["broker_snapshot_ttl_seconds"] or value > money(account["cash"]):
            raise DomainError("SETTLED_CASH_UNVERIFIED")
        return value

    def _working(self, state, symbol=None):
        return [o for o in state["orders"].values() if o["status"] not in TERMINAL and (symbol is None or o["symbol"] == symbol)]

    def _reserved_cash(self, state):
        return sum((decimal(o["reserved_cash"]) for o in self._working(state)), Decimal(0))

    def _reserved_shares(self, state, symbol):
        return sum(o["reserved_shares"] for o in self._working(state, symbol))

    def _mark(self, state, symbol):
        mark = state["marks"].get(symbol)
        if not mark:
            raise DomainError("VALUATION_UNAVAILABLE", symbol)
        return decimal(mark["price"], positive=True)

    def _equity(self, state):
        return money(decimal(state["settled_cash"]) + decimal(state["unsettled_cash"]) + sum((p["qty"] * self._mark(state, s) for s, p in state["positions"].items() if p["qty"]), Decimal(0)))

    def _exposure(self, state, *, symbol=None, strategy=None):
        positions = sum((abs(p["qty"]) * self._mark(state, s) for s, p in state["positions"].items() if p["qty"] and (symbol is None or s == symbol) and (strategy is None or p["strategy_id"] == strategy)), Decimal(0))
        pending = sum((decimal(o["reserved_notional"]) for o in self._working(state, symbol) if o["side"] == "buy" and (strategy is None or o["strategy_id"] == strategy)), Decimal(0))
        return money(positions + pending)

    def _gate_error(self, state, side):
        gate = state["gate"]
        if gate["operator_stop"]:
            return "STOP_GATE_ACTIVE"
        if side == "buy" and gate["entry_latched"]:
            return "ENTRY_LATCH_ACTIVE"
        if gate["recovery_required"]:
            return "RECOVERY_REQUIRED"
        if side == "buy" and gate["exposure_policy"] == "REDUCE_ONLY":
            return "REDUCE_ONLY"
        if side == "buy" and state["session_baseline_pending"]:
            return "OPENING_VALUATION_PENDING"
        if side == "sell" and gate["entry_latched"] and gate["exposure_policy"] != "REDUCE_ONLY":
            return "REDUCE_ONLY_REQUIRED"
        return None

    def _arm_error(self, state, payload=None):
        if state["execution_mode"] != "BROKER_PAPER":
            return None
        if not self._arm or not state["account_binding_valid"]:
            return "PAPER_DISARMED"
        if timestamp(state["now"]) >= timestamp(self._arm["expires_at"]):
            self._arm = None
            return "PAPER_DISARMED"
        if self._arm["policy_hash"] != state["policy_hash"] or self._arm["account_ref"] != state["account_ref"]:
            self._arm = None
            return "PAPER_SCOPE_CHANGED"
        if self._session(state).get("session_id") != self._arm["session_id"]:
            self._arm = None
            return "PAPER_DISARMED"
        if payload and (payload["symbol"] not in self._arm["symbols"] or payload["strategy_id"] not in self._arm["strategy_versions"] or payload.get("order_type", "LIMIT") not in self._arm["order_types"] or payload.get("time_in_force", "DAY") not in self._arm["time_in_force"]):
            return "PAPER_SCOPE_VIOLATION"
        return None

    def _admit(self, state, payload):
        if policy_hash(self.config) != state["policy_hash"]:
            self._arm = None
            return rejected("POLICY_CHANGED_RESTART_REQUIRED")
        side = payload.get("side")
        if side not in {"buy", "sell"}:
            raise DomainError("INVALID_SIDE")
        qty = quantity(payload.get("qty"))
        symbol, strategy = payload.get("symbol"), payload.get("strategy_id")
        if symbol not in self.config["symbols"]:
            return rejected("INSTRUMENT_NOT_ALLOWED")
        if strategy not in STRATEGIES:
            return rejected("INVALID_STRATEGY_VERSION")
        if payload.get("order_type", "LIMIT") != "LIMIT" or payload.get("time_in_force", "DAY") != "DAY" or payload.get("extended_hours", False) is not False or payload.get("order_class", "SIMPLE") != "SIMPLE":
            return rejected("UNSUPPORTED_BY_MVP")
        limit = decimal(payload.get("limit_price", payload.get("reference_price")), positive=True)
        decimal(payload.get("reference_price", str(limit)), positive=True)
        if limit != money(limit):
            return rejected("INVALID_PRICE_INCREMENT")
        gate_error = self._gate_error(state, side) or self._health_error(state, symbol) or self._broker_state_error(state, symbol) or self._arm_error(state, payload)
        if gate_error:
            return rejected(gate_error)
        at = timestamp(payload.get("decision_at"))
        now = timestamp(state["now"])
        if at > now or (now - at).total_seconds() > self.config["proposal_ttl_seconds"]:
            return rejected("STALE_PROPOSAL")
        watermark = state["watermarks"].get(symbol)
        if not watermark or watermark.get("bar_id") != payload.get("source_bar_id") or timestamp(watermark["available_at"]) > now:
            return rejected("STALE_PROPOSAL")
        current = state["positions"].get(symbol, {"qty": 0, "strategy_id": strategy})
        owners = {o["strategy_id"] for o in self._working(state, symbol)}
        if current["qty"]:
            owners.add(current["strategy_id"])
        if owners and owners != {strategy}:
            return rejected("INSTRUMENT_OWNERSHIP_CONFLICT")
        equity = self._equity(state)
        if equity <= 0:
            return rejected("INVALID_EQUITY")
        fee_rate = decimal(self.config["fee_bps"]) / 10000 if state["execution_mode"] == "SIMULATED" else Decimal(0)
        reserve_price = limit * (1 + decimal(self.config["price_reserve_buffer_bps"]) / 10000)
        notional = money(qty * reserve_price)
        cash = money(notional + notional * fee_rate) if side == "buy" else Decimal(0)
        if side == "sell":
            if qty > current["qty"] - self._reserved_shares(state, symbol):
                return rejected("INSUFFICIENT_AVAILABLE_SHARES")
        else:
            if cash > money(equity * decimal(self.config["max_order_fraction"])):
                return rejected("ORDER_ALLOCATION_LIMIT")
            if self._exposure(state, symbol=symbol) + notional > money(equity * decimal(self.config["max_position_fraction"])):
                return rejected("POSITION_EXPOSURE_LIMIT")
            if self._exposure(state) + notional > money(equity * decimal(self.config["max_gross_fraction"])):
                return rejected("GROSS_EXPOSURE_LIMIT")
            if self._exposure(state, strategy=strategy) + notional > money(equity * decimal(self.config["max_strategy_fraction"])):
                return rejected("STRATEGY_BUDGET_LIMIT")
            held = {s for s, p in state["positions"].items() if p["qty"]} | {o["symbol"] for o in self._working(state) if o["side"] == "buy"}
            if symbol not in held and len(held) >= self.config["max_positions"]:
                return rejected("POSITION_COUNT_LIMIT")
            if cash > decimal(state["settled_cash"]) - self._reserved_cash(state):
                return rejected("INSUFFICIENT_SETTLED_CASH")
        if len(self._working(state)) >= self.config["max_open_orders"]:
            return rejected("OPEN_ORDER_LIMIT")
        if state["session_intents"] >= self.config["max_intents_per_session"]:
            return rejected("SESSION_INTENT_LIMIT")
        intent_id = str(uuid.uuid4())
        client_id = "dq-" + digest({"database": state["database_id"], "intent": intent_id})[:40]
        request = {"client_order_id": client_id, "symbol": symbol, "side": side, "qty": qty,
                   "order_type": "LIMIT", "time_in_force": "DAY", "limit_price": str(limit)}
        order = {**request, "intent_id": intent_id, "strategy_id": strategy,
                 "broker_order_id": None, "status": "PREPARED", "filled_qty": 0,
                 "filled_notional": "0.00", "filled_fee": "0.00", "filled_avg_price": "0.00",
                 "reserved_cash": amount(cash), "reserved_notional": amount(notional if side == "buy" else 0),
                 "reserved_shares": qty if side == "sell" else 0, "reserve_unit": str(reserve_price),
                 "created_at": state["now"], "decision_at": iso(at),
                 "source_bar_id": payload.get("source_bar_id"),
                 "expires_at": iso(at + timedelta(seconds=self.config["proposal_ttl_seconds"])),
                 "request_hash": digest(request), "request": request,
                 "entry_atr": payload.get("entry_atr"), "arrival_at": None,
                 "account_ref": state["account_ref"], "execution_mode": state["execution_mode"],
                 "session_id": self._session(state).get("session_id"), "session_close": self._session(state).get("close")}
        state["orders"][intent_id] = order
        state["outbox"].append({"operation_id": str(uuid.uuid4()), "operation": "SUBMIT", "intent_id": intent_id,
                                "client_order_id": client_id, "qty": qty, "state": "PREPARED"})
        state["session_intents"] += 1
        return {"accepted": True, "intent_id": intent_id, "client_order_id": client_id}

    def _dispatch_evidence_error(self, state, order):
        """Revalidate a still-unsent intent against current account state."""
        if policy_hash(self.config) != state["policy_hash"]:
            return "POLICY_CHANGED_RESTART_REQUIRED"
        if order["status"] not in {"PREPARED", "DISPATCHING"} or order["filled_qty"]:
            return "ORDER_ALREADY_OBSERVED"
        if timestamp(state["now"]) > timestamp(order["expires_at"]) or self._session(state).get("session_id") != order["session_id"]:
            return "EVIDENCE_EXPIRED"
        if digest(order["request"]) != order["request_hash"]:
            return "ORDER_REQUEST_MUTATED"
        latest = state["watermarks"].get(order["symbol"])
        if not latest or latest["bar_id"] != order["source_bar_id"] or timestamp(latest["available_at"]) > timestamp(state["now"]):
            return "STALE_PROPOSAL"
        if order["execution_mode"] != state["execution_mode"] or order["account_ref"] != state["account_ref"]:
            return "ORDER_SCOPE_CHANGED"
        equity = self._equity(state)
        if equity <= 0:
            return "INVALID_EQUITY"
        position = state["positions"].get(order["symbol"], {"qty": 0, "strategy_id": order["strategy_id"]})
        owners = {o["strategy_id"] for o in self._working(state, order["symbol"])}
        if position["qty"]:
            owners.add(position["strategy_id"])
        if owners != {order["strategy_id"]}:
            return "INSTRUMENT_OWNERSHIP_CONFLICT"
        if order["side"] == "buy":
            if decimal(order["reserved_cash"]) > money(equity * decimal(self.config["max_order_fraction"])):
                return "ORDER_ALLOCATION_LIMIT"
            if self._exposure(state, symbol=order["symbol"]) > money(equity * decimal(self.config["max_position_fraction"])):
                return "POSITION_EXPOSURE_LIMIT"
            if self._exposure(state) > money(equity * decimal(self.config["max_gross_fraction"])):
                return "GROSS_EXPOSURE_LIMIT"
            if self._exposure(state, strategy=order["strategy_id"]) > money(equity * decimal(self.config["max_strategy_fraction"])):
                return "STRATEGY_BUDGET_LIMIT"
            if self._reserved_cash(state) > decimal(state["settled_cash"]):
                return "INSUFFICIENT_SETTLED_CASH"
            symbols = {s for s, p in state["positions"].items() if p["qty"]} | {o["symbol"] for o in self._working(state) if o["side"] == "buy"}
            if len(symbols) > self.config["max_positions"]:
                return "POSITION_COUNT_LIMIT"
        elif self._reserved_shares(state, order["symbol"]) > position["qty"]:
            return "INSUFFICIENT_AVAILABLE_SHARES"
        return None

    def _revoke_unsent_operation(self, state, operation, reason):
        order = state["orders"][operation["intent_id"]]
        if reason == "ORDER_ALREADY_OBSERVED":
            operation["state"] = "RECONCILED"
            return
        order["status"] = "EXPIRED"
        order["terminal_reason"] = reason
        self._release(order)
        operation["state"] = "INVALIDATED"

    def _target(self, state, payload):
        symbol, strategy = payload.get("symbol"), payload.get("strategy_id")
        weight = decimal(payload.get("target_weight"), nonnegative=True)
        if weight > decimal(self.config["max_position_fraction"]):
            return rejected("TARGET_ALLOCATION_LIMIT")
        key = f"{strategy}:{symbol}"
        prior = state["target_watermarks"].get(key)
        if prior and prior["source_bar_id"] == payload.get("source_bar_id"):
            if prior["target_weight"] != str(weight):
                return rejected("TARGET_WATERMARK_CONFLICT")
            return {"accepted": True, "code": "TARGET_ALREADY_EVALUATED"}
        position = state["positions"].get(symbol, {"qty": 0})
        if self._working(state, symbol):
            return {"accepted": True, "code": "TARGET_PENDING_ORDER"}
        price = decimal(payload.get("reference_price"), positive=True)
        equity = self._equity(state)
        desired = int((equity * weight / price).to_integral_value(rounding=ROUND_DOWN))
        delta = desired - position["qty"]
        if delta == 0:
            result = {"accepted": True, "code": "TARGET_SATISFIED"}
        else:
            side = "buy" if delta > 0 else "sell"
            order_payload = dict(payload, side=side)
            limit = decimal(payload.get("limit_price", str(price)), positive=True)
            if side == "buy":
                cost_rate = 1 + (decimal(self.config["fee_bps"]) / 10000 if state["execution_mode"] == "SIMULATED" else 0)
                per_share = limit * (1 + decimal(self.config["price_reserve_buffer_bps"]) / 10000) * cost_rate
                max_order = money(equity * decimal(self.config["max_order_fraction"]))
                delta = min(delta, int((max_order / per_share).to_integral_value(rounding=ROUND_DOWN)))
                if delta <= 0:
                    return rejected("BELOW_WHOLE_SHARE_MINIMUM")
            order_payload["qty"] = abs(delta)
            result = self._admit(state, order_payload)
        if result["accepted"]:
            target = {k: deepcopy(v) for k, v in payload.items() if k != "command_id"}
            target["target_weight"] = str(weight)
            state["targets"].append(target)
            state["target_watermarks"][key] = target
        return result

    def _invalidate_unsent(self, state, reason, side=None):
        for order in state["orders"].values():
            if order["status"] == "PREPARED" and (side is None or order["side"] == side):
                order["status"] = "EXPIRED"
                order["terminal_reason"] = reason
                self._release(order)
                for operation in state["outbox"]:
                    if operation["intent_id"] == order["intent_id"] and operation["state"] == "PREPARED":
                        operation["state"] = "INVALIDATED"

    def _release(self, order):
        order["reserved_cash"] = "0.00"
        order["reserved_notional"] = "0.00"
        order["reserved_shares"] = 0

    def _cancel(self, state, payload):
        order = state["orders"].get(payload.get("intent_id"))
        if order is None:
            return rejected("ORDER_NOT_FOUND")
        if order["status"] in TERMINAL:
            return {"accepted": True, "code": "ORDER_ALREADY_TERMINAL"}
        if order["status"] == "PREPARED":
            order["status"] = "CANCELED"
            self._release(order)
            for op in state["outbox"]:
                if op["intent_id"] == order["intent_id"] and op["operation"] == "SUBMIT":
                    op["state"] = "INVALIDATED"
            return {"accepted": True, "intent_id": order["intent_id"]}
        if order["status"] in {"DISPATCHING", "SUBMISSION_UNKNOWN"} or not order["broker_order_id"]:
            return rejected("RECOVERY_REQUIRED")
        if state["execution_mode"] == "BROKER_PAPER" and not state["account_binding_valid"]:
            return rejected("ACCOUNT_BINDING_UNAVAILABLE")
        if any(op["intent_id"] == order["intent_id"] and op["operation"] == "CANCEL" and op["state"] in {"PREPARED", "DISPATCHING", "UNKNOWN", "DONE"} for op in state["outbox"]):
            return {"accepted": True, "code": "CANCEL_ALREADY_REQUESTED"}
        state["outbox"].append({"operation_id": str(uuid.uuid4()), "operation": "CANCEL", "intent_id": order["intent_id"], "client_order_id": order["client_order_id"], "qty": order["qty"] - order["filled_qty"], "state": "PREPARED"})
        return {"accepted": True, "intent_id": order["intent_id"]}

    def command(self, name: str, payload: Mapping[str, Any]) -> dict:
        payload = deepcopy(dict(payload))
        key = payload.get("command_id")
        if not isinstance(key, str) or not key or len(key) > 200:
            raise DomainError("COMMAND_ID_REQUIRED")
        hashed = digest({"name": name, "payload": payload})
        with self._lock:
            old = self.store.command(key)
            if old:
                return old[1] if old[0] == hashed else rejected("IDEMPOTENCY_CONFLICT")
        if name in {"paper_preflight", "reconcile"}:
            with self._broker_read_lock:
                return self._read_broker_command(name, payload, hashed)
        with self._lock:
            try:
                with self.store.transaction() as state:
                    old = self.store.command(key)
                    if old:
                        return old[1] if old[0] == hashed else rejected("IDEMPOTENCY_CONFLICT")
                    expected = payload.get("expected_state_version")
                    if expected is not None and (isinstance(expected, bool) or expected != state["state_version"]):
                        result = rejected("STATE_VERSION_CONFLICT")
                    else:
                        before = deepcopy(state)
                        self.store.conn.execute("SAVEPOINT command_action")
                        try:
                            result = self._command(state, name, payload)
                        except DomainError as exc:
                            self.store.conn.execute("ROLLBACK TO command_action")
                            state.clear()
                            state.update(before)
                            result = rejected(exc.code)
                        finally:
                            self.store.conn.execute("RELEASE command_action")
                    self.store.save_command(key, hashed, result)
                    return deepcopy(result)
            except sqlite3.Error:
                self._storage_failed = True
                self._arm = None
                raise
            except BaseException:
                self._arm = None
                self._readiness = None
                raise

    def _command(self, state, name, payload):
        if name == "propose":
            return self._admit(state, payload)
        if name == "target":
            return self._target(state, payload)
        if name == "stop_new_orders":
            state["gate"]["operator_stop"] = True
            self._invalidate_unsent(state, "OPERATOR_STOP")
            return {"accepted": True}
        if name in {"pause_strategies", "resume_strategies"}:
            state["gate"]["paused_strategies"] = name == "pause_strategies"
            return {"accepted": True}
        if name == "arm_paper_session":
            return self._arm_session(state, payload)
        if name in {"resume_reductions_only", "resume_normal"}:
            if name == "resume_normal" and payload.get("expected_state_version") is None:
                return rejected("STATE_VERSION_REQUIRED")
            if name == "resume_normal" and state["execution_mode"] != "SIMULATED":
                return rejected("SIMULATION_ONLY_CONTROL")
            if name == "resume_normal" and state["gate"]["entry_latched"]:
                return rejected("ENTRY_LATCH_ACTIVE")
            if state["gate"]["recovery_required"]:
                return rejected("RECOVERY_REQUIRED")
            error = self._health_error(state)
            if error:
                return rejected(error)
            if state["execution_mode"] == "BROKER_PAPER":
                error = self._readiness_error(state, payload)
                if error:
                    return rejected(error)
                if self._arm_error(state):
                    return rejected("PAPER_DISARMED")
            elif not state["marks"]:
                return rejected("NOT_READY")
            else:
                symbols = {s for s, p in state["positions"].items() if p["qty"]} or set(state["marks"])
                if any(not 0 <= (timestamp(state["now"]) - timestamp(state["marks"][s]["at"])).total_seconds() <= self.config["bar_interval_seconds"] for s in symbols):
                    return rejected("STALE_VALUATION")
                self._verify_journal(state)
            state["gate"]["operator_stop"] = False
            state["gate"]["exposure_policy"] = "REDUCE_ONLY" if name == "resume_reductions_only" else "NORMAL"
            state["gate"]["ready"] = True
            return {"accepted": True}
        if name == "cancel_order":
            return self._cancel(state, payload)
        if name == "cancel_open_orders":
            results = [self._cancel(state, {"intent_id": o["intent_id"]}) for o in list(self._working(state))]
            return {"accepted": all(r["accepted"] for r in results), "results": results}
        if name == "close_positions":
            if state["gate"]["operator_stop"]:
                return rejected("STOP_GATE_ACTIVE")
            results = []
            for symbol, position in state["positions"].items():
                available = position["qty"] - self._reserved_shares(state, symbol)
                if available <= 0:
                    continue
                watermark = state["watermarks"].get(symbol)
                if not watermark:
                    results.append(rejected("STALE_PROPOSAL"))
                    continue
                price = self._mark(state, symbol)
                quote = state["quotes"].get(symbol)
                limit = decimal(quote["bid"]) if quote else price * Decimal("0.999")
                results.append(self._admit(state, {"symbol": symbol, "strategy_id": position["strategy_id"], "side": "sell", "qty": available,
                                                  "reference_price": str(price), "limit_price": amount(limit), "decision_at": state["now"],
                                                  "source_bar_id": watermark["bar_id"], "order_type": "LIMIT", "time_in_force": "DAY"}))
            return {"accepted": all(r["accepted"] for r in results), "results": results}
        if name == "replay_checkpoint":
            allowed = {"dataset_id", "cursor", "total", "running", "steps_remaining", "speed_seconds", "last_bar_id", "source"}
            update = {k: deepcopy(v) for k, v in payload.items() if k in allowed}
            replay = dict(state["replay"], **update)
            self._validate_replay(replay)
            if state["replay"]["dataset_id"] not in {None, replay["dataset_id"]} and state["replay"]["cursor"]:
                return rejected("REPLAY_DATASET_CONFLICT")
            if state["replay"].get("source") is not None and replay.get("source") != state["replay"]["source"]:
                return rejected("REPLAY_SOURCE_CONFLICT")
            if state["replay"]["total"] and replay["total"] != state["replay"]["total"]:
                return rejected("REPLAY_TOTAL_CONFLICT")
            if replay["cursor"] < state["replay"]["cursor"]:
                return rejected("REPLAY_CURSOR_REGRESSION")
            state["replay"] = replay
            return {"accepted": True, "replay": deepcopy(replay)}
        if name == "replay_control":
            action = payload.get("action")
            if state["execution_mode"] != "SIMULATED":
                return rejected("SIMULATION_ONLY_CONTROL")
            if action not in {"start", "pause", "step"}:
                return rejected("INVALID_REPLAY_ACTION")
            if action == "pause":
                state["replay"].update(running=False, steps_remaining=0)
            elif action == "step":
                count = quantity(payload.get("count", 1))
                if count > 1000:
                    return rejected("REPLAY_STEP_LIMIT")
                state["replay"].update(running=False, steps_remaining=count)
            else:
                speed = payload.get("speed_seconds", state["replay"]["speed_seconds"])
                if isinstance(speed, bool) or not isinstance(speed, (int, float)) or not 0 <= speed <= 60:
                    return rejected("INVALID_REPLAY_SPEED")
                state["replay"].update(running=True, steps_remaining=0, speed_seconds=speed)
            return {"accepted": True, "replay": deepcopy(state["replay"])}
        return rejected("UNKNOWN_COMMAND")

    def _validate_replay(self, replay):
        for k in ("cursor", "total", "steps_remaining"):
            quantity(replay[k], allow_zero=True)
        if replay["cursor"] > replay["total"] or not isinstance(replay["running"], bool):
            raise DomainError("INVALID_REPLAY_CHECKPOINT")
        if isinstance(replay["speed_seconds"], bool) or not isinstance(replay["speed_seconds"], (int, float)) or not 0 <= replay["speed_seconds"] <= 60:
            raise DomainError("INVALID_REPLAY_SPEED")
        if replay["dataset_id"] is not None and (not isinstance(replay["dataset_id"], str) or not replay["dataset_id"] or len(replay["dataset_id"]) > 200):
            raise DomainError("INVALID_REPLAY_DATASET")
        source = replay.get("source")
        if source is not None:
            if not isinstance(source, dict) or set(source) != {"generator", "version", "bars_per_symbol", "seed", "symbols"} or source["generator"] != "synthetic_bars" or source["version"] != 1:
                raise DomainError("INVALID_REPLAY_SOURCE")
            quantity(source["bars_per_symbol"])
            quantity(source["seed"], allow_zero=True)
            if source["bars_per_symbol"] > self.config["history_limit"] or not isinstance(source["symbols"], list) or not source["symbols"] or not set(source["symbols"]) <= set(self.config["symbols"]):
                raise DomainError("INVALID_REPLAY_SOURCE")

    def _readiness_error(self, state, payload):
        ready = self._readiness
        if not ready or payload.get("readiness_id") != ready["readiness_id"] or payload.get("account_ref") != state["account_ref"] or payload.get("policy_hash") != state["policy_hash"]:
            return "READINESS_MISMATCH"
        if (timestamp(state["now"]) - timestamp(ready["at"])).total_seconds() > self.config["readiness_ttl_seconds"]:
            return "READINESS_EXPIRED"
        if not state["account_binding_valid"] or state["gate"]["recovery_required"]:
            return "RECOVERY_REQUIRED"
        return self._health_error(state) or self._broker_state_error(state)

    def _arm_session(self, state, payload):
        if state["execution_mode"] != "BROKER_PAPER":
            return rejected("PAPER_MODE_REQUIRED")
        error = self._readiness_error(state, payload)
        if error:
            return rejected(error)
        symbols = payload.get("symbols", [])
        versions = payload.get("strategy_versions", [])
        if not isinstance(symbols, list) or not symbols or not set(symbols) <= set(self.config["symbols"]) or not isinstance(versions, list) or not versions or not set(versions) <= set(STRATEGIES) or payload.get("order_types") != ["LIMIT"] or payload.get("time_in_force") != ["DAY"]:
            return rejected("INVALID_PAPER_SCOPE")
        expiry = timestamp(payload.get("expires_at"))
        session = self._session(state)
        if expiry <= timestamp(state["now"]) or expiry > timestamp(session["close"]):
            return rejected("INVALID_ARM_EXPIRY")
        self._arm = {"account_ref": state["account_ref"], "policy_hash": state["policy_hash"], "symbols": list(symbols),
                     "strategy_versions": list(versions), "order_types": ["LIMIT"], "time_in_force": ["DAY"],
                     "expires_at": iso(expiry), "session_id": session["session_id"]}
        return {"accepted": True}

    def _read_broker_command(self, name, payload, hashed):
        with self._lock:
            state = self.store.read()
            old = self.store.command(payload["command_id"])
            if old:
                return old[1] if old[0] == hashed else rejected("IDEMPOTENCY_CONFLICT")
            expected = payload.get("expected_state_version")
            if expected is not None and (isinstance(expected, bool) or expected != state["state_version"]):
                return self._record_read_receipt(payload, hashed, rejected("STATE_VERSION_CONFLICT"))
            if state["execution_mode"] != "BROKER_PAPER" or self._broker is None:
                return self._record_read_receipt(payload, hashed, rejected("PAPER_ADAPTER_UNAVAILABLE"))
            error = self._health_error(state) if name == "paper_preflight" else None
            if error:
                return self._record_read_receipt(payload, hashed, rejected(error))
        try:
            # Recovery lookup is mandatory for every ambiguous submission, even if
            # the broker's list call is temporarily empty.
            found = []
            for order in state["orders"].values():
                if order["status"] not in TERMINAL and order["status"] != "PREPARED":
                    candidate = self._broker.lookup_by_client_order_id(order["client_order_id"])
                    if candidate:
                        found.append(candidate)
            account = self._broker.get_account()
            positions = self._broker.get_positions()
            orders = self._broker.list_orders()
            if not isinstance(account, dict) or not isinstance(positions, list) or not isinstance(orders, list):
                raise DomainError("BROKER_SNAPSHOT_INVALID")
            account_ref = account.get("account_ref")
            if not isinstance(account_ref, str) or not account_ref:
                raise DomainError("ACCOUNT_ID_UNAVAILABLE")
            if account.get("status") != "ACTIVE" or account.get("account_blocked") is not False or account.get("trading_blocked") is not False:
                raise DomainError("ACCOUNT_RESTRICTED")
            cash = money(account.get("cash"))
            if cash < 0:
                raise DomainError("MARGIN_OR_NEGATIVE_CASH")
            settled_evidence = self._verified_settled_cash(account, state["now"])
            external_evidence = None
            if not self.inputs.allow_fixture_provenance:
                clock = self._broker.get_clock()
                assets = {symbol: self._broker.get_asset(symbol) for symbol in self.config["symbols"]}
                if not isinstance(clock, dict) or clock.get("state") not in {"OPEN", "CLOSED"}:
                    raise DomainError("BROKER_CLOCK_INVALID")
                for field in ("at", "next_open", "next_close"):
                    timestamp(clock.get(field))
                external_evidence = {"at": state["now"], "clock": clock, "assets": assets}
            if state.get("account_ref") and state["account_ref"] != account_ref:
                raise DomainError("ACCOUNT_BINDING_MISMATCH")
            with self._lock:
                if self._account_lock is None:
                    self._account_lock = AccountOwnership(account_ref, state["database_id"], registry_dir=self.inputs.account_registry_dir)
                with self.store.transaction() as current:
                    old = self.store.command(payload["command_id"])
                    if old:
                        return old[1] if old[0] == hashed else rejected("IDEMPOTENCY_CONFLICT")
                    current["account_ref"] = account_ref
                    current["broker_evidence"] = external_evidence
                    if not current["paper_initialized"] and not current["orders"] and not positions and not orders:
                        settled = settled_evidence
                        if settled != cash:
                            raise DomainError("INITIAL_UNSETTLED_CASH_UNRESOLVED")
                        difference = settled - decimal(current["settled_cash"])
                        if difference:
                            self.store.post("initial-paper-binding", current["now"], "verified initial paper cash", [
                                {"account": "cash:settled", "amount": amount(difference)}, {"account": "capital", "amount": amount(-difference)}], {"account_ref": account_ref})
                        current["settled_cash"] = amount(settled)
                        current["initial_equity"] = amount(settled)
                        current["session_open_equity"] = amount(settled)
                        current["units"] = str(settled / 100)
                        current["paper_initialized"] = True
                    known_keys = {o["client_order_id"] for o in current["orders"].values()}
                    observed_keys = {o.get("client_order_id") for o in [*found, *orders] if isinstance(o, dict)}
                    manual = any(not isinstance(o, dict) or o.get("client_order_id") not in known_keys for o in orders)
                    if manual:
                        self._quarantine(current, "UNOWNED_BROKER_ACTIVITY", {"orders": orders})
                    for raw in [*found, *orders]:
                        if isinstance(raw, dict) and raw.get("client_order_id") in known_keys:
                            event = {**raw, "kind": "broker_order", "event_id": "reconcile-" + digest(raw)}
                            self._broker_event(current, event)
                    remote_positions = {}
                    for p in positions:
                        if not isinstance(p, dict) or not isinstance(p.get("symbol"), str):
                            raise DomainError("BROKER_POSITION_INVALID")
                        q = quantity(p.get("qty"), allow_zero=True)
                        if p.get("symbol") in remote_positions:
                            raise DomainError("DUPLICATE_BROKER_POSITION")
                        if q:
                            remote_positions[p["symbol"]] = q
                            if p["symbol"] in current["positions"]:
                                current["marks"][p["symbol"]] = {"price": str(decimal(p.get("current_price"), positive=True)), "at": current["now"]}
                    local_positions = {s: p["qty"] for s, p in current["positions"].items() if p["qty"]}
                    for operation in current["outbox"]:
                        order = current["orders"][operation["intent_id"]]
                        if operation["state"] == "UNKNOWN" and (order["status"] in TERMINAL or operation["operation"] == "SUBMIT" and order["status"] not in {"DISPATCHING", "SUBMISSION_UNKNOWN"}):
                            operation["state"] = "RECONCILED"
                    missing_working = [o["client_order_id"] for o in self._working(current) if o["status"] != "PREPARED" and o["client_order_id"] not in observed_keys]
                    ambiguous = bool(missing_working) or any(o["status"] in {"DISPATCHING", "SUBMISSION_UNKNOWN"} for o in current["orders"].values()) or any(op["state"] == "UNKNOWN" for op in current["outbox"])
                    if missing_working:
                        current["observations"].append({"reason": "WORKING_ORDER_ABSENT_FROM_BROKER_SNAPSHOT", "at": current["now"], "client_order_ids": missing_working})
                    discrepancy = manual or remote_positions != local_positions or cash != money(decimal(current["settled_cash"]) + decimal(current["unsettled_cash"]))
                    if not self.inputs.allow_fixture_provenance and settled_evidence != money(current["settled_cash"]):
                        discrepancy = True
                    if remote_positions != local_positions or cash != money(decimal(current["settled_cash"]) + decimal(current["unsettled_cash"])):
                        self._quarantine(current, "ACCOUNT_LEDGER_DISCREPANCY", {"positions": positions, "cash": str(cash)})
                    # A reconciliation read cannot clear an unresolved correction,
                    # malformed status, or economic discrepancy.
                    issue = current.get("unresolved_issue")
                    current["gate"]["recovery_required"] = bool(ambiguous or discrepancy or issue)
                    current["account_binding_valid"] = not discrepancy
                    readiness_error = self._health_error(current) or self._broker_state_error(current)
                    current["gate"]["ready"] = not current["gate"]["recovery_required"] and not readiness_error
                    self._evaluate_loss(current)
                    if current["gate"]["recovery_required"]:
                        self._arm = None
                        result = rejected("RECOVERY_REQUIRED")
                    elif name == "paper_preflight" and readiness_error:
                        self._arm = None
                        self._readiness = None
                        result = rejected(readiness_error)
                    elif name == "paper_preflight":
                        self._readiness = {"readiness_id": str(uuid.uuid4()), "account_ref": account_ref,
                                           "policy_hash": current["policy_hash"], "at": current["now"]}
                        result = {"accepted": True, **self._readiness}
                    else:
                        result = {"accepted": True, "account_ref": account_ref}
                    self.store.save_command(payload["command_id"], hashed, result)
                    return deepcopy(result)
        except Exception as exc:
            self._arm = None
            self._readiness = None
            code = getattr(exc, "code", "BROKER_READ_UNAVAILABLE")
            with self._lock:
                with self.store.transaction() as current:
                    current["gate"]["ready"] = False
                    current["gate"]["recovery_required"] = True
                    current["account_binding_valid"] = False
                    result = rejected(code)
                    self.store.save_command(payload["command_id"], hashed, result)
                    return result

    def _record_read_receipt(self, payload, hashed, result):
        self._arm = None
        self._readiness = None
        with self.store.transaction() as state:
            state["gate"]["ready"] = False
            self.store.save_command(payload["command_id"], hashed, result)
        return result

    def dispatch(self):
        if not self._dispatch_lock.acquire(blocking=False):
            return
        try:
            while True:
                with self._lock:
                    if self._storage_failed or self._closed:
                        return
                    selected = None
                    with self.store.transaction() as state:
                        for operation in state["outbox"]:
                            if operation["state"] != "PREPARED":
                                continue
                            order = state["orders"][operation["intent_id"]]
                            if operation["operation"] == "SUBMIT":
                                evidence_error = self._dispatch_evidence_error(state, order)
                                if evidence_error:
                                    self._revoke_unsent_operation(state, operation, evidence_error)
                                    continue
                                error = self._gate_error(state, order["side"]) or self._health_error(state, order["symbol"], dispatch=True) or self._broker_state_error(state, order["symbol"]) or self._arm_error(state, order)
                                if error:
                                    continue
                                order["status"] = "DISPATCHING"
                            else:
                                if order["status"] in TERMINAL:
                                    operation["state"] = "DONE"
                                    continue
                                if state["execution_mode"] == "BROKER_PAPER" and not state["account_binding_valid"]:
                                    continue
                            operation["state"] = "DISPATCHING"
                            selected = (deepcopy(operation), deepcopy(order), state["now"], state["execution_mode"])
                            break
                if selected is None:
                    return
                operation, order, now, mode = selected
                response = None
                failure = None
                if mode == "SIMULATED":
                    if operation["operation"] == "SUBMIT":
                        response = {**order["request"], "order_id": "sim-" + order["intent_id"], "status": "ACKNOWLEDGED", "filled_qty": 0, "filled_avg_price": "0.00"}
                    else:
                        response = {"request_accepted": True}
                else:
                    try:
                        if self._broker is None:
                            raise DomainError("PAPER_ADAPTER_UNAVAILABLE")
                        if self.inputs.fault:
                            self.inputs.fault("before_external_send", deepcopy(order))
                        # Linearization boundary: a Stop acknowledged before this
                        # lock is acquired prevents the write. A request already
                        # in progress remains an external order to reconcile.
                        with self._lock:
                            latest = self.store.read()
                            committed_order = latest["orders"][order["intent_id"]]
                            error = (self._dispatch_evidence_error(latest, committed_order) or self._gate_error(latest, order["side"]) or self._health_error(latest, order["symbol"], dispatch=True) or self._broker_state_error(latest, order["symbol"]) or self._arm_error(latest, order)) if operation["operation"] == "SUBMIT" else (None if latest["account_binding_valid"] else "ACCOUNT_BINDING_UNAVAILABLE")
                            if error:
                                with self.store.transaction() as blocked:
                                    blocked_op = next(o for o in blocked["outbox"] if o["operation_id"] == operation["operation_id"])
                                    blocked_op["state"] = "INVALIDATED"
                                    if operation["operation"] == "SUBMIT":
                                        self._revoke_unsent_operation(blocked, blocked_op, error)
                                continue
                            response = self._broker.submit(order["request"]) if operation["operation"] == "SUBMIT" else self._broker.cancel(order["broker_order_id"])
                    except Exception as exc:
                        failure = exc
                with self._lock:
                    try:
                        with self.store.transaction() as state:
                            live_op = next(o for o in state["outbox"] if o["operation_id"] == operation["operation_id"])
                            current = state["orders"][order["intent_id"]]
                            if failure is not None:
                                if operation["operation"] == "SUBMIT" and getattr(failure, "definitive_rejection", False) is True:
                                    live_op["state"] = "DONE"
                                    current["status"] = "REJECTED"
                                    current["terminal_reason"] = getattr(failure, "code", "BROKER_REJECTED")
                                    self._release(current)
                                else:
                                    live_op["state"] = "UNKNOWN"
                                    current["status"] = "SUBMISSION_UNKNOWN" if operation["operation"] == "SUBMIT" else "CANCEL_PENDING"
                                    state["gate"]["recovery_required"] = True
                                    state["gate"]["ready"] = False
                                    self._arm = None
                                    self._readiness = None
                                    if getattr(failure, "code", None) in {"BROKER_AUTH_FAILED", "BROKER_ACCOUNT_CHANGED"}:
                                        state["account_binding_valid"] = False
                            elif operation["operation"] == "CANCEL":
                                if not isinstance(response, dict) or response.get("request_accepted") is not True:
                                    live_op["state"] = "UNKNOWN"
                                    state["gate"]["recovery_required"] = True
                                else:
                                    live_op["state"] = "DONE"
                                    if mode == "SIMULATED":
                                        current["status"] = "CANCELED"
                                        self._release(current)
                                    elif current["status"] not in TERMINAL:
                                        current["status"] = "CANCEL_PENDING"
                            else:
                                if not isinstance(response, dict) or not response.get("order_id"):
                                    current["status"] = "SUBMISSION_UNKNOWN"
                                    live_op["state"] = "UNKNOWN"
                                    state["gate"]["recovery_required"] = True
                                    self._arm = None
                                else:
                                    current["broker_order_id"] = response["order_id"]
                                    current["arrival_at"] = iso(timestamp(now) + timedelta(milliseconds=self.config["modeled_latency_ms"]))
                                    live_op["state"] = "DONE"
                                    before_response = deepcopy(state)
                                    self.store.conn.execute("SAVEPOINT broker_response")
                                    try:
                                        self._broker_event(state, {**response, "kind": "broker_order", "event_id": "ack-" + operation["operation_id"]})
                                    except DomainError:
                                        self.store.conn.execute("ROLLBACK TO broker_response")
                                        state.clear()
                                        state.update(before_response)
                                        current = state["orders"][order["intent_id"]]
                                        live_op = next(o for o in state["outbox"] if o["operation_id"] == operation["operation_id"])
                                        current["status"] = "SUBMISSION_UNKNOWN"
                                        live_op["state"] = "UNKNOWN"
                                        self._quarantine(state, "MALFORMED_BROKER_RESPONSE", response)
                                    finally:
                                        self.store.conn.execute("RELEASE broker_response")
                    except sqlite3.Error:
                        self._storage_failed = True
                        self._arm = None
                        raise
        except sqlite3.Error:
            self._storage_failed = True
            self._arm = None
            raise
        except BaseException:
            self._arm = None
            self._readiness = None
            raise
        finally:
            self._dispatch_lock.release()

    def _broker_event(self, state, event):
        event_id = event.get("event_id") or "broker-" + digest(event)
        if not self.store.consume(event_id, event):
            return
        candidates = [o for o in state["orders"].values() if (event.get("client_order_id") and o["client_order_id"] == event["client_order_id"]) or (event.get("order_id") and o["broker_order_id"] == event["order_id"])]
        if len(candidates) != 1:
            self._quarantine(state, "UNOWNED_BROKER_EVENT", event)
            return
        order = candidates[0]
        if event.get("client_order_id", order["client_order_id"]) != order["client_order_id"] or (order["broker_order_id"] and event.get("order_id", order["broker_order_id"]) != order["broker_order_id"]):
            self._quarantine(state, "ORDER_IDENTITY_CONFLICT", event)
            return
        if event.get("symbol", order["symbol"]) != order["symbol"] or event.get("side", order["side"]) != order["side"] or event.get("qty", order["qty"]) != order["qty"]:
            self._quarantine(state, "ORDER_PAYLOAD_CONFLICT", event)
            return
        order["broker_order_id"] = event.get("order_id", order["broker_order_id"])
        cumulative = quantity(event.get("filled_qty", 0), allow_zero=True)
        if cumulative > order["qty"]:
            self._quarantine(state, "FILL_EXCEEDS_ORDER", event)
        if cumulative < order["filled_qty"]:
            return  # Stale cumulative report cannot unwind confirmed economics.
        average = decimal(event.get("filled_avg_price", "0"), nonnegative=True)
        cumulative_notional = money(average * cumulative)
        cumulative_fee = money(event.get("cumulative_fee", order["filled_fee"]))
        delta = cumulative - order["filled_qty"]
        if delta == 0 and cumulative and cumulative_notional != decimal(order["filled_notional"]):
            self._quarantine(state, "FILL_CORRECTION_REQUIRES_RECONCILIATION", event)
            return
        if cumulative_fee < decimal(order["filled_fee"]):
            self._quarantine(state, "FEE_CORRECTION_REQUIRES_RECONCILIATION", event)
            return
        if delta:
            delta_notional = cumulative_notional - decimal(order["filled_notional"])
            delta_fee = cumulative_fee - decimal(order["filled_fee"])
            if delta_notional <= 0:
                self._quarantine(state, "INVALID_FILL_ECONOMICS", event)
                return
            self._book_fill(state, order, delta, delta_notional, delta_fee, event_id, event)
            order["filled_qty"] = cumulative
            order["filled_notional"] = amount(cumulative_notional)
            order["filled_fee"] = amount(cumulative_fee)
            order["filled_avg_price"] = str(average)
            state["fill_count"] += 1
        elif cumulative_fee > decimal(order["filled_fee"]):
            extra_fee = cumulative_fee - decimal(order["filled_fee"])
            state["settled_cash"] = amount(decimal(state["settled_cash"]) - extra_fee)
            state["fees"] = amount(decimal(state["fees"]) + extra_fee)
            self.store.post("fee-" + event_id, state["now"], "reported order fee", [{"account": "fees", "amount": amount(extra_fee)}, {"account": "cash:settled", "amount": amount(-extra_fee)}], event)
            order["filled_fee"] = amount(cumulative_fee)
        status = event.get("status", "UNKNOWN")
        if status not in ORDER_STATES:
            self._quarantine(state, "UNKNOWN_BROKER_STATUS", event)
            if order["status"] == "DISPATCHING":
                order["status"] = "SUBMISSION_UNKNOWN"
        elif cumulative >= order["qty"]:
            order["status"] = "FILLED"
        elif status == "FILLED":
            self._quarantine(state, "INCONSISTENT_FILLED_STATUS", event)
        elif order["status"] in TERMINAL:
            pass
        elif order["status"] == "CANCEL_PENDING" and status not in TERMINAL:
            pass
        elif cumulative and status == "ACKNOWLEDGED":
            order["status"] = "PARTIALLY_FILLED"
        else:
            order["status"] = status
        remaining = max(0, order["qty"] - order["filled_qty"])
        if order["status"] in TERMINAL:
            self._release(order)
        elif order["side"] == "buy":
            notional = money(remaining * decimal(order["reserve_unit"]))
            fee_rate = decimal(self.config["fee_bps"]) / 10000 if state["execution_mode"] == "SIMULATED" else Decimal(0)
            order["reserved_notional"] = amount(notional)
            order["reserved_cash"] = amount(notional + notional * fee_rate)
        else:
            order["reserved_shares"] = remaining
        self._evaluate_loss(state)
        self._verify_journal(state)

    def _book_fill(self, state, order, qty, notional, fee, event_id, event):
        symbol = order["symbol"]
        position = state["positions"].setdefault(symbol, {"qty": 0, "cost_basis": "0.00", "average_price": "0.00", "strategy_id": order["strategy_id"], "entry_atr": order.get("entry_atr"), "first_fill_count": state["bar_counts"].get(symbol, 0), "bars_held": 0})
        owners = {working["strategy_id"] for working in self._working(state, symbol) if working["intent_id"] != order["intent_id"]}
        if position["qty"]:
            owners.add(position["strategy_id"])
        ownership_conflict = bool(owners - {order["strategy_id"]})
        if order["side"] == "buy":
            if not position["qty"]:
                position.update(strategy_id=order["strategy_id"], entry_atr=order.get("entry_atr"), first_fill_count=state["bar_counts"].get(symbol, 0), bars_held=0)
            position["qty"] += qty
            position["cost_basis"] = amount(decimal(position["cost_basis"]) + notional)
            position["average_price"] = str(decimal(position["cost_basis"]) / position["qty"])
            state["settled_cash"] = amount(decimal(state["settled_cash"]) - notional - fee)
            postings = [{"account": "inventory:" + symbol, "amount": amount(notional)}, {"account": "fees", "amount": amount(fee)}, {"account": "cash:settled", "amount": amount(-notional - fee)}]
            if notional > money(qty * decimal(order["limit_price"])):
                self._quarantine(state, "BUY_FILL_EXCEEDED_LIMIT", event)
        else:
            if qty > position["qty"]:
                self._quarantine(state, "EXTERNAL_OVERSELL", event)
                # Keep the executed short visible; do not silently discard broker
                # evidence or manufacture a flat position.
                basis = decimal(position["cost_basis"]) + money((qty - position["qty"]) * notional / qty)
            else:
                basis = decimal(position["cost_basis"]) if qty == position["qty"] else money(decimal(position["cost_basis"]) * qty / position["qty"])
            position["qty"] -= qty
            position["cost_basis"] = amount(decimal(position["cost_basis"]) - basis)
            position["average_price"] = str(decimal(position["cost_basis"]) / position["qty"]) if position["qty"] else "0.00"
            proceeds = money(notional - fee)
            state["unsettled_cash"] = amount(decimal(state["unsettled_cash"]) + proceeds)
            state["realized_pnl"] = amount(decimal(state["realized_pnl"]) + notional - basis)
            due = self._settlement_due(state)
            state["settlements"].append({"settlement_id": event_id, "amount": amount(proceeds), "due_at": due, "settled": False})
            postings = [{"account": "cash:unsettled", "amount": amount(proceeds)}, {"account": "fees", "amount": amount(fee)}, {"account": "inventory:" + symbol, "amount": amount(-basis)}, {"account": "realized_pnl", "amount": amount(basis - notional)}]
            if not position["qty"]:
                state["cooldown_until"][symbol] = state["bar_counts"].get(symbol, 0) + 2
            if notional < money(qty * decimal(order["limit_price"])):
                self._quarantine(state, "SELL_FILL_BELOW_LIMIT", event)
        state["fees"] = amount(decimal(state["fees"]) + fee)
        if ownership_conflict:
            position["ownership_conflict"] = sorted({owner for owner in owners | {order["strategy_id"]} if owner is not None} | set(position.get("ownership_conflict", [])))
            position["strategy_id"] = None
            self._quarantine(state, "POSITION_OWNERSHIP_CONFLICT_AFTER_FILL", event)
        if symbol not in state["marks"]:
            state["marks"][symbol] = {"price": str(notional / qty), "at": state["now"]}
        self.store.post("fill-" + event_id, state["now"], f"{order['side']} execution", postings, {"intent_id": order["intent_id"], "event": event})
        if decimal(state["settled_cash"]) < 0:
            self._quarantine(state, "NEGATIVE_SETTLED_CASH", event)

    def _settlement_due(self, state):
        calendar = self._calendar()
        if calendar is None:
            return None
        try:
            return iso(calendar.next_settlement(timestamp(state["now"])))
        except (ValueError, KeyError, TypeError):
            return None

    def _quarantine(self, state, reason, evidence):
        state["gate"]["recovery_required"] = True
        state["gate"]["ready"] = False
        state["unresolved_issue"] = reason
        state["observations"].append({"reason": reason, "at": state["now"], "evidence": deepcopy(evidence)})
        self._arm = None

    def deliver(self, event: Mapping[str, Any]):
        event = deepcopy(dict(event))
        kind = event.get("kind")
        if kind in {"system_resume", "authentication_failure", "credentials_changed", "scope_changed", "endpoint_changed"} and not event.get("event_id"):
            # Each observed connection/wake transition is new. Hashing a generic
            # disconnect envelope would suppress a later disconnect after rearm.
            event["event_id"] = "observation-" + str(uuid.uuid4())
        with self._lock:
            try:
                with self.store.transaction() as state:
                    if kind in {"bar", "bar_open", "quote"}:
                        when = self._event_time(event)
                        if when > timestamp(state["now"]):
                            if not any(digest(e) == digest(event) for e in state["pending_events"]):
                                state["pending_events"].append(event)
                            return
                    self._event(state, event)
            except DomainError as exc:
                with self.store.transaction() as state:
                    self._quarantine(state, "INPUT_" + exc.code, event)
                raise
            except sqlite3.Error:
                self._storage_failed = True
                self._arm = None
                raise

    def _event(self, state, event):
        kind = event.get("kind")
        if not isinstance(kind, str):
            raise DomainError("UNKNOWN_EVENT_KIND")
        if kind == "broker_order":
            self._broker_event(state, event)
            return
        key = event.get("event_id") or ("bar:" + str(event.get("symbol")) + ":" + str(event.get("bar_id")) if kind == "bar" else "open:" + str(event.get("symbol")) + ":" + str(event.get("bar_id")) if kind == "bar_open" else kind + ":" + digest(event))
        if not self.store.consume(key, event):
            return
        if kind == "bar":
            self._bar(state, event)
        elif kind == "bar_open":
            self._opening(state, event)
        elif kind == "quote":
            quote = self._quote(event)
            if quote["symbol"] not in self.config["symbols"]:
                raise DomainError("INSTRUMENT_NOT_ALLOWED")
            previous = state["quotes"].get(quote["symbol"])
            if previous and timestamp(previous["observed_at"]) > timestamp(quote["observed_at"]):
                return
            state["quotes"][quote["symbol"]] = quote
            if timestamp(quote["observed_at"]) <= timestamp(state["now"]):
                state["marks"][quote["symbol"]] = {"price": amount((decimal(quote["bid"]) + decimal(quote["ask"])) / 2), "at": quote["observed_at"]}
                state["last_mark_at"] = quote["observed_at"]
                self._evaluate_loss(state)
        elif kind == "mark":
            symbol = event.get("symbol")
            if symbol not in self.config["symbols"]:
                raise DomainError("INSTRUMENT_NOT_ALLOWED")
            at = timestamp(event.get("observed_at"))
            if event.get("fresh") is not True or at > timestamp(state["now"]) or (timestamp(state["now"]) - at).total_seconds() > self.config["quote_ttl_seconds"]:
                self._quarantine(state, "STALE_VALUATION", event)
                return
            state["marks"][symbol] = {"price": str(decimal(event.get("price"), positive=True)), "at": iso(at)}
            state["last_mark_at"] = iso(at)
            self._evaluate_loss(state)
        elif kind in {"system_resume", "authentication_failure", "credentials_changed", "scope_changed", "endpoint_changed"}:
            self._arm = None
            self._readiness = None
            if kind == "system_resume" and state["execution_mode"] == "SIMULATED":
                state["gate"]["operator_stop"] = True
                state["gate"]["paused_strategies"] = True
                state["replay"].update(running=False, steps_remaining=0)
            else:
                state["gate"]["recovery_required"] = True
            state["gate"]["ready"] = False
            if kind != "system_resume":
                state["account_binding_valid"] = False
            self._invalidate_unsent(state, kind.upper())
        elif kind == "cash_flow":
            if state["execution_mode"] != "SIMULATED":
                raise DomainError("UNVERIFIED_EXTERNAL_CASH_FLOW")
            flow = money(event.get("amount"))
            before = self._equity(state)
            units = decimal(state["units"], positive=True)
            if before <= 0 or decimal(state["settled_cash"]) + flow - self._reserved_cash(state) < 0:
                raise DomainError("INVALID_CASH_FLOW")
            new_units = units + flow / (before / units)
            if new_units <= 0:
                raise DomainError("INVALID_PORTFOLIO_UNITS")
            state["units"] = str(new_units)
            state["settled_cash"] = amount(decimal(state["settled_cash"]) + flow)
            state["session_flows"] = amount(decimal(state["session_flows"]) + flow)
            self.store.post("flow-" + key, state["now"], "external simulated capital flow", [{"account": "cash:settled", "amount": amount(flow)}, {"account": "capital", "amount": amount(-flow)}], event)
        elif kind == "settlement":
            self._settle(state)
        else:
            raise DomainError("UNKNOWN_EVENT_KIND")

    def _bar(self, state, bar):
        from .data import validate_bar
        try:
            calendar = self._calendar()
            bar = validate_bar(bar, now=state["now"], calendar=calendar if hasattr(calendar, "session_for_bar") else None,
                               require_provenance=not self.inputs.allow_fixture_provenance)
        except ValueError as exc:
            raise DomainError(getattr(exc, "code", "INVALID_BAR")) from exc
        symbol = bar.get("symbol")
        if symbol not in self.config["symbols"] or not bar.get("bar_id"):
            raise DomainError("INVALID_BAR_IDENTITY")
        start, end, available = timestamp(bar.get("start")), timestamp(bar.get("end")), timestamp(bar.get("available_at"))
        if (end - start).total_seconds() != self.config["bar_interval_seconds"] or available < end or end > timestamp(state["now"]) or available > timestamp(state["now"]) or bar.get("complete") is not True:
            raise DomainError("INCOMPLETE_OR_INVALID_BAR")
        prices = [decimal(bar.get(k), positive=True) for k in ("open", "high", "low", "close")]
        if prices[1] < max(prices[0], prices[3]) or prices[2] > min(prices[0], prices[3]) or prices[1] < prices[2]:
            raise DomainError("INVALID_OHLC")
        quantity(bar.get("volume"), allow_zero=True)
        previous = state["watermarks"].get(symbol)
        history = state["histories"].setdefault(symbol, [])
        repeated = next((old for old in history if old["bar_id"] == bar["bar_id"] or old["start"] == bar["start"]), None)
        if repeated:
            if any(repeated.get(k) != bar.get(k) for k in ("open", "high", "low", "close", "volume", "revision_id")):
                state["observations"].append({"reason": "BAR_REVISION_RESEARCH_ONLY", "evidence": deepcopy(bar), "at": state["now"]})
            return
        if (previous and timestamp(previous["available_at"]) > available) or (history and timestamp(history[-1]["end"]) > start):
            state["observations"].append({"reason": "LATE_BAR_RESEARCH_ONLY", "evidence": deepcopy(bar), "at": state["now"]})
            return
        state["processed_bar_ids"].append(bar["bar_id"])
        state["watermarks"][symbol] = {"bar_id": bar["bar_id"], "available_at": iso(available), "end": iso(end)}
        history.append(deepcopy(bar))
        if len(history) > self.config["history_limit"]:
            raise DomainError("HISTORY_RETENTION_LIMIT", "checkpoint dataset rather than silently change EMA history")
        state["bar_counts"][symbol] = state["bar_counts"].get(symbol, 0) + 1
        state["marks"][symbol] = {"price": str(prices[3]), "at": iso(available)}
        state["last_mark_at"] = iso(available)
        self._record_opening_price(state, symbol, start, prices[0])
        if symbol in state["positions"] and state["positions"][symbol]["qty"]:
            state["positions"][symbol]["bars_held"] = state["bar_counts"][symbol] - state["positions"][symbol]["first_fill_count"]
        self._evaluate_loss(state)
        if state["gate"]["paused_strategies"] or (self.config["evaluation_start"] and available < timestamp(self.config["evaluation_start"])):
            return
        if len(history) < self.config["warmup_bars"]:
            return
        from .strategies import evaluate
        for strategy in self.config["active_strategy_ids"]:
            position = state["positions"].get(symbol)
            if position and position["qty"] and position["strategy_id"] != strategy:
                continue
            if self._working(state, symbol):
                continue
            cooldown = max(0, state["cooldown_until"].get(symbol, 0) - state["bar_counts"][symbol] + 1)
            signal = evaluate(strategy, history, target_weight=self.config["strategy_target_weight"], position=position if position and position["qty"] else None, cooldown_remaining=cooldown)
            if signal:
                side = "sell" if decimal(signal["target_weight"]) == 0 else "buy"
                limit = prices[3] * (Decimal("0.999") if side == "sell" else Decimal("1.001"))
                proposal = {**signal, "reference_price": str(prices[3]), "limit_price": amount(limit), "decision_at": iso(available), "order_type": "LIMIT", "time_in_force": "DAY"}
                self._target(state, proposal)

    def _opening(self, state, event):
        if state["execution_mode"] != "SIMULATED":
            raise DomainError("SIMULATION_EVENT_IN_PAPER_MODE")
        symbol = event.get("symbol")
        if symbol not in self.config["symbols"]:
            raise DomainError("INSTRUMENT_NOT_ALLOWED")
        at = timestamp(event.get("at"))
        price = decimal(event.get("price"), positive=True)
        volume = quantity(event.get("prior_completed_volume"), allow_zero=True)
        available = int((volume * decimal(self.config["max_participation_fraction"])).to_integral_value(rounding=ROUND_DOWN))
        if at > timestamp(state["now"]):
            raise DomainError("FUTURE_OPEN_EVENT")
        if not self.store.consume("liquidity:" + symbol + ":" + iso(at), {"kind": "opening_liquidity", "symbol": symbol, "at": iso(at), "price": str(price), "prior_completed_volume": volume}):
            return
        state["marks"][symbol] = {"price": str(price), "at": iso(at)}
        state["last_mark_at"] = iso(at)
        self._record_opening_price(state, symbol, at, price)
        self._evaluate_loss(state)
        for order in sorted(self._working(state, symbol), key=lambda o: (o["created_at"], o["intent_id"])):
            if available <= 0:
                break
            if order["status"] not in {"ACKNOWLEDGED", "PARTIALLY_FILLED", "CANCEL_PENDING"} or not order["arrival_at"] or timestamp(order["arrival_at"]) > at:
                continue
            if order["session_id"] != self._session(state).get("session_id"):
                order["status"] = "EXPIRED"
                self._release(order)
                continue
            slip = decimal(self.config["slippage_bps"]) / 10000
            fill_price = money(price * (1 + slip if order["side"] == "buy" else 1 - slip))
            if (order["side"] == "buy" and fill_price > decimal(order["limit_price"])) or (order["side"] == "sell" and fill_price < decimal(order["limit_price"])):
                continue
            qty = min(available, order["qty"] - order["filled_qty"])
            if qty <= 0:
                continue
            total_qty = order["filled_qty"] + qty
            total_notional = decimal(order["filled_notional"]) + qty * fill_price
            total_fee = money(total_notional * decimal(self.config["fee_bps"]) / 10000)
            fill = {"kind": "broker_order", "event_id": "sim-fill-" + digest({"open": event.get("event_id", event.get("bar_id")), "order": order["intent_id"]}),
                    "order_id": order["broker_order_id"], "client_order_id": order["client_order_id"], "symbol": symbol,
                    "side": order["side"], "qty": order["qty"], "filled_qty": total_qty, "filled_avg_price": str(total_notional / total_qty),
                    "cumulative_fee": amount(total_fee), "status": "FILLED" if total_qty == order["qty"] else "PARTIALLY_FILLED"}
            self._broker_event(state, fill)
            available -= qty

    def _event_time(self, event):
        if event["kind"] == "bar":
            return max(timestamp(event.get("available_at")), timestamp(event.get("received_at", event.get("available_at"))))
        if event["kind"] == "bar_open":
            return timestamp(event.get("at"))
        return timestamp(event.get("received_at", event.get("observed_at")))

    def _move_clock(self, state, now):
        state["now"] = iso(now)
        session = self._session(state)
        sid = session.get("session_id")
        if sid and sid != state["session_id"]:
            state["session_id"] = sid
            state["session_open_cash"] = amount(decimal(state["settled_cash"]) + decimal(state["unsettled_cash"]))
            state["session_open_positions"] = {s: p["qty"] for s, p in state["positions"].items() if p["qty"]}
            state["session_open_marks"] = {}
            state["session_baseline_pending"] = bool(state["session_open_positions"])
            state["session_baseline_at"] = session["open"]
            state["session_open_equity"] = None if state["session_baseline_pending"] else state["session_open_cash"]
            state["daily_pnl"] = None if state["session_baseline_pending"] else "0.00"
            state["session_flows"] = "0.00"
            state["session_intents"] = 0
            self._arm = None
            self._readiness = None
        if state["execution_mode"] == "SIMULATED":
            for order in self._working(state):
                if order.get("session_close") and timestamp(state["now"]) >= timestamp(order["session_close"]):
                    order["status"] = "EXPIRED"
                    order["terminal_reason"] = "SIMULATED_DAY_EXPIRY"
                    self._release(order)
                    for operation in state["outbox"]:
                        if operation["intent_id"] == order["intent_id"] and operation["state"] == "PREPARED":
                            operation["state"] = "INVALIDATED"
        self._settle(state)

    def _record_opening_price(self, state, symbol, at, price):
        """Capture actual opening evidence, never a stale prior-close mark."""
        if not state["session_baseline_pending"] or symbol not in state["session_open_positions"]:
            return
        if timestamp(at) != timestamp(state["session_baseline_at"]):
            return
        state["session_open_marks"][symbol] = str(price)
        if set(state["session_open_positions"]) <= set(state["session_open_marks"]):
            baseline = decimal(state["session_open_cash"]) + sum((qty * decimal(state["session_open_marks"][s]) for s, qty in state["session_open_positions"].items()), Decimal(0))
            if baseline <= 0:
                self._quarantine(state, "INVALID_OPENING_VALUATION", {"opening_equity": str(baseline)})
                return
            state["session_open_equity"] = amount(baseline)
            state["session_baseline_pending"] = False

    def advance(self, now: str):
        current_time = timestamp(now)
        with self._lock:
            try:
                with self.store.transaction() as state:
                    if current_time < timestamp(state["now"]):
                        raise DomainError("CLOCK_REGRESSION")
                    due, future = [], []
                    for event in state["pending_events"]:
                        when = self._event_time(event)
                        (due if when <= current_time else future).append((when, event))
                    state["pending_events"] = [e for _, e in future]
                    for at, event in sorted(due, key=lambda item: (item[0], 0 if item[1]["kind"] == "bar_open" else 1)):
                        self._move_clock(state, max(timestamp(state["now"]), at))
                        self._event(state, event)
                    self._move_clock(state, current_time)
                    if state["execution_mode"] == "BROKER_PAPER":
                        self._arm_error(state)
                    state["gate"]["ready"] = not state["gate"]["recovery_required"] and not self._health_error(state) and not self._broker_state_error(state)
            except DomainError as exc:
                with self.store.transaction() as state:
                    self._quarantine(state, "ADVANCE_" + exc.code, {"requested_at": now})
                raise
            except sqlite3.Error:
                self._storage_failed = True
                self._arm = None
                raise

    def _settle(self, state):
        for entry in state["settlements"]:
            if entry["settled"] or entry["due_at"] is None or timestamp(entry["due_at"]) > timestamp(state["now"]):
                continue
            value = decimal(entry["amount"])
            self.store.post("settlement-" + entry["settlement_id"], state["now"], "calendar-dated settlement", [{"account": "cash:settled", "amount": amount(value)}, {"account": "cash:unsettled", "amount": amount(-value)}], entry)
            state["settled_cash"] = amount(decimal(state["settled_cash"]) + value)
            state["unsettled_cash"] = amount(decimal(state["unsettled_cash"]) - value)
            entry["settled"] = True

    def _evaluate_loss(self, state):
        equity = self._equity(state)
        units = decimal(state["units"])
        if equity <= 0 or units <= 0:
            self._quarantine(state, "INVALID_VALUATION_BASELINE", {"equity": amount(equity)})
            return
        # A mixed portfolio of today's and yesterday's marks is not a coherent
        # NAV. Keep existing latches and wait for current valuations of all held
        # instruments; opening evidence is a separate requirement for daily P/L.
        session_open = state.get("session_baseline_at")
        if session_open and any(timestamp(state["marks"][s]["at"]) < timestamp(session_open) for s, p in state["positions"].items() if p["qty"]):
            return
        nav = equity / units
        peak = max(decimal(state["nav_high"]), nav)
        state["nav_high"] = str(peak)
        state["unit_nav"] = str(nav)
        state["drawdown_fraction"] = str(1 - nav / peak)
        gate = state["gate"]
        if not state["session_baseline_pending"]:
            opening = decimal(state["session_open_equity"])
            if opening <= 0:
                self._quarantine(state, "INVALID_OPENING_VALUATION", {"opening_equity": str(opening)})
                return
            pnl = equity - opening - decimal(state["session_flows"])
            state["daily_pnl"] = amount(pnl)
            if -pnl / opening >= decimal(self.config["daily_loss_fraction"]):
                gate["daily_loss_latched"] = True
        if 1 - nav / peak >= decimal(self.config["drawdown_fraction"]):
            gate["drawdown_latched"] = True
        gate["entry_latched"] = gate["daily_loss_latched"] or gate["drawdown_latched"]
        if gate["entry_latched"]:
            self._invalidate_unsent(state, "ENTRY_LATCH_ACTIVE", side="buy")

    def _verify_journal(self, state):
        balances = self.store.journal_balances()
        if sum((decimal(value) for value in balances.values()), Decimal(0)) != 0:
            raise DomainError("UNBALANCED_JOURNAL")
        for ledger_name, state_name in (("cash:settled", "settled_cash"), ("cash:unsettled", "unsettled_cash"), ("fees", "fees")):
            if money(balances.get(ledger_name, "0")) != money(state[state_name]):
                raise DomainError("LEDGER_STATE_MISMATCH", ledger_name)
        for symbol, position in state["positions"].items():
            if money(balances.get("inventory:" + symbol, "0")) != money(position["cost_basis"]):
                raise DomainError("LEDGER_POSITION_MISMATCH", symbol)
        if money(balances.get("realized_pnl", "0")) != -money(state["realized_pnl"]):
            raise DomainError("LEDGER_REALIZED_PNL_MISMATCH")

    def snapshot(self, *, durable=False):
        with self._lock:
            state = self.store.read(separate=durable)
            equity = self._equity(state)
            gate = deepcopy(state["gate"])
            reasons = []
            for flag, code in (("operator_stop", "STOP_GATE_ACTIVE"), ("entry_latched", "ENTRY_LATCH_ACTIVE"), ("recovery_required", "RECOVERY_REQUIRED")):
                if gate[flag]:
                    reasons.append(code)
            health = self._health_error(state) or self._broker_state_error(state)
            if health:
                reasons.append(health)
            arm_error = self._arm_error(state)
            if arm_error:
                reasons.append(arm_error)
            if state["session_baseline_pending"]:
                reasons.append("OPENING_VALUATION_PENDING")
            gate["reasons"] = reasons
            gate["ready"] = not state["gate"]["recovery_required"] and health is None
            return {"execution_mode": state["execution_mode"], "data_mode": state["data_mode"], "paper_dispatch_armed": self._arm is not None,
                    "state_version": state["state_version"], "now": state["now"], "database_path": str(self.database_path),
                    "account_ref": state["account_ref"], "policy_hash": state["policy_hash"], "gate": gate,
                    "orders": deepcopy(list(state["orders"].values())), "outbox": deepcopy(state["outbox"]),
                    "positions": {s: p["qty"] for s, p in state["positions"].items() if p["qty"]},
                    "position_details": {s: {**deepcopy(p), "current_price": amount(self._mark(state, s)), "market_value": amount(p["qty"] * self._mark(state, s)), "unrealized_pl": amount(p["qty"] * self._mark(state, s) - decimal(p["cost_basis"]))} for s, p in state["positions"].items()},
                    "cash": {"settled": state["settled_cash"], "unsettled": state["unsettled_cash"], "reserved": amount(self._reserved_cash(state)), "available": amount(decimal(state["settled_cash"]) - self._reserved_cash(state))},
                    "equity": amount(equity), "potential_gross_exposure": amount(self._exposure(state)),
                    "reserved_sell_qty": {s: self._reserved_shares(state, s) for s in self.config["symbols"]},
                    "fees": state["fees"], "realized_pnl": state["realized_pnl"], "fill_count": state["fill_count"],
                    "daily_pnl": state.get("daily_pnl", "0.00"), "unit_nav": state.get("unit_nav", "100"), "drawdown_fraction": state.get("drawdown_fraction", "0"),
                    "session_baseline": {"pending": state["session_baseline_pending"], "opening_equity": state["session_open_equity"], "at": state["session_baseline_at"]},
                    "processed_bar_ids": list(state["processed_bar_ids"]), "targets": deepcopy(state["targets"]),
                    "journal": self.store.journal(separate=durable), "replay": deepcopy(state["replay"]),
                    "risk_limits": {k: self.config[k] for k in ("max_position_fraction", "max_gross_fraction", "max_order_fraction", "max_strategy_fraction", "max_positions", "daily_loss_fraction", "drawdown_fraction")},
                    "health": {"ready": gate["ready"], "reasons": reasons, "storage": "FAILED" if self._storage_failed else "OK", "last_mark_at": state["last_mark_at"], "session": self._session(state)},
                    "strategies": {s: {"enabled": s in self.config["active_strategy_ids"], "target_weight": self.config["strategy_target_weight"]} for s in STRATEGIES},
                    "research": {"external_models_enabled": False}, "observations": deepcopy(state["observations"])}

    def command_receipt(self, command_id):
        with self._lock:
            item = self.store.command(command_id)
            return deepcopy(item[1]) if item else None

    def backup(self, destination: Path):
        with self._lock:
            self._verify_journal(self.store.read())
            self.store.backup(Path(destination))
        return str(Path(destination))

    def crash_restart(self):
        with self._lock:
            broker, inputs, config, workdir = self._broker, self.inputs, dict(self.config), self.workdir
            self.close()
            self.__init__(workdir, config, broker=broker, inputs=inputs)

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._arm = None
            self._readiness = None
            self.store.close()
            if self._account_lock:
                self._account_lock.close()
            self._database_lock.close()
            self._closed = True
