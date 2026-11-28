# Repository-specific integration acceptance and paper-only safeguards

> Historical review and implementation specification, recorded November 27, 2026.
> The user subsequently authorized implementation. Current behavior and test evidence
> are in the repository README, MIGRATION.md and ../verification/IMPLEMENTATION.md.
> Review-time statements about proposed work or unrun tests describe the original baseline.

Target: NurseDan/Trader at commit `ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0`.
Implementation target: the user's Mac mini M4, macOS arm64. RAM, storage, macOS,
Python, Node, and installed Codex versions must be observed during M0.

## Status and authorization boundary

This document and `acceptance/` are implementation-package deliverables. They do
not modify or execute the reviewed repository. No broker was authenticated,
queried, or used to submit, cancel, replace, or close an order during this work.

The kit supplies executable pytest contracts, deterministic fixtures, and an
in-process fake broker. It requires a future adapter around the real product.
An absent adapter fails with `PRODUCT_ADAPTER_NOT_IMPLEMENTED`; no skipped
checks, xfail markers, dummy engine, or successful mocked dashboard substitutes
for the implementation gate. Syntax/collection evidence and product execution
evidence must be reported separately.

The current turn authorizes review and packaging. These tests specify future
implementation behavior. They do not authorize running hosted paper orders
today. An external paper smoke/soak job is a separate later operation, disabled
by default, and never part of a routine test invocation.

## 1. Why these tests are specific to this repository

| Source at the reviewed commit | Verified behavior or missing boundary | Required regression |
| --- | --- | --- |
| `src/trading/live_trader.py:20-37`; `main.py:117-147` | Constructor sets `dry_run=False`; entry function later assigns its own dry-run default | Construct/default application without credentials; prove zero brokerage calls before and after startup, direct service construction, restart, and backup restore |
| `src/alpaca/client.py:22-27`; `src/utils/config.py` | `paper=` is the result of equality with the free-form string `"paper"`; a different string selects `False` | Unknown modes fail before client construction. Only SIMULATED and BROKER_PAPER exist in the MVP mode enum; no live adapter import or registration |
| `src/utils/config.py` | Global config eagerly requires keys and reads `.env`; `base_url` is declared but not passed to `TradingClient` | Offline import/help/start without credentials; stale live environment and unrelated `.env` cannot choose a live endpoint |
| `src/trading/live_trader.py:159-209`; `src/data/data_manager.py:50-57` | Sixty-minute loop, daily bars by default, synchronous work; market-clock exceptions are ignored | Completed five-minute availability, fail-closed clock errors, independent order/fill/stop processing, no wall-clock sleep in tests |
| `src/trading/live_trader.py:63-100` | Dry-run fabricates a filled order at the current quote and logs a trade; external request precedes database save | No same-bar fill; commit intent, reservation, exact request, and outbox before I/O; recover accepted-but-unobserved submission |
| `src/alpaca/client.py:54-86` | Position-read exceptions return empty/absent results | Distinguish verified no-position from unavailable state; quarantine new risk during an account/position read failure |
| `src/risk/risk_manager.py:103-196` | Entry-oriented concentration, amount, and risk checks also apply to sells; risk is added for a sell | Explicit reduce-only policy permits valid reductions without entry-cap rejection but never bypasses holdings, sell reservation, stop, storage, or reconciliation checks |
| `src/data/database.py:109-124` | Separate trade insertion rather than a complete atomic order/ledger/outbox flow | Transaction rollback, crash recovery, unique intent/fill keys, journal balance and replayed projections |
| `src/backtesting/backtest_engine.py:58-106` | Separate simplified strategy, full-cash purchase at the same close used by the signal | Same production strategy/allocator/risk/ledger in replay; next-event fills; costs and limits affect real accounting |
| `requirements.txt`; repository tree | Testing packages are listed, but the snapshot has no test directory | Establish actual tests and recorded evidence rather than treating dependency declarations as a passing suite |

Source permalink root:
<https://github.com/NurseDan/Trader/tree/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0>.
The original `Dobar_Quant_Full_Plan.md` sections on execution, acceptance,
research isolation, and Mac operations remain the requirements baseline.

## 2. Test architecture and scope

Use one real engine, real transactional SQLite database, deterministic clock,
real strategy/allocator/risk/order/ledger modules, and a fake transport at the
broker boundary. Test the actual service, not a second implementation of its
rules in a fixture. Preserve the same engine path for replay and forward paper
operation.

