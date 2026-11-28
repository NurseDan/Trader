# Repository-specific implementation specification

> Historical review and implementation specification, recorded November 27, 2026.
> The user subsequently authorized implementation. Current behavior and test evidence
> are in the repository README, MIGRATION.md and ../verification/IMPLEMENTATION.md.
> Review-time statements about proposed work or unrun tests describe the original baseline.

This is a proposed implementation contract for the next Codex session. It has
not been installed in Trader. Preserve the existing source as reviewable history
and migrate module by module behind a new safe composition root.

## 1. Module plan

| Target path | Responsibility | Existing source to examine |
| --- | --- | --- |
| `src/dobar_quant/domain/` | Validated types, money, IDs, events, errors | New; coordinator-owned contracts |
| `src/dobar_quant/config/` | Pure mode/profile parsing, no import-time I/O | `src/utils/config.py` |
| `src/dobar_quant/data/` | Synthetic/replay/feed adapters, quality, calendar | `src/data/data_manager.py`, Alpaca bar methods |
| `src/dobar_quant/strategies/` | Indicators, regimes, deterministic targets | Indicator ideas from `src/ml/feature_engineering.py` |
| `src/dobar_quant/portfolio/` | Shared net target, ownership, attribution | New; no independent account per strategy |
| `src/dobar_quant/risk/` | Admission, reservations, persistent latches | Review `src/risk/risk_manager.py`, do not copy approval logic |
| `src/dobar_quant/oms/` | Intent/outbox, state reducer, reconciliation | Replace `src/trading/live_trader.py` workflow |
| `src/dobar_quant/ledger/` | Exact journal, balances and performance | SQLAlchemy patterns from `src/data/database.py` |
| `src/dobar_quant/brokers/` | Simulator and guarded Alpaca paper adapter | Refactor existing `src/alpaca/client.py` |
| `src/dobar_quant/research/` | Bounded evidence/experiment jobs | News/social/sentiment/ML as optional inputs |
| `apps/api/` | Local FastAPI composition, commands and snapshots | New; FastAPI is only a dependency today |
| `apps/web/` | React/TypeScript interface | New |
| `migrations/` | Coordinator-owned versioned schema | New; do not mutate old trade DB in place |
| `tests/acceptance/` | Production adapter for the supplied acceptance kit | New |

This layout adapts the original monorepo proposal to Trader's existing Python
`src/` tree. Module ownership and contracts matter more than moving unchanged
files. Keep the old modules excluded from the default composition. During the
first safety task, make every legacy execution entrypoint refuse external
mutations so it cannot bypass the new boundary.

## Authority flow

```mermaid
flowchart TD
    D["Synthetic or approved market data"] --> B["Completed five-minute bars"]
    B --> T["Trend strategy"]
    B --> M["Mean reversion strategy"]
    T --> A["Shared target allocator"]
    M --> A
    A --> R["Risk and resource reservations"]
    R --> O["Durable order manager"]
    O --> S["Internal simulator"]
    O --> P["Guarded Alpaca paper adapter"]
    S --> L["Fill events and exact ledger"]
    P --> L
    L --> R
    U["Local dashboard controls"] --> O
```

Runtime research jobs propose evidence and candidate strategy versions outside
this execution path. They receive no direct connection to broker writes.

## 2. Shared contracts

Persist all money as exact decimal or integer minor units with an explicit
currency/scale. The API uses canonical decimal strings. Whole-share quantities
are positive integers; filled totals may be zero. Never accept bool as an
integer quantity, NaN, infinity, zero/negative prices or unknown side values.
Analytical indicator arrays may use floats with tested tolerances.

| Contract | Required information |
| --- | --- |
| Instrument | Stable ID, symbol, asset class, exchange timezone, active/tradable state, quantity increment, valid price increments, currency |
| Bar | Instrument, UTC start/end, available_at, received_at, OHLCV, source/feed, adjustment mode, snapshot/revision IDs, quality |
| TargetProposal | Strategy and immutable version, instrument, target weight, decision/expiry timestamps, input watermark, reason, correlation ID |
| RiskDecision | Allow/reject, reason codes, policy version, state version, projected worst-case exposure, cash/share reservation |
| OrderIntent | Unique logical ID and client order ID, mode, account reference, side/qty/type/price, immutable request hash, target/risk references |
| BrokerOrder | Broker and client IDs, status, requested/filled/remaining qty, actual average fill price, provider and receipt timestamps |
| Fill | Unique execution/event identity, order ID, quantity, actual price, fees, provider time, correction relationship |
| JournalEntry | Immutable event ID, balanced postings, currency, account/mode, source references, correction link |
| ControlCommand | Unique command ID, actor/session, expected state version, action and scoped target |
| HealthSnapshot | Data age, account/order reconciliation age, calendar/clock status, storage state, active gate reasons |

