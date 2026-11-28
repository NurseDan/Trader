# Data, deterministic strategies and bounded research handoff

Branch: `codex/data-research`, based on `70de6192e281bb9d7134924f5c261e978c1bb756`.
Scope: DQ03, DQ11 and DQ16. Owned paths are `src/dobar_quant/{data,strategies,research}/`, their corresponding test directories and this file. No broker, account, network, model download or trade was accessed. No shared manifests or Engine files were edited.

## Delivered interfaces

```python
from dobar_quant.data import (
    DataError, VersionedCalendar, synthetic_bars, synthetic_calendar,
    validate_bar, inspect_bars,
)
from dobar_quant.strategies import evaluate, analyze
from dobar_quant.research import (
    SnapshotStore, ReplayRunner, run_backtest, digest,
    chronological_split, causal_features, future_labels, TrainingScaler,
    daily_performance, split_adjust_history, dividend_total_return,
    BoundedResearchQueue, EvidenceReference,
)
```

The frozen `evaluate(strategy_id, bars, target_weight="0.10", position=None, cooldown_remaining=0)` signature matches `planning/CONTRACT.md`. It is pure, requires 100 observations for entries, uses Decimal SMA-seeded EMA20/50, simple ATR14, population standard deviation and exact specified regime/entry/exit comparisons. Exits use the actual persisted entry ATR and holding duration. Engine owns positions, confirmed-exit cooldowns, allocations, costs and persistence.

`synthetic_bars(symbol="XONE", count=160, start="2026-11-23T14:30:00Z", seed=7)` returns repeatable canonical completed five-minute bars with explicit invented provenance. Longer requests preserve the exact shorter prefix. XONE uses a trend pattern and XTWO uses a range pattern. A 180-bar two-symbol replay exercises entries, exits and filled simulated orders from both actual strategy rules without manually injecting order proposals.

`synthetic_calendar()` returns a frozen `VersionedCalendar` with explicitly listed fixture sessions, holiday gaps, an early close and separate settlement timestamps. `session_at(aware_datetime_or_iso)` returns OPEN/CLOSED/UNKNOWN plus session provenance; `next_settlement(...)` returns the explicitly supplied aware UTC time. Declared coverage is finite and outside coverage is UNKNOWN. This is labeled an invented software fixture, never exchange verification. Real historical/paper composition must inject a separately verified versioned schedule and settlement evidence. The calendar constructor does not guess weekdays or holidays.

`validate_bar` enforces complete five-minute UTC-aligned OHLCV, positive finite exact prices, positive integer volume, publication/receipt availability and source/feed/adjustment/snapshot/revision metadata. Supplying a calendar also requires session containment. `inspect_bars` rejects duplicates, missing bars, regressions, mixed symbols and calendar-session gaps, and reports WARMUP independently from INVALID. Missing metadata is permitted only when the caller explicitly chooses `require_provenance=False`; strategy evaluation assumes Engine already normalized its inputs.

## Replay and persistence

`ReplayRunner(engine, bars, calendar=None, cursor=0)` accepts only `snapshot()["execution_mode"] == "SIMULATED"`. It has `cursor`, `total`, `event_count`, `dataset_id` and `done`. `step(count=1)` counts individual input events. `run(cancel=None, deadline_monotonic=None)` returns `{snapshot,event_count,dataset_id,done}`. A completed observation is delivered at the later of publication and receipt, while bar-open events expose only opening price and the most recent completed volume observable at that time. Older late arrivals do not replace the latest completed-volume estimate. Cross-symbol ordering is deterministic; a completion at exactly the same time as an open is observed first. Replay rejects adjusted execution prices and calls the production Engine's `deliver`, `advance` and `dispatch` methods. It has no separate broker, allocator, risk policy, fill model or ledger. Service owns replay cursor checkpointing and background scheduling.

`run_backtest(workdir, bars, *, config, experiment, calendar=None, cancel=None, timeout_seconds=120)` creates the actual Engine with trusted `RuntimeInputs(calendar=..., initial_now=earliest_start)`. It requires a fresh isolated namespace and explicit SIMULATED configuration. The manifest requires source commit, strategy version, config/dataset hashes, calendar version, feed, adjustment, fill/fee model versions, positive trial count, seed and split description. It adds resolved Engine configuration, its hash, calendar hash and causal timeline hash to the experiment identity, then persists `experiment.json` and `research_result.json` without overwriting existing reports. The deadline is capped at 120 seconds and cancellation is checked between Engine turns. Configurations should explicitly state `symbols`, active strategies, data mode and desired costs. Engine defaults seed $10,000; costs remain Engine-owned.

