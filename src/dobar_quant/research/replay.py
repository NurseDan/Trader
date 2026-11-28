"""Replay is an input adapter around the production Engine, never another OMS."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import os
import time
from typing import Any, Mapping, Sequence

from dobar_quant.data import DataError, VersionedCalendar, utc, validate_bar
from .snapshots import canonical_json, digest


class ReplayRunner:
    """Deterministic timeline; step counts individual input events, not bars."""
    def __init__(self, engine: Any, bars: Sequence[Mapping[str, Any]],
                 calendar: VersionedCalendar | None = None, cursor: int = 0):
        if not 0 < len(bars) <= 100000:
            raise DataError("DATASET_SIZE", "Replay requires 1..100000 bars")
        if engine.snapshot().get("execution_mode") != "SIMULATED":
            raise DataError("REPLAY_REQUIRES_SIMULATION", "Replay never sends historical decisions to a broker")
        clean = [validate_bar(bar, calendar=calendar, require_provenance=True) for bar in bars]
        if any(bar["adjustment"] != "RAW" for bar in clean):
            raise DataError("ADJUSTED_PRICE_NOT_EXECUTABLE", "Research-adjusted prices cannot be execution prices")
        clean.sort(key=lambda bar: (utc(bar["start"]), bar["symbol"], bar["bar_id"]))
        seen, per_symbol_end = set(), {}
        timeline = []
        for bar in clean:
            key = (bar["symbol"], bar["start"])
            if key in seen:
                raise DataError("DUPLICATE_BAR", "Replay requires one immutable revision per bar")
            seen.add(key)
            if bar["symbol"] in per_symbol_end and utc(bar["start"]) < per_symbol_end[bar["symbol"]]:
                raise DataError("TIMESTAMP_REGRESSION", "Overlapping bars")
            per_symbol_end[bar["symbol"]] = utc(bar["end"])
            timeline.append((utc(bar["start"]), 1, bar["symbol"], bar["bar_id"],
                             {"kind": "bar_open", "symbol": bar["symbol"], "bar_id": bar["bar_id"],
                              "at": bar["start"], "price": bar["open"]}))
            # received_at can lag publication; make observable only after both.
            observed = max(utc(bar["available_at"]), utc(bar["received_at"]))
            timeline.append((observed, 0, bar["symbol"], bar["bar_id"], deepcopy(bar)))
        timeline.sort(key=lambda item: item[:4])
        volumes, events = {}, []
        for at, _, symbol, _, event in timeline:
            if event["kind"] == "bar_open":
                event["prior_completed_volume"] = volumes.get(symbol, (None, 0))[1]
            else:
                end = utc(event["end"])
                if symbol not in volumes or end > volumes[symbol][0]:
                    volumes[symbol] = (end, event["volume"])
            events.append((at, event))
        self.engine, self.events = engine, tuple(events)
        self.dataset_id = digest({"bars": clean, "calendar": calendar.snapshot_hash if calendar else None,
                                  "timeline_version": "causal-replay-v1"})
        if isinstance(cursor, bool) or not isinstance(cursor, int) or not 0 <= cursor <= len(events):
            raise DataError("INVALID_CURSOR", "Replay cursor outside immutable timeline")
        self.cursor = cursor

    @property
    def total(self) -> int:
        return len(self.events)

    @property
    def event_count(self) -> int:
        return self.cursor

    @property
    def done(self) -> bool:
        return self.cursor >= self.total

    def step(self, count: int = 1) -> dict[str, Any]:
        if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 10000:
            raise DataError("INVALID_STEP", "Step count must be 1..10000 events")
        for _ in range(count):
            if self.done:
                break
            at, event = self.events[self.cursor]
            self.engine.deliver(deepcopy(event))
            self.engine.advance(at.isoformat().replace("+00:00", "Z"))
            self.engine.dispatch()
            self.cursor += 1
        return self.engine.snapshot()

    def run(self, cancel=None, deadline_monotonic: float | None = None) -> dict[str, Any]:
        while not self.done:
            if cancel is not None and cancel.is_set():
                raise DataError("RESEARCH_CANCELED", "Replay canceled between engine turns")
            if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
                raise DataError("RESEARCH_DEADLINE", "Replay deadline exceeded")
            self.step()
        return {"snapshot": self.engine.snapshot(), "event_count": self.cursor,
                "dataset_id": self.dataset_id, "done": self.done}


def run_backtest(workdir: str | Path, bars: Sequence[Mapping[str, Any]], *,
                 config: Mapping[str, Any], experiment: Mapping[str, Any],
                 calendar: VersionedCalendar | None = None, cancel=None,
                 timeout_seconds: float = 120) -> dict[str, Any]:
    """Create only the actual simulated Engine. Costs go through its ledger."""
    if config.get("execution_mode") != "SIMULATED":
        raise DataError("REPLAY_REQUIRES_SIMULATION", "Backtests require explicit SIMULATED mode")
    if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)) or not 0 < timeout_seconds <= 120:
        raise DataError("INVALID_RESEARCH_DEADLINE", "Backtest deadline must be >0 and <=120 seconds")
    required = ("source_commit", "strategy_version", "config_hash", "dataset_hash",
                "calendar_version", "feed", "adjustment", "fill_model_version",
                "fee_model_version", "trial_count", "seed", "split")
    if any(key not in experiment for key in required):
        raise DataError("EXPERIMENT_PROVENANCE", "Experiment manifest is incomplete")
    if experiment["config_hash"] != digest(dict(config)):
        raise DataError("EXPERIMENT_PROVENANCE", "Config hash mismatch")
    if experiment["dataset_hash"] != digest(list(bars)):
        raise DataError("EXPERIMENT_PROVENANCE", "Dataset hash mismatch")
    if calendar is not None and experiment["calendar_version"] != calendar.version:
        raise DataError("EXPERIMENT_PROVENANCE", "Calendar version mismatch")
    if isinstance(experiment["trial_count"], bool) or not isinstance(experiment["trial_count"], int) or experiment["trial_count"] < 1:
        raise DataError("EXPERIMENT_PROVENANCE", "Positive disclosed trial count required")
    if isinstance(experiment["seed"], bool) or not isinstance(experiment["seed"], int):
        raise DataError("EXPERIMENT_PROVENANCE", "Integer seed required")
    if not bars:
        raise DataError("DATASET_SIZE", "Backtest requires observations")
    namespace = Path(workdir)
    if namespace.exists() and any(namespace.iterdir()):
        raise DataError("RESEARCH_NAMESPACE_EXISTS", "Backtest requires a fresh isolated namespace")
    deadline = time.monotonic() + timeout_seconds
    from dobar_quant.engine import Engine
    from dobar_quant.config import RuntimeInputs
    # Engine owns costs, strategy parameters, order admission, execution and ledger.
    inputs = RuntimeInputs(calendar=calendar, initial_now=min(utc(bar["start"]) for bar in bars).isoformat())
    engine = Engine(namespace, config=dict(config), inputs=inputs)
    try:
        runner = ReplayRunner(engine, bars, calendar=calendar)
        resolved_manifest = {**deepcopy(dict(experiment)), "resolved_config": deepcopy(engine.config),
                             "resolved_config_hash": digest(engine.config),
                             "calendar_hash": calendar.snapshot_hash if calendar else None,
                             "timeline_dataset_id": runner.dataset_id}
        result = runner.run(cancel=cancel, deadline_monotonic=deadline)
        report = {**result, "experiment_id": digest(resolved_manifest), "manifest": resolved_manifest,
                  "execution_scope": "LOCAL_SIMULATOR"}
        for filename, value in (("experiment.json", resolved_manifest), ("research_result.json", report)):
            with (namespace / filename).open("xb") as stream:
                stream.write(canonical_json(value) + b"\n")
                stream.flush()
                os.fsync(stream.fileno())
            (namespace / filename).chmod(0o444)
        return report
    finally:
        engine.close()
