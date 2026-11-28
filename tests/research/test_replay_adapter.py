from copy import deepcopy
import threading
import time

import pytest

from dobar_quant.data import DataError, synthetic_bars, synthetic_calendar
from dobar_quant.research import ReplayRunner, digest, run_backtest


class RecordingEngine:
    """Only verifies adapter event ordering, not production execution behavior."""
    def __init__(self, mode="SIMULATED"):
        self.mode, self.events, self.calls = mode, [], []

    def snapshot(self):
        return {"execution_mode": self.mode, "events": len(self.events)}

    def deliver(self, event):
        self.events.append(deepcopy(event))
        self.calls.append("deliver")

    def advance(self, at):
        self.calls.append(("advance", at))

    def dispatch(self):
        self.calls.append("dispatch")


def test_replay_exposes_only_known_open_fields_and_observable_volume():
    bars = synthetic_bars(count=4)
    bars[0]["available_at"] = bars[0]["received_at"] = "2026-11-23T14:41:00Z"
    bars[0]["volume"], bars[1]["volume"] = 100, 200
    engine = RecordingEngine()
    replay = ReplayRunner(engine, bars, calendar=synthetic_calendar())
    result = replay.run()
    opens = [row for row in engine.events if row["kind"] == "bar_open"]
    assert [row["prior_completed_volume"] for row in opens] == [0, 0, 0, 200]
    assert set(opens[0]) == {"kind", "symbol", "bar_id", "at", "price", "prior_completed_volume"}
    assert result["event_count"] == 8
    assert result["done"] is True
    assert engine.calls[:3] == ["deliver", ("advance", bars[0]["start"]), "dispatch"]


def test_replay_resume_uses_same_immutable_cross_symbol_timeline():
    bars = synthetic_bars(count=3) + synthetic_bars(symbol="XTWO", count=3)
    full = RecordingEngine()
    runner = ReplayRunner(full, bars)
    runner.run()
    partial = RecordingEngine()
    head = ReplayRunner(partial, bars)
    head.step(5)
    tail = ReplayRunner(partial, bars, cursor=head.cursor)
    tail.run()
    assert partial.events == full.events
    assert tail.dataset_id == runner.dataset_id
    assert tail.total == 12 and tail.event_count == 12
    assert [row["symbol"] for row in full.events[:2]] == ["XONE", "XTWO"]


def test_cancellation_deadline_and_execution_scope_fail_closed(tmp_path):
    bars = synthetic_bars(count=3)
    with pytest.raises(DataError, match="REPLAY_REQUIRES_SIMULATION"):
        ReplayRunner(RecordingEngine("BROKER_PAPER"), bars)
    with pytest.raises(DataError, match="REPLAY_REQUIRES_SIMULATION"):
        run_backtest(tmp_path, bars, config={"execution_mode": "BROKER_PAPER"}, experiment={})
    adjusted = deepcopy(bars)
    adjusted[0]["adjustment"] = "SPLIT"
    with pytest.raises(DataError, match="ADJUSTED_PRICE_NOT_EXECUTABLE"):
        ReplayRunner(RecordingEngine(), adjusted)
    canceled = threading.Event()
    canceled.set()
    runner = ReplayRunner(RecordingEngine(), bars)
    with pytest.raises(DataError, match="RESEARCH_CANCELED"):
        runner.run(cancel=canceled)
    with pytest.raises(DataError, match="RESEARCH_DEADLINE"):
        runner.run(deadline_monotonic=time.monotonic() - 1)
    assert runner.cursor == 0


def test_experiment_hash_mismatch_fails_before_engine_construction(tmp_path):
    bars = synthetic_bars(count=3)
    config = {"execution_mode": "SIMULATED"}
    fields = ("source_commit", "strategy_version", "config_hash", "dataset_hash", "calendar_version",
              "feed", "adjustment", "fill_model_version", "fee_model_version", "trial_count", "seed", "split")
    manifest = dict.fromkeys(fields, "fixture")
    manifest["config_hash"] = digest(config)
    manifest["dataset_hash"] = "altered"
    with pytest.raises(DataError, match="Dataset hash mismatch"):
        run_backtest(tmp_path, bars, config=config, experiment=manifest)
