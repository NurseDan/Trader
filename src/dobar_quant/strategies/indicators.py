"""Causal deterministic indicators; warmup remains unknown, never filled with zero."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, localcontext
from typing import Mapping, Sequence, Any

from dobar_quant.data.bars import decimal


def ema(values: Sequence[Decimal], period: int) -> list[Decimal | None]:
    if isinstance(period, bool) or not isinstance(period, int) or period < 1:
        raise ValueError("positive integer EMA period required")
    output: list[Decimal | None] = [None] * len(values)
    if len(values) < period:
        return output
    with localcontext() as ctx:
        ctx.prec = 34
        current = sum(values[:period], Decimal(0)) / period
        output[period - 1] = current
        alpha = Decimal(2) / (period + 1)
        for i in range(period, len(values)):
            current = alpha * values[i] + (1 - alpha) * current
            output[i] = current
    return output


def true_ranges(bars: Sequence[Mapping[str, Any]]) -> list[Decimal]:
    result, previous_close = [], None
    for bar in bars:
        high, low, close = (decimal(bar[key]) for key in ("high", "low", "close"))
        result.append(max(high - low, abs(high - previous_close), abs(low - previous_close))
                      if previous_close is not None else high - low)
        previous_close = close
    return result


def classify_regime(ema20: Decimal | None, ema50: Decimal | None,
                    ema50_five_bars_ago: Decimal | None, atr14: Decimal | None) -> str:
    if any(value is None for value in (ema20, ema50, ema50_five_bars_ago, atr14)) or atr14 <= 0:
        return "UNKNOWN"
    gap, change, boundary = ema20 - ema50, ema50 - ema50_five_bars_ago, Decimal('.25') * atr14
    if gap > boundary and change > 0:
        return "UPTREND"
    if gap < -boundary and change < 0:
        return "DOWNTREND"
    if abs(gap) <= boundary and abs(change) <= boundary:
        return "RANGE"
    return "UNCLASSIFIED"


@dataclass(frozen=True)
class IndicatorSnapshot:
    ema20: Decimal | None
    ema50: Decimal | None
    atr14: Decimal | None
    sma20: Decimal | None
    std20: Decimal | None
    zscore20: Decimal | None
    regime: str

    def as_dict(self) -> dict[str, str | None]:
        return {key: str(value) if value is not None else None for key, value in self.__dict__.items()}


def indicators(bars: Sequence[Mapping[str, Any]]) -> IndicatorSnapshot:
    if not bars:
        return IndicatorSnapshot(None, None, None, None, None, None, "UNKNOWN")
    with localcontext() as ctx:
        ctx.prec = 34
        closes = [decimal(bar["close"]) for bar in bars]
        fast, slow = ema(closes, 20), ema(closes, 50)
        ranges = true_ranges(bars)
        atr = sum(ranges[-14:], Decimal(0)) / 14 if len(ranges) >= 14 else None
        sma = sum(closes[-20:], Decimal(0)) / 20 if len(closes) >= 20 else None
        variance = sum(((price - sma) ** 2 for price in closes[-20:]), Decimal(0)) / 20 if sma is not None else None
        std = variance.sqrt() if variance is not None else None
        zscore = (closes[-1] - sma) / std if std is not None and std > 0 else None
        regime = classify_regime(fast[-1], slow[-1], slow[-6] if len(slow) >= 6 else None, atr)
        return IndicatorSnapshot(fast[-1], slow[-1], atr, sma, std, zscore, regime)