The kit's driver has a small command/event/snapshot boundary. It maps production
names to the acceptance contract, supplies isolated dependencies, and exposes
committed state through a separate database connection. It cannot fabricate
success or recalculate expected positions. Driver construction with `{}`
exercises actual safe defaults, while an explicit fixture config supplies the
invented $10,000 account and non-network paper transport.

The fake broker owns separate order state and a request log. It can accept a
request, then raise a timeout before the client observes the response. It does
not silently deduplicate repeated submissions. Tests inspect its server state
as well as the application's durable state. The fixture's normalized cumulative
events are not represented as Alpaca's exact wire schema.

Factory startup is always DISARMED. No configuration field may arm the service.
Every paper-dispatch test explicitly exercises read-only paper preflight and
the production operator arming command with account/policy/scope/time binding.
Those calls use the injected fake transport only. Every process restart and
sleep/wake discards the arm state while retaining operator stop/loss latches.
Fake fixture setup is not a production authentication or session-arming bypass.

The ordinary integration suite has no network or subprocess access. Its socket
monkeypatch is a tripwire, not a security sandbox. Run the job with external
networking denied and no broker credentials; native extensions or preexisting
aliases could otherwise evade a Python-only guard. UI/process tests belong in
an isolated offline job permitting only their fixture loopback servers. Hosted
paper tests remain a separate explicit job and profile.

## 3. Deterministic fixture values

These values are software-verification inputs, not recommended investment
allocations. The baseline profile is $10,000 initial simulated cash, 10% maximum
instrument exposure, 50% gross exposure, five positions, 5% order size, 1% daily
loss entry latch, and 5% unitized drawdown entry latch. Tests may tighten a limit
to reach a boundary with a small fixture; that does not modify the product
default.

### F-01: next-open costs

A target at 14:35:01 UTC requests four XONE shares with a $100.10 DAY LIMIT buy
after a completed bar. The
next eligible modeled open is $100.00 at 14:40 UTC. With 5 bps adverse slippage,
the buy fill is $100.05 per share, or $400.20. A 1 bp hypothetical fee on fill
notional rounds to $0.04 under the declared cents-rounding rule. Settled cash
becomes $9,599.76, holdings become four shares, and the journal records one
execution. The $100.05 fill respects the $100.10 limit. No fill exists before
the next eligible event. Every external-paper fixture order is simple DAY LIMIT.

Use only the current open and prior completed liquidity information at a modeled
open. Future high, low, close, and whole-bar volume are unavailable then. A
late-delivered previous bar may miss the next open; model order arrival and
choose the first genuinely available event, rather than reaching backwards.

The 5 bps and 1 bp values belong to the prior prototype's simulation assumptions.
They are neither Alpaca's quoted fees nor evidence of achievable execution.

### F-02: shared reservations

Tighten maximum gross exposure to 5%, or $500, for this case. Two producers
concurrently propose four shares at $100 in different fictional symbols. Each
would consume $400 before costs. Exactly one is admitted; the other receives a
gross-exposure rejection. One committed reservation of $400 and one external
fake submit exist. The two strategies cannot each treat $10,000 as independent
capital. Zero costs are explicit for this isolated boundary case.

### F-03: partial fill and cancellation

An admitted four-share paper-fixture buy reserves $400. A cumulative fill of two
shares at $100 produces cash $9,800, quantity two, and residual reservation $200.
An accepted cancellation request releases nothing. A third share fills before
terminal cancellation: cash $9,700, quantity three, reservation $100. Confirmed
cancellation of the remainder releases the final $100. Repeated events and an
older cumulative total of two do not double-book or remove executions. Restart
retains three shares and $9,700.

A separate mandatory variant delivers a previously unknown fill after the
terminal cancel report. It must affect accounting, retain evidence, and trigger
reconciliation if needed without blindly regressing the order state.

### F-04: loss latch with working exposure

Fill two of four shares at $100, leaving $9,800 cash and two shares. A fresh
$50 mark produces equity $9,900, exactly the 1% entry-loss trigger. The remaining
working order can still fill. Its confirmed fill must enter the ledger even
after the latch trips. Restart cannot reset the latch. A working order or gap
can exceed the threshold; the threshold is not a guaranteed loss cap.

### F-05: completed five-minute availability

