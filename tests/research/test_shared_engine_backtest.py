from decimal import Decimal
import json

import pytest

from dobar_quant.data import DataError, synthetic_bars, synthetic_calendar
from dobar_quant.research import digest, run_backtest


def test_actual_engine_backtest_exercises_both_strategies_and_books_costs(tmp_path):
    """Integration with production Engine, never a research-specific fill model."""
    bars = synthetic_bars(count=180) + synthetic_bars("XTWO", count=180)
    calendar = synthetic_calendar()
    config = {"execution_mode": "SIMULATED", "data_mode": "SYNTHETIC", "symbols": ["XONE", "XTWO"]}
    manifest = {
        "source_commit": "integration-test-source", "strategy_version": ["trend_breakout_v1", "filtered_mean_reversion_v1"],
        "config_hash": digest(config), "dataset_hash": digest(bars), "calendar_version": calendar.version,
        "feed": "SYNTHETIC", "adjustment": "RAW", "fill_model_version": "causal-open-v1",
        "fee_model_version": "fee-bps-v1", "trial_count": 1, "seed": 7,
        "split": "demonstration-replay-no-training",
    }
    report = run_backtest(tmp_path, bars, config=config, experiment=manifest, calendar=calendar)
    snapshot = report["snapshot"]
    assert report["done"] is True and report["event_count"] == 720
    assert snapshot["execution_mode"] == "SIMULATED"
    assert snapshot["paper_dispatch_armed"] is False
    filled = [order for order in snapshot["orders"] if order["filled_qty"]]
    assert {order["strategy_id"] for order in filled} == {"trend_breakout_v1", "filtered_mean_reversion_v1"}
    assert sum(Decimal(order["filled_fee"]) for order in filled) > 0
    for entry in snapshot["journal"]:
        assert sum(Decimal(posting["amount"]) for posting in entry["postings"]) == 0
    assert any(posting["account"] == "fees" and Decimal(posting["amount"]) > 0
               for entry in snapshot["journal"] for posting in entry["postings"])
    persisted = json.loads((tmp_path / "research_result.json").read_text())
    assert persisted == report
    resolved = json.loads((tmp_path / "experiment.json").read_text())
    assert report["experiment_id"] == digest(resolved)
    assert resolved["resolved_config"]["slippage_bps"] == "5"
    assert resolved["resolved_config"]["fee_bps"] == "1"
    assert resolved["resolved_config_hash"] == digest(resolved["resolved_config"])
    with pytest.raises(DataError, match="RESEARCH_NAMESPACE_EXISTS"):
        run_backtest(tmp_path, bars, config=config, experiment=manifest, calendar=calendar)
