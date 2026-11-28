# Requirements traceability

> Historical review and implementation specification, recorded November 27, 2026.
> The user subsequently authorized implementation. Current behavior and test evidence
> are in the repository README, MIGRATION.md and ../verification/IMPLEMENTATION.md.
> Review-time statements about proposed work or unrun tests describe the original baseline.

## Evidence and precedence

The original `CODEX_KICKOFF.md` and full Dobar Quant handoff are recovered
artifacts, not a verbatim transcript of every earlier user statement. Their
architecture and numerical values are project requirements and illustrative
defaults, not measured performance or real-money authorization. The full plan
was dated November 26, America/Chicago; the files were saved November 27 UTC.
The November 27 `START_MVP.md` documents a separate offline starter and explicitly
leaves the full plan authoritative. That starter is not present in the reviewed
Trader commit, and its claimed tests have not been rerun in this review.

This turn authorizes a read-only repository review and a separate handoff
package. It explicitly prohibits repository changes and trades. The newest
hardware instruction specifies a Mac mini M4. The future Codex kickoff is supplied
for the user to initiate later; it was not sent to another session or executed.

## Mapping

| ID | Recovered requirement | Trader baseline | Implementation requirement / owner |
| --- | --- | --- | --- |
| R01 | Mac local service, independent of open chat | Python scripts only | M4 native preflight, service-owned engine; macops/backend |
| R02 | SIMULATED with SYNTHETIC data, no credentials | Dry-run still constructs Alpaca clients and reads account | Pure configuration, dependency injection, simulated adapter; architect/backend |
| R03 | Completed five-minute bars | 60-minute loop and daily data defaults | Injected clock, availability watermarks, calendar-aware bar closure; data_quant |
| R04 | Trend breakout and filtered mean reversion | Multi-signal AI score; backtest uses separate SMA/RSI | Two deterministic target strategies and shared replay path; data_quant |
| R05 | One allocator, risk engine, OMS and ledger | Direct per-symbol trading against account reads | One authoritative writer and transactionally reserved resources; risk_execution |
| R06 | Full target allocation | No shared allocator | 10% target obeying 5% per-order cap; pending-aware residual calculation; risk_execution |
| R07 | Durable intents, reservations, outbox before send | Submit first, save trade after | Atomic prepare, durable dispatch state and stable IDs; backend/risk_execution |
| R08 | Partial fills, cancel races, unknown outcomes and restart | No fill stream or reconciliation | Event reducer, dedup, broker lookup, startup reconciliation; risk_execution/broker |
| R09 | Persistent daily-loss/drawdown and stop states | No durable latches | 1% daily / 5% drawdown illustrative policy with exact baseline definitions; risk_execution |
| R10 | Long whole-share U.S. stocks/ETFs | Arbitrary symbols and float quantities at wrapper | Typed asset/quantity/session allowlist; architect/broker |
| R11 | No margin use, settled-funds policy | Broker buying power used | Separate settled, unsettled and reserved amounts; ledger/risk_execution |
| R12 | SQLite operational state | SQLAlchemy SQLite trade/signal tables | Keep SQLAlchemy familiarity, add migrations and exact journal; backend |
| R13 | Immutable Parquet + DuckDB research | Date-only pickle cache, silent Yahoo fallback | Snapshot IDs, provider/feed/adjustment provenance, typed failures; data_quant |
| R14 | Same logic in replay and forward mode | Different strategies, capital and fill math | Shared core with replaceable data/broker adapters; all core owners |
| R15 | Local React/TypeScript dashboard | No frontend or API routes | Mode, portfolio, timeline, controls, freshness and research panels; frontend |
| R16 | Eight development roles, three child slots | No agent/task configuration | Role TOML templates, path ownership, task board, sequential integration; coordinator |
| R17 | Optional bounded runtime research jobs | Synchronous sentiment/news/ML in strategy loop | Jobs with deadlines/budgets and no broker capabilities; backend/data_quant |
| R18 | Intended later Robinhood official MCP | Alpaca only | Documented future interface only, no runnable Robinhood adapter; broker |
| R19 | Optional Alpaca paper | Wrapper exists but can select live | Preserve/refactor alpaca-py, fixed paper endpoints, explicit session arming; broker |
| R20 | Honest verification and failure scenarios | pytest listed but no tests | Offline acceptance suite plus independent review and Mac evidence; quality |
| R21 | Tauri after core acceptance | Absent | Later packaging task, not a prerequisite for first local dashboard; macops |
| R22 | Stop controls with different meanings | Keyboard interrupt and close-all method | Persisted pause/stop/cancel/reduce-only/close commands; backend/frontend |

## Original starter limitations to close

`START_MVP.md` describes a FastAPI plus plain HTML/JS prototype with fictional
bars, exact cents, SQLite state, idempotent controls, a process lock and a
persistent loss latch. It is useful context, but this review did not obtain and
validate that prototype's source archive. Do not tell Codex those capabilities
already exist inside Trader or silently overwrite either project with the other.

The starter uses one entry of at most 5% per position, browser-driven replay,
simplified settlement and all-or-none next-bar fills. It lacks the full 10%
target allocator, durable dispatch outbox, complete ledger, external paper,
historical ingestion, robust calendar, partial fills, React, research jobs and
Mac verification. Those are open requirements. Preserve the original plan's
explicit distinction between a useful scaffold and accepted M1 behavior.

## Scope retained, narrowed and deferred

- Retain: the original strategy rules, shared account authority, simulation
  defaults, exact accounting, risk baseline and local-first product direction.
- Narrow for this package: executable modes are SIMULATED and BROKER_PAPER only.
  A proposed LIVE configuration is an error, not an inactive toggle.
- Defer: live trading, crypto, options, shorting, margin use, SaaS hosting,
  mobile remote control, paid data/model services, and unattended broker writes.
- Preserve as later work: optional Tauri packaging and Robinhood capability
  discovery, with no assumption that Codex credentials belong to the service.

## Test defaults, not personal investment allocations

| Setting | Baseline |
| --- | --- |
| Synthetic initial equity | $10,000.00 |
| Maximum instrument / gross exposure | 10% / 50% |
| Maximum positions / open orders | 5 / 5 |
| Maximum per-order allocation | 5% of current equity including conservative cost reserve |
| Maximum new intents per exchange session | 20 |
| Strategy budgets | 25% each; shared gross ceiling remains 50% |
| Daily-loss / drawdown trigger | 1% / 5% |
| Strategy cadence / warmup | Completed five-minute bars / at least 100 bars |
| Quote freshness / receipt-delay cap | 2,000 ms each for forward paper; replay uses event time |
| Maximum spread | 30 bps, subject to valid feed provenance |
| Simulation costs | 5 bps adverse slippage each side and 1 bp hypothetical fee |
| Participation cap | 1% of previously available volume |
| External model spend / calls by default | $0.00 / disabled |

The thresholds block new risk when observed. They cannot guarantee a maximum
loss through gaps, outages or orders already working at a broker. Numerical
defaults are versioned policy, not model-editable suggestions.