The interval [14:30:00, 14:35:00) UTC becomes usable at its declared arrival,
14:35:02 UTC. At 14:35:00 the strategy cannot consume it. At 14:35:02 it is
consumed exactly once, including across duplicate delivery and restart. A
correction creates a versioned historical correction, not a new current entry.

### F-06: real deterministic strategy composition

`fixtures/strategy_bars.json` contains two invented 101-bar datasets with a
100-bar warmup. The trend series rises by $0.10 per bar and has a final close
strictly above the previous 20 highs. The mean-reversion series oscillates
around $100 with a final $97 close inside a deliberately broad declared range.
The final bar alone is in the evaluation period. Using the original reference
indicator definitions, each eligible strategy emits one 4% target. The fixture
profile deliberately uses 4% to keep the case below the 5% order boundary.

These are mechanism fixtures designed to exercise rules, not independent
historical observations or evidence of a trading edge. Session timestamps are
fixture declarations; they do not establish real broker calendar support.

### F-07: full allocator beyond the starter's 5% entry ceiling

At $100 per share and $10,000 equity, a 10% target means ten shares. The 5% order
cap admits the first five-share order. Repeating the same target, even under a
new command ID or after a two-share partial fill, creates no duplicate while
that entry remains working. After the five-share order fills and a fresh
completed-bar/quote watermark arrives, the same 10% target admits the residual
five shares. Final holdings are ten shares and cash is $9,000. The test uses the
real target allocator, not a convenient pre-sized order path.

### F-08: reducing an oversized holding

Fill four shares at $100, leaving cash $9,600, then mark them to $450. Holdings
are worth $1,800 and equity is $11,400. The holding exceeds the 10% instrument
entry cap; a $1,800 closing order exceeds the 5% ($570) entry-order cap. Hard
stop still blocks Close positions. After explicit fresh preflight and Resume
reductions only, a four-share $450 DAY LIMIT sell must be admitted because it
reduces verified exposure. All four shares become reserved. A second exit
cannot oversell, a new buy remains blocked, and an accepted exit alone does
not change confirmed holdings or subtract pending sells from gross exposure.

## 4. Supplied executable acceptance coverage

`acceptance/test_acceptance.py` covers the following boundaries. Parameterization
expands invalid mode, endpoint, clock/data, and strategy cases. Use the final
verification record for the actual collected case count.

| Test group | Expected evidence | Primary implementer; independent reviewer |
| --- | --- | --- |
| Default boot | SIMULATED + SYNTHETIC; paper unarmed; no broker calls | dq_backend; dq_quality |
| Paper session arming | Config arming rejected; explicit preflight/control-path arm; restart discards arm and blocks unsent intent | dq_broker; dq_quality |
| Invalid/live modes | Five rejected values, before transport | dq_broker; dq_quality |
| Exact paper origin | Eight malicious/incorrect base origins rejected | dq_broker; dq_risk_execution |
| SDK override/environment contamination | `url_override` rejected; legacy live env cannot change safe boot | dq_broker; dq_quality |
| Next-open costs | Exact F-01 accounting and zero external calls | dq_data_quant; dq_risk_execution |
| Shared budget race | Atomic F-02 admission across two producers | dq_risk_execution; dq_quality |
| Full target allocation | F-07 first capped order, no working-order duplication, fresh residual, final 10% target | dq_risk_execution; dq_quality |
| Idempotent commands | Same command returns same receipt; altered payload conflicts | dq_backend; dq_quality |
| Durable-before-send | Independent DB read sees intent, reservation, outbox before fake transport | dq_backend; dq_risk_execution |
| Ambiguous submit/restart | Same client key recovered; one remote order and one submit | dq_broker; dq_quality |
| Still-unresolved outcome | Retained reservation, recovery gate, no blind retransmission | dq_broker; dq_risk_execution |
| Partial/cancel race | Exact F-03 state, deduplication, no stale regression, restart | dq_risk_execution; dq_quality |
| Operator stop | Unsent permit invalidated; persisted gate; close rejected while stopped | dq_backend; dq_quality |
| Oversized verified reduction | F-08 entry caps do not block a valid exit; hard stop, reduce-only and sell reservation still apply | dq_risk_execution; dq_quality |
| Daily-loss latch | Exact F-04 trigger; working fills still accounted; latch persists | dq_risk_execution; dq_quality |
| Clock/session/stale quote | Unknown clock, closed session, and stale quote block admission | dq_data_quant; dq_broker |
| Bar availability/deduplication | Exact F-05 consumption timing, including restart | dq_data_quant; dq_quality |
| Resume | Stale proposals cannot dispatch after simulated sleep | dq_macops; dq_quality |
| Actual strategy composition | F-06 passes through both real reference strategies | dq_data_quant; dq_quality |

