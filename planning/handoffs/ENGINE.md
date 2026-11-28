# Engine implementation handoff

## Production boundary

`dobar_quant.engine.Engine(workdir, config=None, *, broker=None, inputs=None)`
implements the shared contract. `inputs` must be `RuntimeInputs` from
`dobar_quant.config`; it is a trusted composition dependency, never an HTTP or
configuration-file payload. No import or constructor creates a brokerage client,
reads credentials, connects a network, or submits an order. Default execution is
SIMULATED with SYNTHETIC data. LIVE execution is rejected.

`Engine.config` contains the validated flat policy. An existing database opened
with `config=None` restores its persisted policy. Explicit incompatible policy
fails rather than reinterpreting active account state. Database path is
`workdir/engine.sqlite`. The public methods are `command`, `dispatch`, `deliver`,
`advance`, `snapshot`, `backup`, `command_receipt`, `crash_restart`, and `close`.

The acceptance driver only converts declared fixture clock/quote/cash inputs to
RuntimeInputs and returns a real Engine. It does not evaluate risk, simulate
execution, supply expected outputs, preflight, or arm automatically.

## Durability and ownership

SQLite uses WAL and synchronous FULL. A versioned account aggregate commits
intents, reservations, outbox state, positions, persistent gates and replay
progress atomically. Separately indexed command and event receipts share those
transactions. An append-only double-entry journal stores cent-exact USD postings;
every fill and settlement reconciles with cash and inventory state. The schema
version is 1 and is defined in storage.py for coordinator review. No external
migration or dependency manifest was changed in this lane.

There are two independent OS locks: one for the canonical database workdir and
one for the paper account, independent of database path. A persistent account to
database-UUID registry prevents substituting a blank database after a writer
exits. Production registry paths are per-user Application Support on macOS and
per-user `.local/state` on Linux. Trusted tests inject temporary registries.
Registry/lock ownership and private permissions are checked; lock opens forbid
following symlinks where the OS provides O_NOFOLLOW.

`backup(destination)` uses SQLite's consistent online backup API, verifies the
copy, and refuses to overwrite an existing destination. Opening a paper backup
remains disarmed and requires reconciliation; copying a database is not arming.

## Orders and gates

Admission atomically allocates account-wide settled cash, strategy budgets,
potential gross/symbol exposure and exit shares. Pending buys increase potential
exposure; pending sells never reduce it. Whole shares, finite decimal inputs,
positive cent-tick prices, simple DAY LIMIT orders, exclusive instrument ownership,
five open positions/orders, per-session intent limits and target/order caps are
validated. A 10% target is staged through orders capped at 5%; another tranche
requires fresh source-bar evidence. Reductions bypass entry sizing caps but cannot
oversell reserved or held shares.

Before dispatch, and again at the final external-write boundary, the engine
rechecks immutable request identity, evidence expiry, latest completed-bar
watermark, session/account scope, current capital/risk limits, stop/recovery/loss
gates and paper authorization. A Stop acknowledged before that boundary prevents
the write. A request already in progress is reconciled as an external order.
Broker I/O at the final boundary is serialized with controls; its latency is
bounded by the coordinator's adapter timeout.

An authoritative definitive rejection releases the reservation and records
REJECTED. An uncertain submission or acknowledgement persistence failure retains
resources, disarms, and requires client-key lookup. No blind POST retry occurs.
Cancellation acknowledgement keeps shares/cash reserved until terminal evidence.
Unknown cancel outcomes remain in recovery. Cumulative and duplicate fills are
idempotent; old reports cannot undo executions. Confirmed overfills, oversells,
fees beyond estimates and late fills are booked, then quarantined when necessary.
A late fill conflicting with a new strategy owner records unresolved ownership
instead of silently assigning the execution to that strategy.

Reconciliation looks up all sent working orders, then checks account, positions
and complete order history. Unknown positions are distinct from an empty list.
Missing working-order evidence preserves reservations and blocks readiness.
Unowned activity and unresolved economic corrections persist across restart and
cannot be silently cleared by another empty broker read.

Hard Stop blocks all new submissions, including exits, and invalidates known
unsent work. It does not manufacture cancellation or liquidation. Explicit
cancel controls remain available with verified account binding. Fill accounting
continues under stop/loss gates. `resume_reductions_only` is separate from normal
strategy activation. `resume_normal` is simulation-only, requires current
state_version and fresh calendar/valuation/journal checks, and cannot clear loss
or recovery latches. `resume_strategies` only changes strategy pause state.

Paper startup, restart, wake, authentication/scope change and expired arm scope
are disarmed. Arming is a distinct explicit command after current read-only
preflight and is bound to account, policy hash, symbols, strategy versions,
LIMIT/DAY subset and one session/expiry. Production paper checks require LIVE
data, authoritative calendar, current Alpaca IEX quote provenance, broker clock,
eligible assets and fresh independently verified settled-cash evidence. SDK total
cash is never interpreted as proven settled cash. The SDK adapter currently cannot
provide that evidence by itself, so ordinary real-paper preflight remains blocked.

