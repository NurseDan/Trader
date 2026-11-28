"""Frozen reference strategies. Pure proposals, without orders, I/O or models."""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Mapping, Sequence

from dobar_quant.data import DataError, inspect_bars
from dobar_quant.data.bars import decimal
from .indicators import IndicatorSnapshot, classify_regime, ema, indicators, true_ranges

STRATEGY_IDS = ("trend_breakout_v1", "filtered_mean_reversion_v1")
WARMUP_BARS = 100


def analyze(bars: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Observable strategy readiness, separate from the optional target result.

    The engine has already validated observation time/calendar/provenance.
    Older acceptance fixture dictionaries deliberately lack source metadata.
    """
    quality = inspect_bars(bars, require_provenance=False)
    if quality.state == "INVALID":
        return {"state": "INVALID", "reasons": list(quality.reasons), "regime": "UNKNOWN"}
    snapshot = indicators(bars)
    if quality.state == "WARMUP":
        return {"state": "WARMUP", "reasons": ["WARMUP"], **snapshot.as_dict()}
    reasons = []
    if snapshot.atr14 is None or snapshot.atr14 <= 0:
        reasons.append("ZERO_OR_UNKNOWN_ATR")
    if snapshot.std20 is None or snapshot.std20 <= 0:
        reasons.append("ZERO_OR_UNKNOWN_VARIANCE")
    return {"state": "INELIGIBLE" if reasons else "READY", "reasons": reasons,
            **snapshot.as_dict()}


def evaluate(strategy_id, bars, target_weight="0.10", position=None, cooldown_remaining=0):
    """Return a deterministic target proposal or None.

    Caller supplies one symbol's chronological, observed, completed bars.
    Holding bars and cooldown are measured/persisted by the Engine from fills;
    repeated evaluation has no side effects and cannot decrement cooldown.
    """
    if strategy_id not in STRATEGY_IDS:
        raise DataError("UNKNOWN_STRATEGY", "Strategy ID must name an immutable reference version")
    weight = decimal(target_weight)
    if weight > Decimal('.10'):
        raise DataError("INVALID_TARGET", "Reference per-instrument target cannot exceed 10 percent")
    if isinstance(cooldown_remaining, bool) or not isinstance(cooldown_remaining, int) or cooldown_remaining < 0:
        raise DataError("INVALID_COOLDOWN", "Cooldown must be a nonnegative completed-bar count")
    quality = inspect_bars(bars, require_provenance=False)
    if not bars or quality.state == "INVALID":
        return None
    last, position = bars[-1], position or {}
    qty = position.get("qty", 0)
    if isinstance(qty, bool) or not isinstance(qty, int) or qty < 0:
        raise DataError("INVALID_POSITION", "Long whole-share position required")
    bars_held = position.get("bars_held", 0)
    if isinstance(bars_held, bool) or not isinstance(bars_held, int) or bars_held < 0:
        raise DataError("INVALID_HOLDING_TIME", "Holding bars must come from first confirmed fill")
    ind, close = indicators(bars), decimal(last["close"])

    def result(weight_value: str, reason: str, entry: bool = False) -> dict[str, Any]:
        proposal = {"strategy_id": strategy_id, "symbol": last["symbol"],
                    "source_bar_id": last["bar_id"], "target_weight": weight_value, "reason": reason}
        if entry and ind.atr14 is not None:
            proposal["entry_atr"] = str(ind.atr14)
        return proposal

    # Exit controls remain active during entry cooldown, regime changes and
    # insufficient entry warmup. No fabricated entry price/ATR is substituted.
    if qty:
        if strategy_id == "trend_breakout_v1":
            if bars_held >= 24:
                return result("0", "MAX_HOLDING_24_BARS")
            if ind.ema20 is not None and close < ind.ema20:
                return result("0", "CLOSE_BELOW_EMA20")
            if len(bars) >= 11 and close < min(decimal(bar["low"]) for bar in bars[-11:-1]):
                return result("0", "CLOSE_BELOW_PRIOR_10_LOW")
        else:
            if bars_held >= 12:
                return result("0", "MAX_HOLDING_12_BARS")
            if ind.sma20 is not None and close >= ind.sma20:
                return result("0", "CLOSE_REACHED_SMA20")
            if position.get("average_price") is not None and position.get("entry_atr") is not None:
                threshold = decimal(position["average_price"]) - 2 * decimal(position["entry_atr"])
                if close < threshold:
                    return result("0", "ENTRY_ATR_STOP")
            if ind.regime == "DOWNTREND":
                return result("0", "REGIME_DOWNTREND")
        return None
    if quality.state != "READY" or cooldown_remaining or ind.atr14 is None or ind.atr14 <= 0 or ind.std20 is None or ind.std20 <= 0:
        return None
    if strategy_id == "trend_breakout_v1":
        previous_high = max(decimal(bar["high"]) for bar in bars[-21:-1])
        if ind.regime == "UPTREND" and close > previous_high:
            return result(str(weight), "UPTREND_PRIOR_20_HIGH_BREAKOUT", entry=True)
    elif ind.regime == "RANGE" and ind.zscore20 is not None and ind.zscore20 <= Decimal('-2'):
        return result(str(weight), "RANGE_ZSCORE_AT_MOST_MINUS_2", entry=True)
    return None


__all__ = ["STRATEGY_IDS", "WARMUP_BARS", "IndicatorSnapshot", "analyze", "evaluate",
           "classify_regime", "ema", "indicators", "true_ranges"]