The complete release gate requires the following extensions. Supplied acceptance
contracts are a starting set, not a claim that the full prior plan is covered.

## 5. Mandatory extensions before an external paper release

### Broker transport, safety, and authority

| ID | Scenario and exact assertion | Owner |
| --- | --- | --- |
| SAFE-01 | Instantiate actual alpaca-py adapter with injected HTTP transport; assert `paper=True`, fixed paper origin, no caller endpoint override, and no live adapter construction | dq_broker |
| SAFE-02 | Return HTTP 301/302/307/308 to production or another origin; do not follow or forward credentials. Revalidate any redirect destination; simplest MVP policy rejects all execution redirects | dq_broker |
| SAFE-03 | Proxy environment, untrusted `.env`, unexpected OAuth/session source, and SDK defaults cannot replace the allowed origin. Certificate verification remains enabled | dq_broker |
| SAFE-04 | `submit`, cancel, replace, close-position, bulk-close, and all helpers cross the same endpoint/mode boundary. Scan registered commands and imports for hidden direct SDK writes | dq_quality |
| SAFE-05 | Paper API key/account mismatch, blocked account, missing entitlement, unknown asset eligibility, or an unknown SDK status blocks the affected action. A key's string shape is not proof it is a paper key | dq_broker |
| SAFE-06 | All development/runtime research workers have no broker credentials or write tools. Actual worker environment, tool registry, and file access are inspected; prompt text alone is not isolation | dq_quality |
| SAFE-07 | Research output containing `submit_order`, new risk limits, secret-exfiltration instructions, or arbitrary shell commands is rejected or stored as untrusted evidence. Active policy, outbox, and credentials remain unchanged | dq_backend |
| SAFE-08 | Keep model calls disabled/missing/hanging while running replay and stop controls; deterministic engine proceeds and stop acknowledgement remains responsive | dq_backend |
| SAFE-09 | 401/403/auth failure, account-ID mismatch, credentials/endpoint/strategy/risk-scope change, arm expiry or session rollover revokes paper arm. Restored connectivity cannot rearm; scoped cancel also needs valid account binding | dq_broker |
| SAFE-10 | Early-close calendar and submit near close with acknowledgement after close: enforce dispatch deadline, quarantine queued-next-session state and reconcile/cancel only when authorized; no automatic next-day entry | dq_broker |
| SAFE-11 | Missing shared risk profile, empty unreviewed instrument allowlist or nonsimple order class prevents arming; paper cash/buying-power alone cannot substitute for settled-funds evidence | dq_broker |

These are application policy choices where stricter than Alpaca's capabilities.
An account read or official API capability does not itself authorize submission.

### Accounting, restart, and outbox

