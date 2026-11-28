from copy import deepcopy
from decimal import Decimal

import pytest

from dobar_quant.data import DataError, synthetic_bars
from dobar_quant.research import (
    TrainingScaler, causal_features, chronological_split, daily_performance,
    dividend_total_return, future_labels, split_adjust_history,
)


def test_chronological_horizon_purging_and_embargo():
    bars = synthetic_bars(count=180)
    split = chronological_split(bars, label_horizon_bars=3, embargo_bars=2)
    assert split.train == tuple(range(103))
    assert split.validation == tuple(range(108, 139))
    assert split.test == tuple(range(144, 180))
    assert split.purged == tuple(range(103, 108)) + tuple(range(139, 144))
    assert max(split.train) + 3 < min(split.validation)
    assert max(split.validation) + 3 < min(split.test)
    with pytest.raises(DataError, match="INVALID_SPLIT"):
        chronological_split(bars[::-1])


def test_one_bar_volatility_labels_do_not_erase_training_rows():
    bars = synthetic_bars(count=110)
    labels = future_labels(bars)
    assert len(labels) == len(bars)
    assert all(Decimal(row["target_volatility_1bars"]) == 0 for row in labels[:-1])
    assert sum(row["target_return_10bars"] is not None for row in labels) == 100
    assert labels[-1]["target_volatility_1bars"] is None
    assert labels[0]["label_end_at_10bars"] == bars[10]["received_at"]
    assert not any(key.startswith("target_") for key in causal_features(bars)[-1])


def test_future_rows_cannot_change_fitted_scaler_or_past_features():
    bars = synthetic_bars(count=110)
    past = causal_features(bars[:105])
    changed = deepcopy(bars)
    for row in changed[105:]:
        row.update(open="900", high="1000", low="800", close="950")
    assert causal_features(changed)[:105] == past
    rows = [{"x": str(i), "label_next_return": "999"} for i in range(10)]
    fitted = TrainingScaler.fit(rows, training_indices=range(6), columns=["x"])
    changed_rows = deepcopy(rows)
    for row in changed_rows[6:]:
        row["x"] = "99999999"
    assert TrainingScaler.fit(changed_rows, training_indices=range(6), columns=["x"]) == fitted
    assert fitted.means == (Decimal("2.5"),)
    assert fitted.transform(rows)[0] == fitted.transform(changed_rows)[0]
    with pytest.raises(DataError, match="INVALID_FEATURES"):
        TrainingScaler.fit(rows, training_indices=range(6), columns=["label_next_return"])
    with pytest.raises(DataError, match="ZERO_VARIANCE"):
        TrainingScaler.fit([{"x": "1"}] * 3, training_indices=range(3), columns=["x"])


def test_daily_statistics_use_explicit_session_closes():
    points = [
        {"at": "2026-11-23T15:00:00Z", "session_id": "A", "nav": "100"},
        {"at": "2026-11-23T20:55:00Z", "session_id": "A", "nav": "101"},
        {"at": "2026-11-24T20:55:00Z", "session_id": "B", "nav": "102"},
        {"at": "2026-11-25T20:55:00Z", "session_id": "C", "nav": "101"},
    ]
    result = daily_performance(points)
    assert result["sessions"] == 3
    assert len(result["returns"]) == 2
    assert result["annualization_sessions"] == 252
    assert Decimal(result["returns"][0]) == Decimal(1) / 101
    assert result["frequency"] == "EXCHANGE_SESSION_CLOSE"


def test_explicit_split_adjustment_preserves_economics_and_provenance():
    raw = synthetic_bars(count=3)
    before = deepcopy(raw)
    adjusted = split_adjust_history(raw, ratio="2", effective_at=raw[-1]["end"],
                                    available_at=raw[-1]["available_at"],
                                    as_of=raw[-1]["available_at"], source="fixture-corporate-action-1")
    assert raw == before
    assert Decimal(adjusted[0]["close"]) * adjusted[0]["volume"] == Decimal(raw[0]["close"]) * raw[0]["volume"]
    assert adjusted[0]["adjustment"] == "SPLIT"
    assert adjusted[0]["snapshot_id"] != raw[0]["snapshot_id"]
    assert dividend_total_return("100", "99", "1") == "0"
    with pytest.raises(DataError, match="ACTION_NOT_AVAILABLE"):
        split_adjust_history(raw, ratio="2", effective_at=raw[-1]["end"],
                             available_at=raw[-1]["available_at"], as_of=raw[0]["available_at"], source="fixture")