Error classes distinguish invalid input, not found, auth/permission failure,
transport failure, stale data, unknown submission, unsupported capability and
storage failure. An empty result means a successful authoritative empty result.

Capability evidence has DOCUMENTED, TARGET_VERIFIED, UNVERIFIED and
UNSUPPORTED_BY_MVP states. Preserve provider capability separately from local
scope. Nothing in this review establishes TARGET_VERIFIED on the Mac.

## 3. Atomic order lifecycle and accounting

One engine command queue and database writer per account/mode. Use an exclusive
database lock plus a shared local account-ownership lock keyed by broker account
and execution mode, independent of the database path. Two processes using
different databases must not both control the same paper account. A persisted
binding registry identifies that account's authoritative database; changes
require explicit reconciliation. Use SQLite WAL with durable commit settings
verified by crash tests. UI and research processes never write trading tables
directly.

For a new target delta, in one database transaction:

1. Deduplicate the logical target and check current state/version.
2. Validate instrument, session, fresh executable data, loss/health gates and
   worst-case filled plus pending exposure.
3. Reserve cash for buys or available shares for sells, including a conservative
   fee/price bound. Unresolved buys count fully; pending sells do not offset them.
4. Insert intent, risk evidence, stable client key, canonical request hash and
   outbox operation. Commit before any broker call.

Only the dispatcher reads committed outbox records. It rechecks dispatch gates,
expiry, account binding and readiness immediately before transmitting. An old
queued entry is not automatically sent when the operator resumes. Recompute a
fresh target and reservation when its evidence expires.

Intent states include PREPARED, DISPATCHING, SUBMISSION_UNKNOWN, ACKNOWLEDGED,
PARTIALLY_FILLED, CANCEL_PENDING, FILLED, CANCELED, REJECTED and EXPIRED.
Broker status and operation status are separate. Preserve unknown broker states
as unknown. Terminal status never discards later verified execution evidence.

A lost response after submission becomes SUBMISSION_UNKNOWN, with its cash or
shares still reserved. Reconcile the original client ID through the supported
lookup and order/activity history. A temporarily missing lookup is not proof
of no order. No blind POST retries or fresh IDs for the same intent. If the
outcome cannot be established, retain the reservation and quarantine exposure.
The goal is idempotent local processing and recovery, not a claim of exactly-once
network delivery.

In one event transaction, deduplicate fill identity, compare cumulative totals,
post actual execution/fee journal entries, update positions and remaining
reservation, append lifecycle evidence and update checkpoints. A duplicate event
has zero financial effect. Out-of-order statuses cannot reduce cumulative fills.
An inconsistent correction must enter explicit reconciliation, not disappear.

Cancel acceptance becomes CANCEL_PENDING. Keep remaining resources until final
status and fills reconcile. A late fill can create a position despite cancel.
Replacements are disabled initially unless atomic semantics are implemented and
tested; cancel-and-new requires confirmed cancellation, fresh risk and new
logical intent. No hidden replacement by changing the original request hash.

Use separate settled cash, unsettled receivables, reserved cash, holdings and
reserved shares. With no margin use, buying power is not a license to spend
unsettled proceeds. A broker paper account may model margin; enforce this app's
cash policy independently, and block if required settled-funds state is unknown.
Simulation may model T+1 using a versioned exchange settlement calendar. Do not
substitute next calendar midnight. Real paper broker balance and a hypothetical
research fee overlay must remain separate records.

Daily loss uses current equity minus session-opening equity minus net external
cash flow, relative to session-opening equity. Drawdown uses unitized NAV from
its persisted high-water mark. Deposits create units; they do not become profit
or reset a loss latch. Define zero/negative NAV and first-session initialization
explicitly. Latches persist across restart/session changes; a reset is an
explicit audited operation, absent from the initial UI.

## 4. Five-minute data and scheduling

Bars are half-open [start,end). A bar is eligible only after `available_at` and
its completed end time. A 09:35 Eastern close cannot be consumed at 09:30.
Deduplicate by instrument, interval, source and revision. Late corrections create
new research snapshots; they do not retroactively generate paper entries.

Use exchange timezone/calendar for sessions, aware UTC for storage,
America/Chicago for display, and a monotonic clock for local watchdogs. Inject
clock/calendar in tests. Handle holidays, early closes and daylight-saving
changes explicitly. Do not derive sessions from weekdays or the Mac's timezone.

Data quality and quote freshness checks run before admission. No automatic
Yahoo fallback, missing-bar interpolation or stale quote midpoint treated as an
executable price. Pin feed provenance. IEX is a single-exchange feed; strategies
that require consolidated quotes must remain unavailable without that data.

Use one shared ingestion service with internal fanout. Strategy decisions run
once per new completed five-minute watermark. Fill processing, reconciliation,
stop controls and health monitoring run independently and never wait for the
next bar or model response. Backtests run in a separate bounded worker.

