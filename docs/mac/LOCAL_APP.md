# Run the implemented local app on the Mac mini M4

This runbook describes the implemented FastAPI service, React dashboard and
production simulation engine. Native Mac validation still needs to run on the
actual Mac mini. Hosted CI has verified locked dependency installation, all 221 Python tests and
Ruff on native macOS arm64. Both actual-service browser tests passed on hosted
Linux Chromium. These results do not measure the physical M4's memory headroom,
sleep behavior or reboot uptime. RAM, free disk and installed macOS versions
must still be measured. See ../verification/CI.md for exact job evidence.

## 1. Check the machine without changing it

From the project checkout, use the Python interpreter intended for the project:

```sh
python3 scripts/dev/mac_preflight.py
```

The report reads platform, architecture, free disk space, installed command
versions, and, on macOS, CPU and memory. It does not inspect environment values,
credential files, accounts or global configuration. Missing tools are reported.
`native_target_detected` requires Darwin and arm64. Rosetta/x86_64 does not pass
that check. A positive preflight is not a lifecycle test.

Use project-local dependency installation with the committed lockfiles. With
compatible native Python and Node already available:

```sh
uv sync --locked --extra research --group dev --python 3.12
npm ci --ignore-scripts --no-audit --no-fund --prefix apps/web
npm run build --prefix apps/web
uv run --locked python -m dobar_quant doctor --state-dir data/mac-local
```

The Python project declares its supported version range; the frontend manifest
specifies Node. Resolve missing runtimes deliberately. No script in this change
installs a global interpreter, LaunchAgent, login item or model.

## 2. Start the actual local dashboard

```sh
uv run --locked python -m dobar_quant demo --state-dir data/mac-local
```

Open the private `http://127.0.0.1:8765/#token=...` URL printed by this process.
The URL fragment supplies a new per-process token. The page immediately removes
it from the address and retains it only in memory. Reloading requires the same
printed URL or manually entering the token; a service restart creates a new one.
The token is not a brokerage key. API responses and access logs do not publish it.

Expect **SIMULATED / SYNTHETIC**, $10,000.00 initial simulated cash in a fresh
namespace, paused replay, and no connected broker. XONE and XTWO are invented
instruments. No broker or external model credentials are needed or read. The
local HTTP interface has no broker arming, price injection, arbitrary order,
configuration, code execution or live-mode route.

Click **Run replay** or **Advance 100 events**. An event is either an opening
observation or a completed bar, not a minute of wall-clock trading. The first
100 completed bars per symbol warm the two versioned strategies. A decision and
its eligible fill occur at separate causal events. The default dataset has
180 bars per symbol, with exact cash, fees, reservations, fills and journal entries.

The service owns progress. Closing a browser tab or the ChatGPT/Codex window
does not stop an already-started service process. Keep the terminal process
running. Closing that terminal, logging out, rebooting, or turning off the Mac
can stop it. There is no persistent installer or promise of unattended uptime.

## 3. Use the controls according to their actual effect

| Control | Recorded effect |
|---|---|
| Pause replay | Stops synthetic input advancement; state remains persisted. |
| Pause strategies | Stops new strategy proposals; existing orders retain their states. |
| Stop new orders | Persists a dispatch stop, including new closing orders. Working orders may still fill. |
| Cancel open orders | Requests cancellation; reservations remain until an authoritative terminal result. |
| Close positions | Creates eligible closing intents; positions change only after fills. The stop gate can refuse it. |
| Resume reductions only | Requires current readiness and clears the operator stop only for verified position reductions. |
| Resume normal simulation | Requires current readiness and refuses active entry/recovery latches. Simulation only. |

Pausing replay also pauses simulated fill opportunities. Eligible fills need
later input events. Cancellation uses the simulator outbox immediately and works
while replay is paused or the finite dataset is complete; inspect the resulting
terminal order state and released reservation. The paper adapter still treats a
provider cancellation acknowledgement as pending until terminal evidence arrives.
At dataset completion, remaining working orders are not invented fills. Use
Cancel open orders to resolve them locally without fabricating future prices.

A restart opens the existing database with replay paused and a persistent new
order stop. The dataset identity, cursor and balances survive. If no completed
observations exist yet, advance a few events under the stop before requesting a
ready simulation resume. Loss or integrity latches are not cleared by a UI
resume, browser refresh or process restart.

