# Paper-only safeguards and release gates

> Historical review and implementation specification, recorded November 27, 2026.
> The user subsequently authorized implementation. Current behavior and test evidence
> are in the repository README, MIGRATION.md and ../verification/IMPLEMENTATION.md.
> Review-time statements about proposed work or unrun tests describe the original baseline.

These are implementation requirements, not protections already present in
Trader. The current review did not execute trades, including paper trades.

## Mode and transport matrix

| Mode | Permitted data | External execution traffic | Startup state |
| --- | --- | --- | --- |
| SIMULATED | Synthetic or validated local historical snapshot | None, including reads, cancels, replaces and closes | Offline; broker credentials neither required nor loaded |
| BROKER_PAPER | Explicit licensed paper-market feed | Authorized paper preflight/reconciliation reads while disarmed; submit/replace only after scoped session arming; separately authorized cancels may remain available | DISARMED on every process start, restore and sleep/wake |
| Any other value, including LIVE | None | None | Configuration error before client or transport construction |

Internal simulated submit/cancel/close controls remain available in SIMULATED.
They may not reach any external broker. Keep execution mode distinct from
data mode, and label both in every screen, event, database namespace and export.

## Required defenses

1. **No live implementation path.** Remove/disable `--live` and ambiguous legacy
   submission commands. No LiveBroker factory branch or configuration escape
   hatch. Quarantine every legacy direct SDK entrypoint. A class name or a
   `dry_run` property alone is insufficient.
2. **Validated configuration.** Only exact declared enum values. Invalid,
   conflicting or unexpected settings fail before I/O. Simulation can ignore
   unrelated inherited credentials without reading them, but cannot use them.
   In BROKER_PAPER, reject legacy live-routing knobs and mixed environments.
3. **Exact endpoint binding.** Personal Trading API origin must be exactly
   `https://paper-api.alpaca.markets` with expected default TLS port; paper trade
   stream exactly `wss://paper-api.alpaca.markets/stream`. No userinfo, suffix
   match, alternate scheme, trailing-host trick, custom proxy or url_override.
   Do not follow cross-origin redirects. Restrict final resolved SDK request
   URLs, not just a config label. Keep TLS verification enabled.
4. **Separate data routing.** Market-data REST/stream endpoints have their own
   exact allowlist and read-only transport. Their live market observations do
   not imply live execution permission. Broker credentials never go to other
   origins or research providers.
5. **Paper credentials only.** Names such as `DQ_ALPACA_PAPER_KEY_ID` and
   `DQ_ALPACA_PAPER_SECRET_KEY` are proposed app settings. They are not a proof
   that a key is paper. Correct destination plus successful authorized paper
   account preflight establishes binding. Never use prefix guesses or invent
   an account `paper` response field. Keep secrets out of Git, logs and prompts.
6. **Session authorization.** Paper writes require a reviewed account binding,
   strategy version, instruments, order types, limits and time scope, plus a
   non-persisted arm state. Do not create an environment variable that silently
   arms at startup. The review/handoff does not authorize any paper writes now.
7. **One writer.** Strategies and AI jobs have no SDK client, credentials,
   mutation tools or writable account ledger. Codex development children also
   inherit parent capabilities, so parent brokerage tools must be excluded
   before delegation. An AGENTS.md instruction is not a process sandbox.
8. **Fail closed on uncertainty.** Unknown account/position/order/calendar/data
   state blocks new risk. Typed errors cannot become zero balances, no holdings
   or fabricated successful fills. Storage failure blocks all new dispatch.
9. **Durable recovery.** Reserve before send; retain resources after timeout;
   reconcile client IDs and fills before any retransmission; recheck gates at
   dispatch. Resume never replays stale entries as fresh opportunities.
10. **Readiness on recovery.** Startup, restored backup, duplicate-process
    detection, sleep/wake, 401/403/auth failure, credential or endpoint/config
    change, reviewed strategy/instrument/risk-scope change, account-ID mismatch,
    arm expiry and exchange-session rollover leave
    paper disarmed. Recover account binding, pending orders, fill history, data
    and policy state first, then require explicit rearming. A successful retry
    or recovered network does not restore the prior arm.

## Controls and precedence

