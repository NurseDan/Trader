# Dobar Quant / Trader

A local trading simulation workbench for a Mac mini M4. The application uses two
deterministic strategies, one durable portfolio and order engine, and a React
and TypeScript dashboard served from `127.0.0.1`.

**The runnable application is offline SIMULATED mode with invented SYNTHETIC
data. It needs no brokerage credentials, models, subscription or open chat.**
The optional Alpaca adapter is restricted to paper endpoints and is not wired
into the local application's startup or HTTP controls. There is no real-money
execution mode.

This branch implements the reviewed MVP against original commit
`ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0`. The former hourly trading loop and
unsafe legacy execution entrypoints have been retired. See
[implementation evidence](docs/verification/IMPLEMENTATION.md),
[migration decisions](docs/implementation/MIGRATION.md), and the
[Mac runbook](docs/mac/LOCAL_APP.md) for current scope and verification limits.

Verification includes **221 passing Python tests on Linux and native macOS arm64**,
plus **two passing real-service Chromium scenarios**. The physical Mac mini M4
still needs its own installation and sleep/wake checks. [Exact CI evidence](docs/verification/CI.md).

## Start on the Mac

Use a native arm64 terminal and Python environment. The locked development
baseline is Python 3.12, Node 24 and uv 0.13.9. Installation downloads packages;
the running simulation does not fetch market data or models.

From the checked-out repository:

```bash
uv sync --locked --extra research --group dev --python 3.12
npm ci --ignore-scripts --no-audit --no-fund --prefix apps/web
npm run build --prefix apps/web
uv run --locked dobar-quant doctor
uv run --locked dobar-quant demo --state-dir data/dobar_quant
```

Open the private `http://127.0.0.1:8765/#token=...` URL printed in that terminal.
The fragment contains the session's control token. Keep that local URL private;
it is not a broker credential. The browser holds the token in memory, removes
it from the address bar, and sends it only in the local control request header.
A new service process creates a new token.

Choose **Run replay** to advance the synthetic timeline. The service owns the
replay worker, so closing a browser tab does not stop an active run. Stop the
terminal process with Ctrl-C when finished. No background login item, LaunchAgent,
container, Docker service, external model server or persistent Mac installer is
created by these commands.

A restart preserves durable account state and establishes a stop. Review the
state, use the explicit simulation resume control, then restart replay. A changed
dataset or policy requires a separate state directory. Do not delete state files
to clear a risk latch.

### Command-line replay

```bash
uv run --locked dobar-quant replay --state-dir data/example_replay
uv run --locked dobar-quant backup --state-dir data/example_replay backups/example.sqlite
```

The replay command reports actual local fills, cash, positions, gate state and
provenance. It does not contact a brokerage. A second invocation on the same
state directory requires an explicit `--resume` if a persistent stop exists.
Use `--events 40` for a bounded partial run, `--bars 180` for bars per symbol and
`--seed 7` for deterministic generation. The default demo has 180 bars for each
of the invented symbols `XONE` and `XTWO`.

`doctor` reports the machine it actually runs on. A Linux development pass or an
arm64 CI pass is not evidence that the user's physical M4 sleep/wake, RAM, disk
or installation has been tested.

## What the application does

| Component | Behavior |
| --- | --- |
| Market events | Completed five-minute bars with explicit start, end, availability, receipt, source, feed, adjustment, snapshot and revision identities |
| Strategies | Versioned trend breakout and filtered mean reversion rules; at least 100 completed bars before evaluation |
| Portfolio | One shared account authority, strategy ownership, exact decimal money, settled and unsettled cash, pending commitments and position limits |
| Orders | Durable intent, reservation and outbox before dispatch; stable client IDs; partial fills, cancel races, unknown outcomes and restart reconciliation |
| Simulation | Causal next eligible opening events, modeled latency, limit checks, adverse slippage, hypothetical fees and prior observed volume participation |
| Risk | Persistent stop/loss/recovery states; fresh data and readiness checks; entry limits distinct from verified reductions |
| Storage | SQLite WAL, transactional state, integrity checks, append-only balanced journal, idempotent events and commands, process/account ownership locks |
| Dashboard | Portfolio, orders, risk and health state, provenance, timeline, replay and safety controls, research jobs and isolated backtests |
| Research | Immutable hashed Parquet snapshots, fixed DuckDB summaries, chronological splits, separate future labels and training-only scaling |
| Jobs | Fixed local research tasks and isolated same-engine backtests, with bounded concurrency, cancellation, deadlines and no external model calls |

The synthetic calendar is finite and explicitly invented. It is not a
production exchange holiday calendar. A real-data composition must supply a
versioned authoritative session calendar and eligible assets. Unknown sessions,
missing or malformed data, and unavailable broker state are not silently filled
in or replaced with a different provider.

### Versioned example policy

These are software test defaults, not personal investment allocations:

| Limit | Default |
| --- | --- |
| Initial simulated cash | $10,000 |
| Strategy target / maximum instrument weight | 10% / 10% |
| Maximum one-order weight | 5%, including the configured reserve treatment |
| Maximum gross exposure / per-strategy budget | 50% / 25% |
| Maximum positions / open orders | 5 / 5 |
| New intents per session | 20 |
| Daily-loss / drawdown latch | 1% / 5% |
| Maximum spread | 30 basis points |
| Paper quote age / receipt age | 2 seconds / 2 seconds |
| Simulation slippage / hypothetical fee | 5 / 1 basis points per side |
| Simulation participation | 1% of previously observed volume |

