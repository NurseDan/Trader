# Independent review record

Review date: November 27, 2026, America/Chicago. Development host: Linux x86_64.
Reviews used source inspection and in-process/offline probes. No account or
broker network operation was performed.

## Paper boundary review

A specialist who did not write the coordinator's SDK adapter reproduced the
following gaps. Permanent regression tests are in
`tests/broker_contracts/test_boundary_regressions.py` and `test_paper.py`.

| Finding | Correction and evidence |
| --- | --- |
| Requests supplied timeout=None, defeating setdefault | Final guarded Session forces finite connect/read timeouts; fake SDK transport verifies the effective tuple |
| WebSocket library followed cross-origin redirects before auth | Lazy real connector rejects handshake redirects; tests await the real connector with a fake handshake and prove no second connection |
| Normal close or cancellation retained stream authorization | Reliable finally teardown disarms, reports a unique loss event, and requires a new explicitly authorized instance |
| Auth/subscription waits and acknowledgement were insufficiently checked | Bounded send/receive waits and exact trade_updates acknowledgement; auth failure emits authentication_failure so Engine invalidates account binding |
| SDK bars did not match canonical provenance contract | RAW adjustment, content revision identities and immutable response snapshot identity; real BarSet passes production validate_bar |
| SDK history helper paginated without a completion bound | Explicit public SDK GET pagination with 20-page, 60-second checked deadline, token and duplicate guards; partial responses never return as complete history |

Independent re-review through the authentication-kind correction: **49 broker
contract tests passed**. The coordinator's combined broker and legacy quarantine
run passed **56 tests**. The 60-second history deadline is checked around requests;
a request in progress is separately bounded by its 5-second connect and 10-second
read timeouts. These are application limits, not account rate entitlements.

## Execution core review

The same independent specialist reproduced the following financial-state gaps
and sent them to the Core owner. Corrections preserve actual observed economics
while blocking unresolved state.

| Finding | Correction / permanent regression |
| --- | --- |
| A canceled strategy A order late-filled after strategy B owned the symbol, silently attributing mixed holdings to B | Book actual economics, clear ambiguous owner, record conflicting strategies and latch recovery; `test_late_prior_strategy_fill_records_economics_without_reassigning_new_sleeve` |
| Intent expiry between durable outbox claim and final send was not rechecked | Recheck immutable request, expiry, session, source watermark and current admission at final send; `test_final_external_send_rechecks_intent_expiry_after_outbox_claim` |
| Capital could change after preparation | Recalculate current risk limits at dispatch; `test_dispatch_recalculates_limits_after_capital_withdrawal` |
| A known working order missing from all broker reads could be certified reconciled | Look up every sent working order; missing evidence preserves reservation and blocks readiness; `test_known_working_order_missing_from_broker_reads_blocks_readiness` |
| New-session daily-loss baseline could use stale prior-session marks | Require coherent session-opening price evidence for every overnight holding; daily P&L stays unavailable and new entries block until verified; test_daily_opening_baseline_waits_for_actual_open_not_prior_session_mark |

A deterministic test lookup by returned intent ID replaces an invalid assumption
about UUID-sorted order-list position. A crash-test subprocess uses explicit
project/test import paths instead of depending on an inherited lane overlay.
Neither change alters the supplied acceptance assertions. The independent reviewer
then reran all five focused core regressions successfully.

The coordinator's actual 720-event CLI smoke exposed one service integration gap:
a cancellation at dataset completion waited for a nonexistent future replay turn.
The simulation-only service now dispatches accepted cancellation operations without
advancing prices, including while paused or complete. The permanent API regression
uses the actual full replay, verifies reservation release and terminal cancellation,
and checks that a repeated command receipt does not mutate state.

## Local surface and migration review

A different specialist reviewed the installed package, launch commands, old
entrypoints, CI wiring and publication-sensitive tracked material. No alternate
legacy submit/cancel path or private artifact locator remained in that review.
Default LiveTrader construction is inert; all its execution methods fail and
explicit dry_run=False construction fails. Old AI/risk/backtest/client constructors
fail. The installed package includes only dobar_quant.

The coordinator reviewed the local API's Host/Origin/token checks, bounded body
reader, command allowlist, path confinement, browser token handling, fixed job
schemas, isolated worker environment and actual service lifecycle. There is no
HTTP path to inject broker clients, credentials, orders, prices, calendars or
configuration, and no paper arming route. Local jobs have no broker or external
model capability. This is not an OS sandbox against hostile code running as the
same operating-system user.

## Limits preserved

Browser execution, native Mac lifecycle, real provider entitlements, authoritative
calendar/settled-cash evidence and hosted paper behavior require their own observed
evidence. No review finding is resolved by declaring a fake account field, blindly
retrying an uncertain order, skipping an acceptance case or silently falling back
to another data source. Current per-environment status is recorded in
`IMPLEMENTATION.md`.
