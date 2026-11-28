"""Strict configuration and trusted dependency inputs. Never reads environment keys."""
from __future__ import annotations

import tomllib
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .domain import DomainError, amount, decimal, digest, iso, quantity

PAPER_ORIGIN = "https://paper-api.alpaca.markets"
STRATEGIES = ("trend_breakout_v1", "filtered_mean_reversion_v1")
DEFAULTS = {
    "execution_mode": "SIMULATED", "data_mode": "SYNTHETIC",
    "paper_endpoint": PAPER_ORIGIN, "initial_cash": "10000.00",
    "now": "2026-11-23T14:30:00Z", "bar_interval_seconds": 300,
    "max_position_fraction": "0.10", "max_gross_fraction": "0.50",
    "max_order_fraction": "0.05", "max_strategy_fraction": "0.25",
    "max_positions": 5, "max_open_orders": 5, "max_intents_per_session": 20,
    "daily_loss_fraction": "0.01", "drawdown_fraction": "0.05",
    "slippage_bps": "5", "fee_bps": "1", "price_reserve_buffer_bps": "0",
    "max_participation_fraction": "0.01", "modeled_latency_ms": 500,
    "quote_ttl_seconds": 2, "quote_receipt_ttl_seconds": 2,
    "max_spread_bps": "30", "proposal_ttl_seconds": 300,
    "paper_dispatch_close_buffer_seconds": 60, "readiness_ttl_seconds": 60,
    "broker_snapshot_ttl_seconds": 60, "clock_max_skew_seconds": 2,
    "symbols": ["XONE", "XTWO"], "active_strategy_ids": list(STRATEGIES),
    "strategy_target_weight": "0.10", "evaluation_start": None,
    "research_enabled": False, "allow_external_execution": False,
    "warmup_bars": 100, "history_limit": 10000,
}


@dataclass
class RuntimeInputs:
    """Trusted composition dependencies, never deserialized from HTTP/config files.

    A test harness can supply an isolated explicit calendar, initial quotes and
    verified cash evidence. No input flag grants paper write authorization.
    """
    calendar: Any = None
    initial_now: str | None = None
    quotes: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    initial_watermarks: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    account_registry_dir: Path | None = None
    settled_cash_verified: bool = False
    settled_cash_evidence: Mapping[str, Any] | None = None
    allow_fixture_provenance: bool = False
    fault: Any = None


def validate_config(values: Mapping[str, Any] | None = None) -> dict:
    supplied = dict(values or {})
    if "paper_dispatch_armed" in supplied or "auto_arm" in supplied:
        raise DomainError("CONFIG_ARMING_FORBIDDEN")
    if "url_override" in supplied:
        raise DomainError("ENDPOINT_OVERRIDE_FORBIDDEN")
    unknown = set(supplied) - set(DEFAULTS)
    if unknown:
        raise DomainError("UNKNOWN_CONFIG_FIELD", ",".join(sorted(unknown)))
    cfg = deepcopy(DEFAULTS)
    cfg.update(supplied)
    if not isinstance(cfg["execution_mode"], str) or cfg["execution_mode"] not in {"SIMULATED", "BROKER_PAPER"}:
        raise DomainError("INVALID_EXECUTION_MODE")
    if not isinstance(cfg["data_mode"], str) or cfg["data_mode"] not in {"SYNTHETIC", "HISTORICAL", "LIVE"}:
        raise DomainError("INVALID_DATA_MODE")
    if cfg["execution_mode"] == "SIMULATED" and cfg["data_mode"] == "LIVE":
        raise DomainError("EXTERNAL_DATA_DISABLED")
    if cfg["paper_endpoint"] != PAPER_ORIGIN:
        raise DomainError("PAPER_ENDPOINT_REJECTED")
    if cfg["allow_external_execution"] is not False:
        raise DomainError("EXTERNAL_EXECUTION_DISABLED")
    if cfg["research_enabled"] is not False:
        raise DomainError("EXTERNAL_RESEARCH_DISABLED")
    cfg["initial_cash"] = amount(decimal(cfg["initial_cash"], positive=True))
    if decimal(cfg["initial_cash"]) <= 0:
        raise DomainError("INVALID_INITIAL_CASH")
    for name in ("max_position_fraction", "max_gross_fraction", "max_order_fraction", "max_strategy_fraction", "daily_loss_fraction", "drawdown_fraction", "max_participation_fraction", "strategy_target_weight"):
        number = decimal(cfg[name], positive=True, name=name)
        if number > 1:
            raise DomainError("INVALID_POLICY_FRACTION", name)
        cfg[name] = str(number)
    if decimal(cfg["max_order_fraction"]) > decimal(cfg["max_position_fraction"]) or decimal(cfg["max_position_fraction"]) > decimal(cfg["max_gross_fraction"]):
        # A smaller gross fixture is permitted to test shared admission; order cap
        # may exceed the current available gross budget and will then be rejected.
        if decimal(cfg["max_order_fraction"]) > decimal(cfg["max_position_fraction"]):
            raise DomainError("INCONSISTENT_ORDER_POSITION_LIMIT")
    for name in ("slippage_bps", "fee_bps", "price_reserve_buffer_bps", "max_spread_bps"):
        cfg[name] = str(decimal(cfg[name], nonnegative=True, name=name))
    for name in ("bar_interval_seconds", "max_positions", "max_open_orders", "max_intents_per_session", "quote_ttl_seconds", "quote_receipt_ttl_seconds", "proposal_ttl_seconds", "readiness_ttl_seconds", "broker_snapshot_ttl_seconds", "clock_max_skew_seconds", "history_limit"):
        quantity(cfg[name])
    for name in ("modeled_latency_ms", "paper_dispatch_close_buffer_seconds", "warmup_bars"):
        quantity(cfg[name], allow_zero=True)
    if cfg["bar_interval_seconds"] != 300 or cfg["warmup_bars"] < 100:
        raise DomainError("UNSUPPORTED_BAR_POLICY")
    symbols = cfg["symbols"]
    if not isinstance(symbols, list) or not symbols or len(symbols) > 10 or any(not isinstance(s, str) for s in symbols):
        raise DomainError("INVALID_SYMBOL_ALLOWLIST")
    if len(set(symbols)) != len(symbols) or any(not s or len(s) > 20 or not all(c.isalnum() or c in ".-_" for c in s) for s in symbols):
        raise DomainError("INVALID_SYMBOL_ALLOWLIST")
    if not isinstance(cfg["active_strategy_ids"], list) or any(s not in STRATEGIES for s in cfg["active_strategy_ids"]) or len(set(cfg["active_strategy_ids"])) != len(cfg["active_strategy_ids"]):
        raise DomainError("INVALID_STRATEGY_VERSION")
    cfg["now"] = iso(cfg["now"])
    if cfg["evaluation_start"] is not None:
        cfg["evaluation_start"] = iso(cfg["evaluation_start"])
    return cfg


def policy_hash(config: Mapping[str, Any]) -> str:
    return digest({k: v for k, v in config.items() if k not in {"now", "evaluation_start"}})


def load_config(path: Path) -> dict:
    """Load this runtime's flat TOML schema; unknown fields are errors."""
    with Path(path).open("rb") as stream:
        return validate_config(tomllib.load(stream))