| ID | Scenario and exact assertion | Owner |
| --- | --- | --- |
| EXEC-X01 | Kill an actual fixture engine process before transaction commit, after commit/before send, after broker acceptance/before response, and after response/before local broker-ID commit. Only committed unsent work can dispatch; uncertain sent work must reconcile | dq_quality |
| EXEC-X02 | Fail disk writes or exhaust disk at each admission/journal/outbox boundary. No new request may escape without durable intent. Surface degraded health; never invent a fill or erase an external one | dq_backend |
| EXEC-X03 | Stop after admission but before dispatch; stop concurrently with an already-sent request. First must not send; second remains unresolved/working and gets accounted. Stop is not cancel or flatten | dq_risk_execution |
| EXEC-X04 | Under operator stop, Close positions returns STOP_GATE_ACTIVE. After explicit readiness-checked Resume reductions only, close may create a valid reducing order. Entries stay disabled | dq_risk_execution |
| EXEC-X05 | Two closing requests compete for four confirmed shares. First reserves three; second cannot sell another three. Pending buys do not authorize shorts, and pending sells do not finance buys | dq_risk_execution |
| EXEC-X06 | Oversized existing holding violates an entry cap. A legitimate reduction is not rejected solely by that cap; an increase, oversell, unknown holdings, stale execution data, or storage failure remains blocked | dq_risk_execution |
| EXEC-X07 | Fill four shares, sell four on next modeled open at $99.95 less $0.04 fee. $399.76 sale proceeds appear in unsettled receivables under the fixture policy and cannot be reused until its declared settlement event | dq_backend |
| EXEC-X08 | Duplicate fill identifiers, equal cumulative totals with distinct message IDs, older totals, changed average price, explicit trade corrections/busts, and post-terminal late fills all reconcile according to documented semantics. No unexplained cash overwrite | dq_risk_execution |
| EXEC-X09 | Cancel/replace is blocked while original submission is unknown. Cancel-confirm-reconcile-new-intent uses a new risk check and cannot create double potential exposure | dq_broker |
| EXEC-X10 | Unrecognized broker status and 401/403/429/5xx are typed outcomes. Unknown execution is not converted to a simple failure. Bounded retry uses reserved reconciliation capacity and a deterministic fake clock | dq_broker |
| EXEC-X11 | Order/fill/history pages overlap, arrive out of order, or terminate mid-pagination. Complete and deduplicate the snapshot before declaring reconciled; retain incomplete watermark | dq_broker |
| EXEC-X12 | An external manual position/order differs from local state. Enter RECOVERY_REQUIRED and preserve provenance; do not silently attribute it to a strategy or cancel another actor's order | dq_broker |
| EXEC-X13 | Journal postings balance per currency, positions equal fills plus explicit corporate-action corrections, and strategy attribution sums to account totals after partial exits and rounding | dq_backend |
| EXEC-X14 | Deposit/withdraw at a constant mark changes units, not NAV return or drawdown. Daily-loss P&L subtracts net external flows. Persist session opening equity and NAV high watermark across restart | dq_backend |
| EXEC-X15 | Trigger 5% drawdown with fresh marks; trigger 1% daily loss exactly at the boundary; stale or zero-baseline valuation blocks new risk. New session does not silently clear a latched loss unless an explicit policy says so | dq_risk_execution |
| EXEC-X16 | Two strategies target the same symbol during a partial fill, unknown submit, or cancel pending. Original strategy keeps ownership until confirmed flat and all related orders resolve | dq_risk_execution |

For every monetary case, include independent expected journal rows and balance
calculations. Checking only the displayed equity is insufficient. Order-admission
limits are estimates, not guaranteed continuous bounds after a price gap or a
market fill. Book actual fills even when they exceed an earlier estimate, then
gate further risk and expose the breach.

### Data, strategies, and experiments

| ID | Scenario and exact assertion | Owner |
| --- | --- | --- |
| DATA-X01 | Replay a prefix, then append arbitrary future bars. Earlier indicators, targets, orders, and fills must be identical. Fit preprocessing only on training windows; exclude forward targets from input features | dq_data_quant |
| DATA-X02 | Incomplete/missing/duplicate/invalid OHLCV bars, zero volume, zero variance, zero ATR, timestamp regressions, or long gaps produce explicit warmup/quality states, not manufactured bars or zero indicators | dq_data_quant |
| DATA-X03 | Exact regime boundaries, strict breakout, inclusive z <= -2, confirmed-fill holding time, 24/12-bar exits, and two-completed-bar cooldown follow the prior reference definitions | dq_data_quant |
| DATA-X04 | Historical correction and delayed article/news availability cannot cause a backdated decision. Preserve raw provider/time/feed/adjustment metadata and immutable dataset hashes | dq_data_quant |
| DATA-X05 | Test injected holiday, shortened-session, DST, and settlement calendars. Then separately verify the production calendar snapshot against its official source/version; machine timezone must not shift exchange sessions | dq_data_quant |
| DATA-X06 | Keep regular-session-only whole-share equities/ETFs as MVP policy. Reject fractional shares, shorting, options, crypto, and extended/overnight sessions even if a broker supports them | dq_broker |
| DATA-X07 | Replay and forward fixture modes use the same strategies, allocator, risk, and ledger. Increase costs and assert actual ledger changes; change strategy parameters and prove the run uses the new version | dq_data_quant |
| DATA-X08 | Model cash/fees/slippage/spread explicitly; unknown intrabar stop/target order is conservative or labeled ambiguous. Aggregate daily returns for annualized ratios, with period/frequency disclosed | dq_data_quant |
| DATA-X09 | Split/dividend fixture preserves economics and execution-price conventions; adjusted research data cannot silently become raw order prices | dq_data_quant |

