"""Chronological, purged research inputs with train-only preprocessing."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Mapping, Sequence

from dobar_quant.data import DataError, inspect_bars, utc
from dobar_quant.strategies import analyze
from .snapshots import digest


@dataclass(frozen=True)
class ChronologicalSplit:
    train: tuple[int, ...]
    validation: tuple[int, ...]
    test: tuple[int, ...]
    purged: tuple[int, ...]
    label_horizon_bars: int
    embargo_bars: int

    def as_dict(self) -> dict[str, Any]:
        return {key: list(value) if isinstance(value, tuple) else value for key, value in self.__dict__.items()}


def chronological_split(bars: Sequence[Mapping[str, Any]], *, train_fraction="0.60",
                        validation_fraction="0.20", label_horizon_bars: int = 1,
                        embargo_bars: int = 0) -> ChronologicalSplit:
    if isinstance(label_horizon_bars, bool) or not isinstance(label_horizon_bars, int) or label_horizon_bars < 0:
        raise DataError("INVALID_HORIZON", "Nonnegative integer horizon required")
    if isinstance(embargo_bars, bool) or not isinstance(embargo_bars, int) or embargo_bars < 0:
        raise DataError("INVALID_EMBARGO", "Nonnegative integer embargo required")
    train, validation = Decimal(train_fraction), Decimal(validation_fraction)
    if not train.is_finite() or not validation.is_finite() or not 0 < train < 1 or not 0 < validation < 1 or train + validation >= 1:
        raise DataError("INVALID_SPLIT", "Positive train/validation/test fractions required")
    times = [utc(bar["available_at"]) for bar in bars]
    if any(a >= b for a, b in zip(times, times[1:])):
        raise DataError("INVALID_SPLIT", "Split requires one symbol's strictly chronological observations")
    if len({bar["symbol"] for bar in bars}) != 1:
        raise DataError("INVALID_SPLIT", "Split a single-symbol causal series")
    n, cut1, cut2 = len(bars), int(len(bars) * train), int(len(bars) * (train + validation))
    gap = label_horizon_bars + embargo_bars
    training = tuple(range(max(0, cut1 - gap)))
    validating = tuple(range(cut1, max(cut1, cut2 - gap)))
    testing = tuple(range(cut2, n))
    if not training or not validating or not testing:
        raise DataError("INVALID_SPLIT", "Insufficient data after horizon purging")
    kept = set(training + validating + testing)
    return ChronologicalSplit(training, validating, testing, tuple(i for i in range(n) if i not in kept), label_horizon_bars, embargo_bars)


def causal_features(bars: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Features and labels are never combined in one training frame."""
    features = []
    for i, bar in enumerate(bars):
        observation = analyze(bars[:i + 1])
        features.append({"bar_id": bar["bar_id"], "available_at": bar["available_at"],
                         "state": observation["state"], "ema20": observation.get("ema20"),
                         "ema50": observation.get("ema50"), "atr14": observation.get("atr14"),
                         "sma20": observation.get("sma20"), "std20": observation.get("std20")})
    return features


def future_labels(bars: Sequence[Mapping[str, Any]], *, horizons: Sequence[int] = (1, 5, 10)) -> list[dict[str, Any]]:
    """Separate supervised targets with horizons in bars, never live features.

    Population volatility of one forward return is zero, not NaN. Missing
    terminal horizons stay None; no dataset-wide dropna removes valid rows.
    """
    values = tuple(horizons)
    if not values or len(set(values)) != len(values) or any(isinstance(h, bool) or not isinstance(h, int) or not 1 <= h <= 10000 for h in values):
        raise DataError("INVALID_HORIZON", "Unique positive integer bar horizons required")
    if inspect_bars(bars, require_provenance=False).state == "INVALID":
        raise DataError("INVALID_LABEL_DATA", "Targets require a valid single-symbol chronological series")
    closes, labels = [Decimal(bar["close"]) for bar in bars], []
    for i, bar in enumerate(bars):
        result = {"bar_id": bar["bar_id"]}
        for horizon in values:
            prefix = f"{horizon}bars"
            if i + horizon >= len(closes):
                result.update({f"target_return_{prefix}": None, f"target_volatility_{prefix}": None,
                               f"label_end_at_{prefix}": None})
                continue
            returns = [(closes[j] - closes[j - 1]) / closes[j - 1] for j in range(i + 1, i + horizon + 1)]
            mean = sum(returns) / horizon
            volatility = (sum((r - mean) ** 2 for r in returns) / horizon).sqrt()
            observed_at = max(stamp for row in bars[i:i + horizon + 1]
                              for stamp in (utc(row["available_at"]), utc(row.get("received_at", row["available_at"]))))
            result.update({f"target_return_{prefix}": str((closes[i + horizon] - closes[i]) / closes[i]),
                           f"target_volatility_{prefix}": str(volatility),
                           f"label_end_at_{prefix}": observed_at.isoformat().replace("+00:00", "Z")})
        labels.append(result)
    return labels


