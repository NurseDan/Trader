# Implementation evidence

Date: November 27, 2026, America/Chicago.
Target: Mac mini M4, native macOS arm64.
Source baseline: `ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0`.
Implementation branch: `codex/paper-mvp-m4`.

The user authorized implementation after the repository review. The code,
configuration, tests, dashboard and operating documentation are implemented in
this branch. The runnable product is local SIMULATED / SYNTHETIC. No account,
broker credential, hosted paper order, cancellation or real-money trade was
accessed or executed. No deployment or persistent Mac installation was performed.

## Current verification

| Gate | Observed result |
| --- | --- |
| Integrated production Python suite | 221 passed in 34.27 seconds, zero failed, zero skipped |
| Original supplied acceptance assertions | 36 passed unchanged; thin adapter delegates to actual Engine |
| Core faults and financial invariants | 38 passed, including OS process ownership and abrupt exit |
| SDK paper boundary | 49 passed with real SDK models and fake transports; independently rerun |
| Legacy quarantine | 7 passed |
| Data, strategy and research | 48 passed, including actual shared-engine backtest |
| API, service, CLI and end-of-dataset cancellation | 43 passed, including actual dataset completion and cancellation without new prices |
| Ruff on installed production source | Passed after final integration |
| React / TypeScript production build | Passed, Vite 7.3.8, 30 transformed modules |
| Explicit TypeScript check | Passed (`tsc --noEmit`) |
| Actual CLI doctor | Passed on Linux x86_64; built frontend detected; correctly reports target validation NOT_RUN |
| Actual CLI replay | Completed all 720 timeline events, 360 completed synthetic bars, 8 intents and 6 fills |
| Hosted browser integration | 2 actual-service scenarios passed in 20.8 seconds on Chromium |
| Browser execution in this environment | NOT_RUN: installed Chromium launcher lacks its binary; project download returned HTTP 403 and retries stopped |
| GitHub Actions | PASS: Linux Python, native macOS arm64 Python, and real Chromium browser integration |
| Physical Mac mini M4 | NOT_RUN: registered target was offline |
| Connected paper account / market data | NOT_RUN and not authorized by this implementation task |

Hosted CI independently verified commit `cbd4132d5ed9b48bc7e04b64cbc8381349f67815`.
The macOS runner recorded `arm64`, installed the locked dependencies, and passed
all 221 tests plus Ruff. Linux passed all 221 tests plus Ruff, and both compiled
dashboard/browser scenarios passed. Exact jobs and timings are in [CI.md](CI.md).
The physical M4 remains a separate unrun hardware/lifecycle gate.

The final test result and environment/lock hashes are recorded in
`validation.json`. The suite runs against the integrated source, with no sibling
worktree overlays. Tests use invented data and fake brokerage responses. Python
fixtures prohibit external socket connections and remove credential-like
variables. Fixed subprocess workers have explicit minimal environments and no
broker/model capability. This does not claim a complete operating-system sandbox.

One non-failing Starlette test-client deprecation warning was observed for the
installed httpx compatibility path. It did not skip tests or alter the result.

## Reproduction

```bash
uv sync --locked --all-extras --group dev
DQ_ACCEPTANCE_DRIVER=production_driver:create_driver PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 \
  uv run --locked python -m pytest -p pytest_asyncio.plugin -q tests
uv run --locked ruff check src/dobar_quant
npm ci --ignore-scripts --no-audit --no-fund --prefix apps/web
npm run build --prefix apps/web
npm run typecheck --prefix apps/web
uv run --locked dobar-quant doctor
uv run --locked dobar-quant replay --state-dir data/fresh_verification
```

Use a new state directory for the last command. A restarted existing simulation
correctly retains a stop and needs explicit resume. The finite replay can end
with working orders and reserved cash; completion means the input dataset ended,
not that every order filled or was liquidated. The actual API integration test
then cancels remaining simulator orders without new price data, verifies released
reservations, and checks duplicate command idempotency.

Browser verification (passed in hosted CI; Chromium remains unavailable on this development host):

```bash
cd apps/web
npx playwright install chromium
DQ_TEST_PYTHON=../../.venv/bin/python npm run test:e2e
```

The browser scenarios use the real service and compiled dashboard. They cover
continued replay after browser closure, distinct stop/pause controls, bounded
research and backtests, mobile width, missing-token locks, empty browser storage,
and stale-connection display. The local collection and hosted execution are recorded separately.

## What changed

The unsafe legacy path is quarantined. The new single-account Engine commits
intent, reservation, outbox and exact account state before sending; records
balanced idempotent journal entries; preserves uncertain outcomes; reconciles
all sent orders; and persists stop, loss and recovery states. A per-account
registry prevents replacing an active paper account with an unrelated blank
database. The same engine executes the deterministic strategies in replay and
simulation.

Completed five-minute data, explicit observation times, immutable snapshots,
exact strategy rules and purged chronological research replace the hourly loop,
unvalidated weighted AI score and separate unrealistic backtest. The local
service owns replay and job lifecycles. The dashboard displays actual state and
uses a narrow, authenticated loopback control surface.

The optional official SDK adapter fixes final paper endpoints, rejects redirects
and proxies, limits order shape, bounds request time and pagination, preserves
cumulative fills and unknown outcomes, and invalidates account binding on
authentication failure. It is not composed into local application startup.
No live-money mode or adapter exists.

See `../implementation/MIGRATION.md` for all 18 review findings mapped to changes,
`ARCHITECTURE_REVIEW.md` for independent findings and regression evidence, and
`../../planning/BACKLOG.json` for task-level status and owned paths.

## Decisions and material limits

- SQLite's standard-library API is the operational store. One versioned aggregate,
  unique receipt indexes and an append-only journal give this local single-writer
  MVP one atomic financial transaction boundary. SQLAlchemy was not needed for
  that boundary; the old ORM is excluded from the installed execution package.
- The actual configuration uses a strict flat TOML schema. Historical nested
  profile examples remain under `docs/implementation/design_profiles/` and are
  not runtime inputs. The current CLI deliberately exposes fixed safe defaults.
- The local app has no paper-arming or credential-entry route. Real paper preflight
  remains blocked without independently verified settled-cash, calendar, asset,
  quote and account evidence. Total broker cash is not proof of settled cash.
- Ambiguous ownership, manual account activity and accounting corrections persist
  as recovery latches. An automated operator-resolution workflow is not supplied;
  these conditions must not be cleared through an ordinary resume control.
- The aggregate, event receipts and journal grow with activity. Per-symbol strategy
  history has an explicit 10,000-bar cap. Multi-account scale, long-term archival
  migrations and indefinite unattended operation are not claimed.
- The synthetic calendar is invented and finite. Actual exchange holidays, feed
  entitlements and market behavior have not been validated through an account.
- Linux and the successful hosted arm64 CI results do not establish behavior on the
  user's physical M4. Native installation, sleep/wake, keyboard/browser checks,
  CPU/memory pressure and reboot behavior are listed in `../mac/LOCAL_APP.md`.
- Robinhood integration, Tauri packaging, external models, SaaS hosting, live
  trading, margin, shorts, derivatives and crypto remain outside the accepted
  offline MVP scope. No real-money readiness or profitability claim is made.
