# APP lane implementation handoff

## Owned changes

FastAPI local API, browser-independent LocalService, offline CLI, React/TypeScript
dashboard, API/control/lifecycle/CLI tests, actual-engine Playwright scenarios,
a disposable browser-test server, native Mac preflight and operating runbook.
No account endpoint, broker connector, credential file, real order, paper order,
global configuration, persistent installation or remote publication was used.

The service is deliberately SIMULATED / SYNTHETIC only. It composes the actual
Engine and ReplayRunner and persists the replay cursor/source through Engine
commands. Every existing-state restart stops dispatch and pauses replay. Graceful
shutdown also stops and checkpoints. The watchdog's simulation resume event
preserves stop/loss/integrity semantics and requires explicit ready resume.

Research and backtests are operational. Fixed DATASET_SUMMARY jobs receive only
already-observed service-owned synthetic bars through BoundedResearchQueue.
Isolated backtests launch the actual Engine in a separate namespace/process,
with a fixed default config and at most 180 bars per symbol. Both support bounded
work, persistent job receipts/status, cancellation and truthful interrupted/error
states. Each category allows one concurrent job and 20 jobs per UTC day; each
job has a 120-second limit. No external model or generated code is executed.
The job subprocess environment is constructed from an allowlist without broker
or model secrets. This is credential isolation, not an OS hostile-code sandbox.

## Additive public interface

Approved simulation-only `resume_normal` joins the operator allowlist. API
callers must provide a current `expected_state_version` to resume normal,
resume reductions, resume strategies or start replay. Equal command receipts
are idempotent; changed payloads under the same ID conflict. Stops require no
version and remain available when other controls are stale.

- `GET /api/health`, `GET /api/snapshot`: actual service/engine state.
- `POST /api/commands`: narrow `{name,payload}` operator allowlist only.
- `GET /api/research`, `GET /api/backtests`: actual persistent local job state.
- `POST /api/research/commands`, `POST /api/backtests/commands`: fixed
  `{action:"start",payload:{command_id}}` or
  `{action:"cancel",payload:{command_id,job_id}}`.

All mutation needs an exact allowed Origin, strict loopback Host and fresh
per-process `X-DQ-Control-Token`. Bodies are limited before full buffering, both
by Content-Length and a bounded streaming reader. No fixture/propose/deliver,
paper arming, arbitrary code/data/configuration, or live endpoint is exposed.
Production CLI generates its token randomly, prints a URL fragment, binds
127.0.0.1, suppresses access logs, and ignores proxy-header rewrites. React removes
the fragment and holds the token only in memory. No browser storage contains it.

CLI functions: doctor, demo, serve, replay, backup. Root owns `__main__.py` and
console-script metadata. CLI uses the safe built-in flat defaults and persisted
validated config; it intentionally does not expose arbitrary HTTP configuration.
The current CLI has no `--config` flag. Engine's validated flat TOML loader is a
separate trusted composition interface.

## Validation evidence

Executed on Linux x86_64, Python 3.12.14, using a temporary source overlay of the
actual core/data/app modules because these branches were developed in parallel.
No stub Engine or separate reference trading implementation was used.

- API/control/lifecycle/CLI suite: **42 passed**. Includes Host/Origin/token,
  private-command denial, bounded request bodies, stale resume, idempotency,
  browser-independent worker progress, persistent restart gates, sleep watchdog,
  SQLite WAL backup/restore, observed-only research and an isolated actual-engine
  720-event backtest with confirmed simulated fills plus cancellation.
- TypeScript strict checking and Vite production build: **passed**.
- Ruff on owned Python code and tests with root configuration: **passed**.
- Playwright discovery: **2 scenarios collected** using the real production
  engine/service, never a mocked API.
- Browser execution: **NOT_RUN**. The present /usr/bin/chromium is a launcher
  whose /usr/lib/chromium/chromium binary is absent. A project-scoped Playwright
  Chromium download returned HTTP 403 from cdn.playwright.dev and retries were
  stopped. Neither browser scenario reached its first action.
- Mac mini M4/macOS arm64/native browser/sleep/reboot/resource pressure:
  **NOT_RUN**. The read-only preflight correctly reported Linux and no native
  target validation. The operating runbook gives the exact remaining checks.

Integration commands after core/data merge:

```sh
uv run --frozen pytest tests/api -q
npm run build --prefix apps/web
cd apps/web
DQ_TEST_PYTHON=../../.venv/bin/python npm run test:e2e
```

Set DQ_CHROMIUM_PATH only when using a verified installed browser; otherwise
Playwright uses its provisioned browser. Root CI should provide an absolute
DQ_TEST_PYTHON path. The browser test server has a known token solely for
explicit `--test-only` automation, temporary state, and loopback binding.

## Operating details and remaining limits

The browser chart shows observed equity in that browser session; it does not
pretend to be a complete persisted performance curve. The ledger/orders are
persistent. Separate strategy pause, dispatch stop, cancel requests and closing
intents are described accurately in the UI. Stale connection state is conspicuous.
Synthetic performance is labeled and never presented as market evidence.

The replay uses fixed synthetic sessions and no external data. Long scheduling
gaps above 30 seconds or wall/monotonic divergence above 10 seconds trigger the
watchdog. Very short sleeps are not claimed to be detected. Terminal/session
shutdown can stop the service; there is no LaunchAgent or unattended-up-time claim.

SQLite backup covers the trading ledger/replay state. Job history is in the
sibling analysis/analysis.sqlite; immutable experiment artifacts are under
analysis/<job_id>/engine. Preserve that directory after shutdown when a full
research archive is desired. The ledger backup alone does not include those files.
No backup stores an armed paper session or credentials.

Frontend manifests/locks and node_modules belong to root. Only frontend source,
index, TypeScript/Vite/Playwright configs and tests are committed in this lane.
Build outputs and attempted browser traces are not source deliverables.