@dataclass(frozen=True)
class TrainingScaler:
    columns: tuple[str, ...]
    means: tuple[Decimal, ...]
    scales: tuple[Decimal, ...]
    training_hash: str

    @classmethod
    def fit(cls, rows: Sequence[Mapping[str, Any]], *, training_indices: Sequence[int],
            columns: Sequence[str]) -> "TrainingScaler":
        names, indices = tuple(columns), tuple(training_indices)
        if not names or not indices or len(set(indices)) != len(indices) or any(name.startswith("target_") or name.startswith("label_") for name in names):
            raise DataError("INVALID_FEATURES", "Only explicit non-label features and training rows are allowed")
        if any(isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < len(rows) for i in indices):
            raise DataError("INVALID_TRAINING_ROWS", "Training indices are out of range")
        selected, means, scales = [rows[i] for i in indices], [], []
        for name in names:
            try:
                values = [Decimal(row[name]) for row in selected]
                if any(not value.is_finite() for value in values):
                    raise ValueError("nonfinite feature")
            except (TypeError, KeyError, ValueError, ArithmeticError) as exc:
                raise DataError("INVALID_FEATURES", "Training features must be complete finite decimals") from exc
            mean = sum(values) / len(values)
            scale = (sum((value - mean) ** 2 for value in values) / len(values)).sqrt()
            if scale == 0:
                raise DataError("ZERO_VARIANCE", "Constant feature cannot be standardized")
            means.append(mean)
            scales.append(scale)
        return cls(names, tuple(means), tuple(scales), digest({"indices": indices, "rows": selected, "columns": names}))

    def transform(self, rows: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
        transformed = []
        for row in rows:
            result = {}
            for name, mean, scale in zip(self.columns, self.means, self.scales):
                try:
                    value = Decimal(row[name])
                    if not value.is_finite():
                        raise ValueError("nonfinite")
                except (TypeError, KeyError, ValueError, ArithmeticError) as exc:
                    raise DataError("INVALID_FEATURES", "Transform requires finite known features") from exc
                result[name] = str((value - mean) / scale)
            transformed.append(result)
        return transformed


def daily_performance(equity_observations: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Aggregate declared exchange sessions before annualized daily statistics.

    Input nav is unitized by the Engine so deposits are not interpreted as return.
    No five-minute count is treated as a count of trading days.
    """
    closes = {}
    last_time = None
    for point in equity_observations:
        at, nav = utc(point["at"]), Decimal(point["nav"])
        if last_time is not None and at < last_time or not nav.is_finite() or nav <= 0:
            raise DataError("INVALID_PERFORMANCE", "Positive chronological unitized NAV required")
        if not point.get("session_id"):
            raise DataError("UNKNOWN_SESSION", "Performance requires explicit session labels")
        closes[point["session_id"]] = nav
        last_time = at
    values = list(closes.values())
    returns = [(right - left) / left for left, right in zip(values, values[1:])]
    sharpe = None
    if len(returns) >= 2:
        mean = sum(returns) / len(returns)
        variance = sum((r - mean) ** 2 for r in returns) / len(returns)
        if variance > 0:
            sharpe = str(mean / variance.sqrt() * Decimal(252).sqrt())
    return {"frequency": "EXCHANGE_SESSION_CLOSE", "annualization_sessions": 252,
            "sessions": len(values), "returns": [str(value) for value in returns],
            "sharpe_zero_risk_free": sharpe, "insufficient_history": len(returns) < 2}