On Mac sleep/wake, network gaps or time jumps: expire pre-gap signals, disarm
paper dispatch, recover missed history for indicators only, reconcile account
and orders, then require readiness and explicit paper rearming. An open browser
is not a scheduler. Closing the browser leaves the service running; stopping the
service shuts down safely and retains unresolved broker evidence.

## 5. Deterministic reference strategies

Use the original rule definitions, not the repository's broken AI weighting.
Indicators include EMA20/50 seeded by an n-close SMA, TR, simple ATR14, SMA20
and population standard deviation (ddof=0). At least 100 completed warmup bars.
Zero ATR/variance or missing inputs are ineligible states.

Regime evaluation order: UPTREND when EMA20 > EMA50, their gap > 0.25*ATR14 and
EMA50's five-bar change is positive; DOWNTREND uses symmetric conditions; RANGE
when absolute gap and absolute five-bar EMA50 change are both <= 0.25*ATR14;
otherwise UNCLASSIFIED. Missing inputs give UNKNOWN. Only UPTREND admits trend
entries and RANGE admits mean-reversion entries. Existing exits still evaluate.

Trend breakout enters when the completed close is strictly above the prior
20-bar maximum high, excluding the current bar. Exit target zero when close is
below EMA20, below the prior 10-bar minimum low, or 24 bars have elapsed since
first fill. Two-bar cooldown starts after confirmed full exit.

Filtered mean reversion enters with RANGE and 20-close z-score <= -2. Exit when
close reaches SMA20, falls below actual average entry minus 2*ATR14 captured at
first fill, 12 holding bars elapse, or regime becomes DOWNTREND. Use actual
filled average entry and persisted entry ATR; two-bar cooldown after full exit.

Both emit target weights, not orders. Exclusive strategy ownership of an
instrument lasts until position and every related order/unknown outcome are
resolved. Each has at most 25% account budget; shared gross limit is 50%.
Per-instrument target is 10%, with each order capped at 5%. Allocate using
filled and pending state, stable tie-breaking and exact resource reservations.
Recompute residual after fill from a fresh target. Repeating a target must not
create duplicate demand or let the second strategy claim the same capital.

## 6. Replay and execution models

Use the same strategies, allocator, risk, OMS and ledger for replay and forward
operation. Only time, data and broker adapters vary. Replace the existing
backtest loop instead of interpreting it as validation of another strategy.

Baseline simulation: $10,000, next eligible event after modeled arrival, 5 bps
adverse slippage per side, 1 bp hypothetical fee, and 1% participation based
only on previously observed volume. Orders may be partial, rejected, expired or
unfilled. Opening events cannot reveal that bar's later high/low/close/volume.
If arrival follows an opening event, defer to a later observed event. Limits
must still hold after slippage; a touched limit alone does not guarantee a fill.
Intrabar ambiguity uses declared adverse treatment or remains unresolved.

For the initial external-paper subset, use simple whole-share DAY limit orders
during the regular session. This is a proposed restriction to make price bounds
reviewable, not an Alpaca limitation. Strategy exits are sampled rules, not
broker-resting stop protection. Do not label an unfilled closing intent closed.
Brackets/OCO/OTO, fractions, notional, extended hours and replace operations stay
disabled until separately tested. Simulation and paper state/modes remain
separate, and switching mode requires a fresh namespace and account preflight.

Experiment identity includes source commit, strategy/config versions, dataset
hash, calendar/feed/adjustments, fill/fee versions, trial count, seed and split.
Use chronological train/validation/test boundaries with horizon-aware purging.
Training/scaling never sees test labels. Compare costs and a declared benchmark
on the same assumptions. The repository's daily annualization factor cannot be
applied unchanged to five-minute returns.

## 7. UI and research boundary

Dashboard views: overview, strategies, research, backtests, order/journal
timeline and system health. Show execution/data mode, synthetic provenance,
cash categories, pending worst-case exposure, immutable strategy version,
connection freshness and exact gate reasons. Stale snapshots cannot display a
fresh RUNNING state. HTTP success means command accepted, not order filled.

Bind API and dev frontend to loopback. Restrict Host/Origin, disable wildcard
CORS, use a per-session control token and protect mutations against cross-site
requests. Use one development origin or a controlled proxy. No public tunnel,
CDN dependency or remote-control endpoint by default.

Bounded research jobs have schema-validated outputs, cited evidence, source time,
deadline, usage budget and explicit cancellation. Treat retrieved text as data.
Run without broker credentials, broker write tools, trading-table write access
or arbitrary generated-code execution. A proposal cannot change active code,
limits or strategy versions. Disable all external models by default. ML and
social integrations are optional extras, not dependencies of emergency controls.