## Simulation, market data and replay

The same allocator, intent/outbox path, ledger and lifecycle implement simulation.
Orders fill only at eligible later opening events after modeled latency, with
adverse slippage, configured fees, limit checks and a shared participation budget
based only on previously available completed volume. Opening liquidity is
persistently deduplicated by instrument and timestamp as well as event receipt,
including alternate envelope IDs after restart. DAY orders expire at their
declared session close. Sales produce unavailable unsettled cash until an explicit
calendar settlement timestamp; unknown settlement dates never create settled cash.

Bar ingestion delegates to the data lane's strict validate_bar. Availability and
received time are both enforced. Duplicate intervals do not reevaluate strategies;
revisions/older observations are retained for research and do not rewrite a prior
trading decision. Deterministic strategy evaluation is imported from the data lane.
Indicators and execution have no model/network dependency.

Daily loss is adjusted for external cash flows. On session rollover, opening cash
and held quantities are captured; explicit session-opening prices for every
overnight holding establish the baseline. Until then, daily_pnl is null and
entries are blocked with OPENING_VALUATION_PENDING. A stale prior-session mark
never becomes today's opening valuation. Simulated opening events or the first
regular-session bar's open provide this evidence. Unit NAV neutralizes deposits
and withdrawals for drawdown and continues to include overnight economic losses
once current valuations are coherent. Daily 1% and drawdown 5% thresholds are
durable latches. Actual fill accounting is never suppressed by a loss latch.

Replay metadata stores dataset_id, cursor, total, running, steps_remaining,
speed_seconds, last_bar_id and source generator metadata. Internal-only
`replay_control` and `replay_checkpoint` commands have durable idempotent receipts.
Replaying data under Stop is allowed and does not clear the stop. The service
owns replay scheduling and pauses it on startup/shutdown. A simulation watchdog
observation persists Stop and pauses strategies/replay, preserving existing
latches without inventing a nonexistent external-account failure. Explicit safe
simulation controls are required to resume. Paper watchdog observations disarm
and require external reconciliation.

Snapshots include exact cash/equity, position quantities and details, pending
orders/reservations, journal, NAV/loss metrics, risk_limits, gate reasons,
readiness, strategies, replay state and observations. There is no browser endpoint
for propose, deliver, arbitrary checkpoint/config injection or paper arming.

## Verification checkpoint

Executed on Linux with the coordinator's Python 3.12 virtual environment, using
the actual production core and data-lane modules. This does not claim native M4
or external broker validation.

Command used in this isolated worktree (the package path extension only supplies
the data lane's real production modules until integration):

```bash
PYTHONPATH=/workspace/scratch/240f7cd816da/Trader_engine/src:/workspace/scratch/240f7cd816da/Trader_engine/tests/acceptance \
DQ_ACCEPTANCE_DRIVER=production_driver:create_driver \
/workspace/scratch/240f7cd816da/Trader_implementation/.venv/bin/python -c \
'import dobar_quant, pytest; dobar_quant.__path__.append("/workspace/scratch/240f7cd816da/Trader_data/src/dobar_quant"); raise SystemExit(pytest.main(["tests/acceptance/test_acceptance.py", "tests/core", "-q"]))'
```

Result: **74 passed**, comprising the **36 original unchanged acceptance cases**
and **38 additional core cases**. Extra cases cover atomic failure before intent
commit, acknowledgement-write failure, final-send Stop/expiry races, definitive
rejection, missing broker orders/positions, manual activity, late cross-strategy
fills, confirmed overfill/fee accounting, cancel timeout, independent database
and account locks across OS processes, abrupt os._exit durability, backup/hash
checks, settlement, input receipt times, repeated liquidity, provenance, cash-flow
neutral NAV, coherent session-opening baselines and safe simulation wake recovery.
Test socket operations are denied. The subprocess cases run only the new offline
code with an explicit minimal Python path, inherit no credential environment, and
exit without networking. The independent data/research reviewer reproduced and
verified fixes for late cross-strategy fills, final-send expiry, missing working
order reconciliation and opening baseline coherence.

## Material limits and follow-up review

This is a bounded single-account local MVP. The aggregate and append-only audit
grow with activity; strategy history is capped at 10,000 bars per symbol and fails
explicitly instead of silently changing indicator history. Archival/migration and
high-volume multi-account scaling are not implemented. No automated action clears
manual-activity, ownership-conflict or accounting-correction recovery latches;
operator review and a future explicit reconciliation-resolution workflow are
required. Unknown cancellation is not blindly retried. Calendar/asset/cash inputs
remain independently supplied evidence, not fabricated broker capabilities.
Native M4 install/wake and real-provider paper tests remain separate gates.