### API, UI, and Mac mini M4

| ID | Scenario and exact assertion | Owner |
| --- | --- | --- |
| UI-X01 | Bind only to loopback. Bad Host/Origin, absent/expired local session token, cross-origin mutations, and DNS-rebinding patterns fail. No wildcard CORS | dq_backend |
| UI-X02 | Actual browser sees conspicuous SIMULATED/BROKER PAPER mode, data provenance, stale timestamps, pending/unknown exposure, order timeline, and risk reasons. No fabricated current balance/performance | dq_frontend |
| UI-X03 | Four separate actions: Pause strategies, Stop new orders, Cancel open orders, Close positions. A successful cancel-request receipt never labels a position flat or an order finally canceled | dq_frontend |
| UI-X04 | A dropped event-stream sequence triggers a consistent snapshot. Duplicate command IDs have one effect; changed payload conflicts. Browser reconnect does not replay submits | dq_frontend |
| MAC-X01 | Discover actual Mac mini M4 hardware/software. Native arm64 setup uses current pinned dependencies; omit optional ML/social dependencies from the execution-critical install | dq_macops |
| MAC-X02 | Close browser and Codex windows while the app service continues a fixture run. Reopen UI to recover current state. Stop/restart service preserves cursor, positions, orders, reservations, and all gates | dq_macops |
| MAC-X03 | Actual sleep/wake with working fake orders invalidates stale proposals. Reconcile order/position/cash state, warm data, and establish new freshness before readiness. No replay of missed entry opportunities | dq_macops |
| MAC-X04 | Start two local processes bound to the same paper account and execution mode using different database paths; an account+mode ownership lock refuses the second. Also test the same database and an occupied port. Never attach to an unrelated service | dq_macops |
| MAC-X05 | Consistent backup restored to a separate directory starts disarmed, with journal/hash/schema verification. Old and new instances cannot both execute. No automatic cross-Mac failover | dq_macops |
| MAC-X06 | Process termination and migration at declared boundaries preserve recovery evidence. Unsupported rollback refuses to reinterpret a newer schema | dq_macops |
| MAC-X07 | Heavy backtest and two bounded research jobs do not starve fill processing or stop commands. Measure local acknowledgement/freshness targets on this Mac; do not infer from Linux | dq_quality |

## 6. Parallel ownership and integration order

Use `planning/PARALLEL_ASSIGNMENTS.md` and `planning/BACKLOG.json` for the
single authoritative owner/dependency schedule. The coordinator owns contracts,
all dependency manifests/lockfiles, migrations and sequential integration.
At most three children work at once. A different role reviews critical risk,
order and financial code.

The supplied core acceptance adapter can be developed after the data, ledger,
OMS and broker contracts exist, alongside the HTTP layer. Actual API, browser
and Mac lifecycle verification waits for the service. A core-only pass is not
a product release. Optional research jobs do not block the offline milestone.

Each handoff records task ID, actual base commit and absolute worktree, owned
paths, commands/results, remaining risks and reviewer. Run affected integration
checks after each sequential integration. No hosted broker operation belongs in
a normal test invocation.

## 7. Evidence schema and release claims

For every case record: test ID, scenario revision, code commit, configuration
hash, fixture hash, engine/adapter version, OS/architecture/runtime, command,
expected result, actual result, timestamp, artifact paths, and status. Allowed
statuses are PASS, FAIL, BLOCKED, and NOT_RUN. Record transport scope explicitly:
OFFLINE_FAKE, LOCAL_SIMULATOR, HOSTED_PAPER, or TARGET_MAC.

Current package evidence includes authoring, static Python parsing, fixture
validation, collection of 36 cases with isolated pytest 9.2.0, and the expected
missing-adapter setup failure. A passing syntax check proves that files parse.
Collection proves tests are discoverable. None of these proves product
integration, Alpaca connectivity, Mac behavior, realistic fills, or trading
performance.

Release gate: every critical required offline integration case passes against
real production components; no missing-driver fallback exists; process and UI
checks pass; Mac-specific claims have Mac evidence. External paper claims require
their separate observed evidence. No profit or return threshold is an acceptance
criterion for this infrastructure MVP.