Research can summarize only already-observed bars in a credential-free fixed
worker. Backtests run the actual Engine in a separate database, with at most
180 bars per symbol, one worker, a 120-second deadline and a 20-job daily cap.
They persist the source/configuration/dataset hashes, seed, trial count,
assumptions, manifest and result. The fixed verification does not claim held-out
market evidence. Canceled, interrupted, timed-out or failed jobs remain labeled.
No analysis job can change the active strategy, limits or ledger.

## 4. Verify lifecycle on the Mac

Record the commit, lockfile hashes, measured architecture, RAM, free disk and
macOS version with actual results for the following cases:

1. Start an empty namespace without account/model credentials. Run through the
   warmup and inspect real simulated orders and both strategy versions.
2. Start replay, close the browser, wait briefly, then reopen the session URL.
   The event cursor should have advanced in the service.
3. Stop new orders. Pause and resume strategies separately. Verify that resuming
   strategies does not clear the persistent operator stop.
4. Quit the service with Control-C and reopen the same namespace. Confirm the
   cursor, cash, positions and journal survive, replay is paused, and the new
   process requires its own control token and an explicit safe resume.
5. Start a second process against the same state directory. It should refuse
   database ownership rather than run a duplicate loop.
6. Sleep and wake the Mac during replay. A detected long scheduling gap or wall
   clock discontinuity pauses replay, pauses proposals and persists an operator
   stop. Review health and explicitly resume only after readiness. Very short
   sleeps below the watchdog thresholds are not claimed as detected.
7. Start a bounded backtest and confirm operator controls remain responsive.
   Record memory pressure and CPU behavior on the actual hardware.
8. Verify backup restoration using a new namespace. Restored state must not
   start replay or acquire a paper authorization.

The watchdog detects a monotonic scheduling gap over 30 seconds or wall-clock
versus monotonic divergence over 10 seconds. It runs when the process can run;
local protections cannot execute while the Mac is asleep or off. This app
serves synthetic simulation only, so waking does not contact an account.

## 5. Back up and restore

While the service is running or after a clean stop:

```sh
uv run --locked python -m dobar_quant backup --state-dir data/mac-local backups/mac-local.sqlite
```

The command uses SQLite's consistent online backup API and includes committed
WAL state. It refuses an existing destination, verifies database integrity and
reports a SHA-256 digest. It does not open a second trading engine or reinterpret
the ledger.

For a restore, stop any service using the target namespace, create a new empty
state directory, and copy the backup to its `engine.sqlite` filename. Start the
service with that directory. The replay's seed/source metadata reconstructs the
same deterministic dataset; changing `--seed` or `--bars` for existing state is
refused. Keep the original database until the restored balances and cursor are
verified.

The ledger backup contains engine state and replay provenance. Analysis job
history and immutable experiment files live in the sibling `analysis/` directory.
To preserve those as well, stop the service and copy that directory alongside
the consistent ledger backup. A ledger backup alone does not claim to include
research artifacts. No credential files belong in either backup.

## 6. Development and validation

Build and test against the actual integrated source:

```sh
uv run --locked pytest tests/api -q
npm run build --prefix apps/web
```

For live frontend development, start the API with the explicitly allowed Vite
origin, then run Vite in another terminal:

```sh
uv run --locked python -m dobar_quant serve --state-dir data/mac-dev --dev-origin http://127.0.0.1:5173
npm run dev --prefix apps/web
```

Use the token printed by the API in the Vite page. The Vite server proxies `/api`
to loopback. Production serves the compiled assets from the same loopback
origin and does not enable external CORS.

The Playwright suite launches a disposable real-engine service, never a mocked
API. Use an installed compatible browser, or an explicitly provisioned project
browser. `DQ_CHROMIUM_PATH` optionally selects its executable;
`DQ_TEST_PYTHON` selects the project Python. The test-only server uses a known
automation token and disposable state. It is not the production entry point.

```sh
cd apps/web
DQ_TEST_PYTHON=../../.venv/bin/python npm run test:e2e
```

Native browser, dependency and lifecycle results must be recorded separately
from Linux evidence. Optional brokerage preflight or any paper-account exercise
requires a later explicit task. This dashboard has no account connection action.
