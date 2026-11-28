# Implemented migration from the reviewed prototype

This branch replaces the prototype execution path. The historical source review
remains under numbered documents for provenance; its statements such as
"implementation not run" describe the earlier review, not this branch's later
verification. Current evidence lives under docs/verification and planning/STATUS.

| Review issue | Implementation treatment |
| --- | --- |
| T01 dry-run call-site protection | Retired LiveTrader always refuses execution; new Engine defaults to offline simulation |
| T02 free-form live routing | Only SIMULATED and BROKER_PAPER; guarded adapter constructs official SDK with paper=True and checks each final request |
| T03 entry checks reject exits | Shared core separates entries and verified reductions; hard operator stop still blocks both |
| T04 empty state on errors | Typed broker errors and recovery gates; no unavailable state represented as empty positions |
| T05 submit before persist | Intent/reservation/outbox committed atomically before dispatch; unknown response reconciles stable client ID |
| T06 acknowledgement treated as fill | Order lifecycle and actual cumulative fills drive exact ledger and reservations |
| T07 dry-run fake fills | True local simulator uses future eligible opening events, liquidity participation, costs and limit checks |
| T08 no shared exposure | One shared portfolio includes pending commitments, ownership and resource reservations |
| T09 hourly/daily timing | Completed five-minute events with independent service scheduling and lifecycle handling |
| T10 invalid days_back API | Retired AI strategy and scripts cannot execute; new data boundary uses explicit canonical bars |
| T11 ML weight mismatch | Retired weighted AI strategy has no order authority; two pure deterministic strategies replace it |
| T12 invalid volatility target | Removed one-sample volatility target; new research uses finite inputs and horizon-purged chronology |
| T13 separate unrealistic backtest | Retired BacktestEngine refuses execution; replay invokes the same production Engine |
| T14 stale cache/provider fallback | New immutable, hashed snapshots and explicit IEX source; no provider fallback in active composition |
| T15 mutable float snapshots | Exact balanced journal plus atomic durable account aggregate, independent committed reads and versioned recovery |
| T16 import-time keys/dependencies | Core is import-safe; no dotenv or models; locked optional paper/research extras; legacy logger has no global file sinks |
| T17 research blocks execution | Bounded optional research workers have no broker or trading-database access |
| T18 unsupported documentation claims | README and verification record distinguish synthetic behavior, test scope, Mac status and unexecuted hosted paper |

The old `src/alpaca` directory was renamed `src/legacy_alpaca` so it cannot shadow
the official `alpaca` SDK. The former risk, AI strategy, and backtest entrypoints
fail explicitly rather than appearing to support the old unvalidated workflow.
The remaining legacy research modules are excluded from the installed product
package and are not release-approved execution components. Their historical
state is available through Git, not silently imported at first launch.

No current run automatically reads a user's paper account. Actual paper access
requires separately authorized composition, verified settled-cash evidence,
account/asset/calendar/quote reconciliation, and scoped session arming. The local
web app intentionally exposes no credential, direct-order, event-injection, or
paper-arming route. There is no live-money implementation path.

The report's hierarchical profile examples were design templates. The actual
runtime uses strict flat TOML; see config/simulation.toml and the current README.
Do not feed historical template files into the runtime loader.
