# Implementation contract 1.0

Root integration branch: codex/paper-mvp-m4, from ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0.
The implementation may use smaller Python modules rather than empty architectural folders.
Public production boundary: dobar_quant.engine.Engine(workdir: Path, config=None,
*, broker=None, inputs=None). command(name, payload), dispatch(), deliver(event),
advance(aware_iso), snapshot(durable=False), crash_restart(), close() match the
supplied acceptance protocol. snapshot has the specified canonical keys, plus
state_version, now, journal, health, strategies and research metadata as appropriate.
Use trusted injected input dependencies for fixture clock/calendar/quotes; production
starts with unknown external readiness. No HTTP endpoint can inject broker events,
fixture prices, arbitrary configuration, direct-sized propose, or arm state.

Strategy interface owned by data specialist:
from dobar_quant.strategies import evaluate
result = evaluate(strategy_id, bars, target_weight="0.10", position=None,
                  cooldown_remaining=0)
Bars are chronological completed canonical dictionaries. result is None or a dict
with strategy_id, symbol, source_bar_id, target_weight decimal string, reason,
and optional entry_atr string. position may contain qty, average_price, entry_atr,
bars_held. Exact rules in specification; no I/O. Engine owns histories and persistence.

Data/research interface owned by data specialist:
from dobar_quant.data import synthetic_bars
synthetic_bars(symbol="XONE", count=160, start="2026-11-23T14:30:00Z", seed=7)
returns canonical synthetic completed bars. Replay feeds the same Engine, not another
risk or execution implementation. Put immutable snapshot functions under research.

Broker interface owned by coordinator:
submit(request), lookup_by_client_order_id(client_id), list_orders(), get_account(),
get_positions(), cancel(order_id) match normalized acceptance FakeBroker.
Actual paper constructor cannot auto-connect. Paper SDK transport will enforce exact
host and no redirects. No external transport in default app; broker object injected
only by trusted composition. Engine owns admission, authorization and dispatch gates.
Use domain exceptions (ValueError subclasses with code) for validation; propagate
unknown writes to engine reconciliation. Normalized events separate from SDK wire data.

Local service contract owned by web/service specialist:
GET /api/health, /api/snapshot; POST /api/commands with {name,payload},
GET /api/events or polling snapshots. All mutation requires per-process token
plus strict Host/Origin. Command allowlist: simulation replay start/pause/step,
pause_strategies, resume_strategies, stop_new_orders, resume_reductions_only,
cancel_order, cancel_open_orders, close_positions. No public propose/deliver endpoint.
Replay controls handled service-side, no browser-owned progress. Service may add
read-only research/backtest routes with bounded jobs; no arbitrary code or external model.
CLI: python -m dobar_quant doctor / demo / serve / replay / backup, offline by default.
Serve binds 127.0.0.1 only; frontend can proxy /api to loopback backend. Frontend
shows real snapshots; fixture-only fallback must be prominently marked, not automatic.

Root owns pyproject, uv.lock, requirements, package manifests/locks, migrations,
root instructions, legacy quarantine and final integration. Agents may propose
needed deps/schema in handoff. Initial API schema can extend with additive fields.
Changes to shared method signatures must be coordinated before integration.

Validation: original 36 acceptance cases unchanged, thin production test driver,
additional critical invariants/faults, SDK-model fake transport tests, API tests,
frontend build/browser tests. No test bypass or fake success. Mac validation remains
blocked while the only registered Mac is offline; all unblocked work continues.