The allocator reaches an allowed 10% target through separately admitted orders
that each respect the 5% cap. It accounts for fills and pending commitments when
computing a later residual. It never treats an acknowledgement as a fill.
Loss thresholds act on observed state. Gaps, outages and already-working orders
can move exposure before a system can react.

The actual flat Python configuration example is
[`config/simulation.toml`](config/simulation.toml). The local CLI exposes a fixed
offline composition; configuration is not editable over HTTP. Older nested
profiles are retained as historical design examples, clearly separated from the
runtime schema.

## Controls have different effects

| Control | Effect |
| --- | --- |
| Pause strategies | Pauses new strategy evaluation; does not imply working orders were canceled |
| Stop new orders | Persists a hard stop on new dispatch, including newly requested exits |
| Resume reductions only | Allows verified risk-reducing orders under the remaining gates |
| Cancel open orders | Requests cancellation; actual terminal events determine released reservations |
| Close positions | Requests verified reductions through the same allocator and order engine |
| Resume normal simulation | Explicit state-version-checked resume; cannot clear unresolved risk or recovery requirements |
| Pause replay | Stops synthetic time advancement; distinct from order authorization |

The local app exposes no arbitrary order submission, broker arming, credential
entry, event injection, file upload, arbitrary SQL, generated-code execution or
network endpoint override. Host, Origin, session token, JSON shape, body-size,
state-version and idempotency checks protect local control routes. These controls
are not a sandbox against a malicious local OS user with access to the same
account and files.

## Paper adapter boundary

`dobar_quant.brokers.alpaca_paper` uses the official `alpaca-py` SDK, installed
only with the optional `paper` extra. Its capabilities are tested with SDK models
and fake transports. It constructs `TradingClient(paper=True)` and checks final
REST destinations. It rejects redirects, proxies, non-paper trading origins,
unsupported mutations and invalid order shapes. HTTP requests have finite
timeouts and no automatic submit retries. Its WebSocket implementation rejects
redirects before authentication and disarms on every stream termination.

Supported MVP order shape is long, whole-share U.S. equity, simple DAY limit
orders. Market-data requests explicitly select IEX five-minute raw bars and use
bounded pagination. This is not a claim of consolidated-market coverage or a
verified account entitlement.

No startup reads environment credentials. A trusted, separately authorized
composition must explicitly grant account reads and authorize each paper write.
Account, assets, clock, calendar, quotations, existing orders, positions and
settled-funds evidence must reconcile before scoped arming. The SDK cash field
is not treated as proof of settled cash. A submit timeout remains an unknown
outcome with its reservation held until authoritative reconciliation.

**No connected broker account or hosted paper trade has been exercised for this
implementation.** The local application cannot turn that boundary on. Robinhood
is documented as a possible later official integration, with no runnable adapter.
Tauri packaging, live trading, margin, shorts, options, crypto, SaaS deployment
and external LLM services remain outside this MVP.

## Verification and development

Install the optional SDK for its offline model and transport tests:

```bash
uv sync --locked --all-extras --group dev
DQ_ACCEPTANCE_DRIVER=production_driver:create_driver uv run --locked python -m pytest -q tests
uv run --locked ruff check src/dobar_quant
npm run build --prefix apps/web
npm run typecheck --prefix apps/web
```

The supplied 36-case acceptance suite is retained unchanged and is bound to the
actual Engine through `tests/acceptance/production_driver.py`. Additional tests
cover data, exact strategies, research, storage faults, paper adapter contracts,
legacy quarantine, the API and service lifecycle. Python test fixtures reject
external socket connections and remove credential-like environment variables.
SDK requests go through in-memory fake transports.

Browser integration tests start the real local service and use the compiled
React app. They require a Playwright Chromium installation:

```bash
cd apps/web
npx playwright install chromium
DQ_TEST_PYTHON=../../.venv/bin/python npm run test:e2e
```

CI runs the Python suite on Linux and macOS arm64, plus a Linux browser job.
[Verification evidence](docs/verification/IMPLEMENTATION.md) records which jobs
and environments actually passed, failed or could not run. No missing test is
reported as a pass.

### Layout

| Path | Purpose |
| --- | --- |
| `src/dobar_quant/engine.py` | Single account, risk, order and event authority |
| `src/dobar_quant/storage.py`, `locks.py` | Durable storage and ownership |
| `src/dobar_quant/data/`, `strategies/` | Pure versioned data and strategy rules |
| `src/dobar_quant/brokers/` | Optional guarded Alpaca paper and data boundary |
| `src/dobar_quant/research/` | Replay, immutable datasets, experiments and jobs |
| `src/dobar_quant/api.py`, `service.py`, `cli.py` | Local service and operator surface |
| `apps/web/` | Local React and TypeScript dashboard |
| `tests/` | Acceptance, fault, contract, data, research, safety and API tests |
| `planning/`, `.codex/agents/` | Three implementation lanes, eight development role templates and handoffs |
| `docs/implementation/` | Historical repository review, requirements and migration |
| `docs/verification/` | Current implementation evidence and limitations |

The original `src/alpaca` package was renamed `src/legacy_alpaca` to prevent it
from shadowing the official SDK. Legacy execution paths fail explicitly;
they are not alternate entrypoints. Remaining old research source is retained
for reference and excluded from the installed product package.