`SnapshotStore(root).write(bars, metadata)` creates content-addressed immutable Parquet and a manifest. Required metadata includes source commit, calendar version/source and description. A correction creates a new identity. Read verifies the complete Parquet byte hash and manifest identity before parsing, then verifies canonical payload hash, projected fields and row count. Files and snapshot directories may not be symlinks. `summary(id)` registers verified in-memory data in DuckDB with external access disabled and runs a fixed aggregate query; caller strings cannot become SQL or file queries. `list(limit=100)` provides bounded verified summaries. Read-only mode bits are convenience; content hashes are the integrity contract against privileged writers.

## Research changes and reusable legacy concepts

Chronological partitioning explicitly purges the forward label horizon and embargo before train/validation boundaries. Features and future labels remain separate; feature names use bar counts rather than incorrect day units. `future_labels` fixes the legacy one-observation sample-volatility NaN defect by explicitly using population volatility, where a single forward return has zero volatility. Missing terminal horizons remain None instead of erasing the full dataset with a global `dropna`.

`TrainingScaler` preserves the legacy useful train-only fitting concept and stores its training hash. Future rows cannot change fitted statistics, and target/label columns cannot be selected as features. This does not claim the legacy scaler originally leaked data; its chronological boundary needed label-horizon purging. `daily_performance` aggregates explicit exchange-session closes before daily statistics, rather than treating every five-minute return as a trading day. Split and dividend helpers preserve explicit corporate-action provenance for research. Adjusted prices never enter replay execution.

`BoundedResearchQueue` supports only `DATASET_SUMMARY` and `STRATEGY_REVIEW`. `submit(job_type,payload,timeout_seconds=120)` returns a job ID; `status`, `cancel` and `close` manage it. Inputs are fixed schemas with 1..10,000 validated local bars, a 12 MiB input cap, up to 20 timestamped HTTPS evidence references for proposals, at most 2 workers, at most 8 pending jobs and at most 100 daily jobs (20 default). The dedicated subprocess receives an allowlisted environment with no inherited broker/model credentials. Deadline/cancel kills a running worker. Proposals are typed research-only data with zero external spend, no execution authority and no ability to change an active strategy. User strings never become code or imports. Arbitrary code execution, external models and network research are deliberately unavailable; this is fixed local code separation, not an advertised hostile-code operating-system sandbox. Service may run its own bounded isolated-Engine backtest job around ReplayRunner.

## Validation evidence

Using the root-provisioned Python environment (pytest 9.2, pyarrow 23.0.1, DuckDB 1.5.6), the targeted data/strategy/research suite passes 48 tests. The shared-Engine test imports the actual engine owner's concurrent working tree through a temporary package search-path extension; no files in that tree are modified. After integration the normal command is:

```bash
PYTHONPATH=src .venv/bin/python -m pytest -q tests/data tests/strategies tests/research
```

Before integration the exact command used was:

```bash
PYTHONPATH=src .venv/bin/python - <<'PY'
from pathlib import Path
import dobar_quant
import pytest
dobar_quant.__path__.append(str(Path('../Trader_engine/src/dobar_quant').resolve()))
raise SystemExit(pytest.main(['-q', 'tests/data', 'tests/strategies', 'tests/research']))
PY
```

Coverage includes both unchanged golden strategy cases, strict breakout/z-score thresholds, actual-entry ATR exits, warmup, cooldown, zero variance, future-prefix invariance, bad OHLCV/provenance, explicit DST/holiday/early-close/settlement evidence, immutable calendar state, snapshot corruption before parsing/query, correction identities, SQL-text inertness, purging, one-bar labels, train-only preprocessing, exact replay event causality, cursor resume, cancellation/deadlines, credential stripping and bounded worker queues. The actual Engine integration replays 720 causal events, verifies fills from both strategies, fees through the shared ledger, balanced journal entries, no paper arm and reproducible persisted experiment identities. The engine owner independently reported all 36 unchanged acceptance cases passing with these actual strategy/data modules.

## Integration and remaining limits

- Root must merge Engine and this lane before running the ordinary complete suite. The public Engine and RuntimeInputs imports have been coordinated directly with the Engine owner.
- Core data/strategies use only the standard library. Optional snapshot storage needs root-managed locked pyarrow and DuckDB extras. No exchange-calendar package is required because session/settlement evidence is injected explicitly.
- The fixture calendar is finite, the synthetic symbols are invented, and demonstration outcomes are not market performance claims. No real data entitlement or official exchange schedule was exercised.
- Replay counts input events; service/UI must not label this counter as completed bars. Service owns durable checkpoints, playback scheduling and process-level single-writer coordination.
- Deadline cancellation is bounded between Engine turns; a stalled trusted filesystem operation is not preempted by the Python helper. Fixed research subprocesses can be killed independently.
- External ML/news/social collection remains disabled. Existing historical legacy modules are not imported by this lane. Root owns their quarantine and dependency cleanup.
- No Mac execution, credential acquisition, broker SDK connection, hosted paper order or live trade occurred. Target Mac verification and any later explicitly authorized hosted paper exercise remain separate gates.