| Action/state | New proposals | New submit/replace | Cancel request | Fill/reconciliation processing |
| --- | --- | --- | --- | --- |
| Pause strategies | Off | Existing fresh permitted intent only if gate remains open | Allowed for known scoped orders | Always continues |
| Stop new orders | May be recorded but no dispatch | Blocked, including exits | Still allowed when authorized and state is known | Always continues |
| Loss latch | New entries rejected | Only verified reductions under REDUCE_ONLY policy | Allowed when authorized | Always continues |
| Resume reductions only | Entry permission stays off | Fresh verified reductions after readiness | Allowed when authorized | Always continues |
| Cancel open orders | Does not alter strategy permission | Does not imply cancellation finished | Enqueues scoped request; remains pending until confirmed | Always continues |
| Close positions | Explicit zero-target intent | Blocked by hard stop; may proceed after explicit REDUCE_ONLY resume | Handle conflicting pending sells first | Always continues |
| Storage/account unknown | No new risk | Blocked; calling it an exit cannot bypass | Report unresolved if it cannot be durably and safely handled | Continue safe recovery/diagnostics |

The distinction between a hard stop and a loss latch is deliberate. Hard stop
does not promise to retract a request already transmitted. Cancel does not
promise a fill cannot arrive. Close does not promise every position has closed.
Sell reservations must prevent two exits from overselling or opening a short.

Session disarming blocks new submit/replace dispatch. A separately authorized
cancel control can remain available for already-known orders in the bound
paper account; it still passes destination, ownership and state checks. No
unconditional SDK `close_all_positions` bypass is exposed.

Unknown account binding, changed credentials or an authentication failure also
blocks that cancel exception until the account is validated again. Ordinary
429 throttling is handled as throttling; it does not erase an unknown write
outcome or act as a successful fresh authentication.

## Narrow external-paper subset

Whole-share long U.S. equities/ETFs, regular session, simple DAY limit orders,
explicit instrument allowlist, no borrowing/shorting/unsettled-funds reuse.
Other capabilities fail with `UNSUPPORTED_BY_MVP`, even when the broker offers
them. Advanced stop protection, fractions, options, crypto and order replacement
are not silently enabled by the account's capabilities.

The inactive paper template references a mandatory shared risk profile, requires
a reviewed nonempty instrument allowlist before arming and asserts SIMPLE order
class. Missing policy/freshness/settlement fields fail closed. An Alpaca cash or
buying-power number alone is not proof of settled available cash.

Use a versioned dispatch deadline before the actual calendar close, initially
60 seconds, and recheck session and expiry at dispatch. DAY plus
`extended_hours=false` can still produce a next-session queued order when a
request arrives after close under the broker's documented rules. A late
acknowledgement or queued-next-session state requires reconciliation and a
scoped cancel when authorized. It is never a newly authorized next-day entry.
The local deadline reduces this risk but cannot eliminate network timing races.
Test both an early-close session and an order accepted after the close. Source:
https://docs.alpaca.markets/us/docs/orders-at-alpaca

The original reference strategies contain sampled exit rules. This release
must display that fact, including that a Mac outage stops local decisions.
If broker-held protective orders are added later, test partial-entry coverage,
cancel races, quantity ownership and actual stop activation before advertising
them as protection.

## Gates

- **G0: source quarantine.** Offline help/doctor/import succeeds without keys or
  network. Legacy paths cannot submit. Native arm64 dependency set is recorded.
- **G1: offline product.** Two strategies, one portfolio, deterministic replay,
  transactional ledger, controls, restart, browser-independent service and local
  UI all pass production-path acceptance tests.
- **G2: broker contract.** Real SDK models plus injected fake HTTP/WebSocket
  transports validate endpoint, mapping, rejection, partial fills and recovery.
  No real account access is required.
- **G3: optional paper observation.** Later explicit user-authorized read-only
  paper preflight, entitlement, clock, account binding and recovery evidence.
  A failed or missing broker prerequisite does not block the offline release.
- **G4: optional paper order exercise.** A later explicit operator-authorized,
  bounded session with concrete instruments/limits and reconciliation evidence.
  This package does not run it or grant that authorization.
- **No live gate.** Real-money implementation/activation is a separate project.

Automated CI receives no broker credentials and has no broker/network route.
No test suite invokes a connected trading tool. Skipped safety cases cannot
be counted toward gate acceptance.
