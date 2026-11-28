# Trader repository audit for Dobar Quant

> Historical review and implementation specification, recorded November 27, 2026.
> The user subsequently authorized implementation. Current behavior and test evidence
> are in the repository README, MIGRATION.md and ../verification/IMPLEMENTATION.md.
> Review-time statements about proposed work or unrun tests describe the original baseline.

Review date: November 27, 2026, America/Chicago. Repository: https://github.com/NurseDan/Trader. Default branch observed: `claude/trading-bot-automation-01YJ9u6ZrSCXWqE1vJJGR5kh`. Reviewed commit: `ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0` (commit date December 7, 2025). The repository metadata's later pushed timestamp must not be substituted for this commit date.

## Assessment

Use the existing repository as a source of components and module boundaries, not as an already functioning Dobar Quant execution engine. It contains 35 tracked files, including 30 Python files. The inspected tree has no `tests/` suite, frontend, API routes, agent configuration, task registry, schema migrations, lockfile, CI workflow, order state machine, or recovery outbox. `requirements.txt` lists FastAPI and pytest, but listing packages does not implement those features.

The prior `CODEX_KICKOFF.md` and `START_MVP.md` describe a separate Dobar Quant plan and offline prototype. Neither `dq_mvp` nor that prototype's files are in this pinned Trader tree. Their claimed runtime tests cannot be attributed to Trader. The original long-form plan chooses completed five-minute bars, a trend-breakout strategy and filtered mean reversion, long whole-share stock/ETF positions, one shared allocator/risk/ledger service, SIMULATED plus SYNTHETIC defaults, a local React dashboard, optional later Alpaca paper, and an intended later Robinhood connector. Trader instead runs a daily-data multi-signal strategy through an hourly polling executor. The user clarified that the target is a Mac mini M4; its actual RAM, macOS and installed tool versions still require local preflight. The legacy dependency pins have not been validated on that machine.

No repository module or entrypoint was imported or run. No broker account or API was contacted. No repository file was changed. Verification consisted of static source review, AST parsing, and two isolated calculation probes described below.

## Reuse map

| Existing component | Reusable portion | Required treatment |
| --- | --- | --- |
| `src/alpaca/client.py` | Existing official `alpaca-py` wrapper shape; account, positions, market/limit orders, bars and quote concepts | Replace unsafe routing and error semantics; add typed paper adapter, explicit feed, SDK response normalization, client-order correlation, state recovery. It already imports `alpaca-py`; this is not a migration from a legacy-only implementation. |
| `src/data/data_manager.py` | OHLCV normalization intent, indicator/return/volatility helpers, caching interface | Inject data provider and clock; completed five-minute bars; typed quality errors; no silent source fallback; immutable versioned Parquet; freshness/provenance metadata. |
| `src/data/database.py` | SQLAlchemy/SQLite familiarity; signal, sentiment and research read-model concepts | New versioned schema for intent/reservation/outbox/fills/journal/latches; explicit mode/account/strategy IDs. Existing Trade table is not a financial ledger. |
| `src/risk/risk_manager.py` | Named risk checks and sizing concepts; elementary price threshold formulas | Replace capital/exposure semantics, typed finite validation, persistent loss latches and reduction logic. Do not reuse approval function unchanged. |
| `src/backtesting/backtest_engine.py` | Return/drawdown reporting ideas and result presentation | Replace its execution loop with the exact shared replay/forward engine. Its current results do not validate `AITradingStrategy`. |
| `src/ml/feature_engineering.py` | Past-only price/volume/rolling-feature ideas | Correct target bug, missing/finite checks, horizon units, chronological purging and feature versions. Use for later research, not initial execution authority. |
| `src/ml/models.py` | Model/scaler packaging and chronological split concepts | Optional extra dependencies; bounded worker; manifest/hash/versioned artifacts; no synchronous training in execution loop; fix dataset construction first. |
| `src/news/`, `src/social/`, `src/sentiment/` | Provider normalization and research evidence collection ideas | Optional credential-scoped research jobs with source timestamps, deadlines, budgets and no broker access. No synchronous dependency of risk/fill handling. |
| `src/utils/logger.py` | Rotating operational and trade logs | Initialize explicitly; redact secrets; structured event/intent IDs; UTC timestamps; keep logging distinct from ledger. |
| `main.py`, scripts and README | Familiar commands and entrypoint | Replace entrypoint semantics with simulation-first commands; reject live mode; make help/doctor offline; update documentation only after verified behavior. |

## Confirmed defects and safety-critical gaps

### T01. The safety default exists only at one call site

`LiveTrader.__init__` sets `dry_run=False` at [live_trader.py L20-L37](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/trading/live_trader.py#L20-L37). Direct callers therefore get an order-submitting object. However, [main.py L107-L138](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/main.py#L107-L138) defaults `dry_run=True` and assigns it at line 127 before status/loop invocation; the CLI passes `dry_run=not args.live` at line 230. It would be inaccurate to claim the normal CLI defaults to submitting orders.

The CLI `--live` flag controls whether the wrapper submits orders; it does not select the actual broker environment. Broker environment comes separately from `TRADING_MODE`. Thus `--live` with `TRADING_MODE=paper` submits paper orders, and logging calls that mode LIVE. Replace the two loosely coupled controls with a validated execution mode and a separate explicit paper session state. Default constructor and every write method must enforce the same rule.

### T02. Any nonexact paper value selects the live SDK route

[client.py L22-L34](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/alpaca/client.py#L22-L34) constructs `TradingClient(paper=config.trading.trading_mode == "paper")`. [config.py L57-L62](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/utils/config.py#L57-L62) types trading mode as unrestricted `str`. `Paper`, `paper `, `live` or any typo therefore produce `paper=False`. This selects the live endpoint; successful real execution would still require valid live credentials and a submitted order.

`ALPACA_BASE_URL` exists in [config.py L11-L18](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/utils/config.py#L11-L18) and `.env.example`, but is never passed to `TradingClient`. Setting it to the paper URL does not override the boolean route. The new paper adapter must hardcode `paper=True`, prohibit override URLs, validate the actual request origin at the transport boundary, and reject live mode before constructing a client. A read-only client must not expose SDK write methods.

### T03. Exposure-reducing exits can be rejected by entry limits

[risk_manager.py L129-L172](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/risk/risk_manager.py#L129-L172) applies dollar size and concentration limits to all sides, then adds `trade_risk` to existing portfolio risk even for a sale. Stops and close-all route through this same function via `execute_trade` ([live_trader.py L216-L246](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/trading/live_trader.py#L216-L246), [L271-L286](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/trading/live_trader.py#L271-L286)).

Isolated probes confirmed that a sale of a $1,500 holding is rejected by the $1,000 entry cap, and selling $900 when the existing calculated risk is 2% is rejected because the function computes 2.18% risk. Use a separate verified reduction path. Enforce holdings and pending sell reservations so reductions cannot become shorts, but do not reuse additive entry exposure math.

### T04. Unknown broker state is represented as an empty account

`get_positions()` returns `[]` for all errors at [client.py L51-L69](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/alpaca/client.py#L51-L69); `get_position()` returns `None` for every error at [L71-L86](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/alpaca/client.py#L71-L86); `get_orders()` returns `[]` on errors at [L183-L212](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/alpaca/client.py#L183-L212). An authentication or network failure can consequently appear as no holding, no orders, or zero risk. Distinguish a documented absent-position response from transport/authentication failures. Unknown state must block new exposure and trigger reconciliation.

The market clock check catches every exception and proceeds at [live_trader.py L177-L185](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/trading/live_trader.py#L177-L185). Missing calendar/clock state must close the admission gate, not imply the market is open.

### T05. Submission is neither durable nor recoverable

[live_trader.py L62-L100](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/trading/live_trader.py#L62-L100) submits first, then writes a trade record. A crash/database error after broker acceptance leaves no local intent. Market and limit requests contain no `client_order_id`; the wrapper returns `None` after any submission exception ([client.py L88-L171](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/alpaca/client.py#L88-L171)). A response timeout does not establish rejection.

There is no durable intent key, capital reservation, dispatch outbox, UNKNOWN state, recovery lookup, startup reconciliation, or single-authority process lock. Persist intent, reservation and outbox in one transaction before submission; reserve on ambiguous outcomes; reconcile broker evidence before retrying. Do not promise exactly-once network delivery.

### T06. Submission acknowledgements are recorded as executions

The saved `price` is a pre-submit quote midpoint, and saved `quantity` is requested size, not fill size ([live_trader.py L87-L104](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/trading/live_trader.py#L87-L104)). The wrapper strips filled quantity/average price and event information. No trade-update subscription or fill reconciliation updates the record.

Cancellation logs say cancelled immediately after a cancellation request returns ([client.py L173-L181](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/alpaca/client.py#L173-L181)); close methods similarly report closed after the request returns ([L280-L298](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/alpaca/client.py#L280-L298)). Model request acceptance, broker order state, fills and final cancellation separately. Late and partial fills must be idempotent ledger events.

### T07. Dry run is a log substitute, not an offline simulator

The dry-run branch creates `dry_run_<integer Unix second>`, labels the result filled immediately, and inserts it into the same trade table ([live_trader.py L63-L100](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/trading/live_trader.py#L63-L100)). Multiple dry-run trades in one second can violate the unique `order_id` constraint in [database.py L17-L31](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/data/database.py#L17-L31). No synthetic cash, holdings, reservations, fees or execution delay are modeled. Position checks still query the brokerage, so a fictional fill is not reflected in the next decision's holdings.

The entrypoint constructs Alpaca clients and calls account status even in dry-run. Config requires broker credentials at import. Add a genuine broker-free simulated adapter and separate execution mode to all persisted records. Do not import the legacy stack for offline bootstrap.

### T08. The risk checks omit shared committed exposure

The concentration check uses this order's value, not existing position plus pending buys. The checker uses broker buying power, not a shared cash and reservation budget. It does not check open orders, sell reservations, gross exposure, five-position MVP limit, daily loss, drawdown latch, session restriction, asset eligibility, account blocks, or settled cash. `max_sector_exposure=0.3` is declared but unused. Existing defaults of 10 positions/15% single-position and fixed $1,000 size differ from the Dobar Quant baseline.

Validate positive finite price and integer positive quantity, exact side/order type, eligible assets, cash-only policy and signed exposure changes. The public methods currently accept arbitrary side strings; anything other than `buy` maps to SELL in [client.py L97-L105](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/alpaca/client.py#L97-L105). Invalid time-in-force strings map to GTC. Reject invalid inputs instead of choosing defaults.

### T09. The interval setting is not the strategy timeframe

The outer loop defaults to 60 minutes ([main.py L197-L201](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/main.py#L197-L201), [live_trader.py L159-L209](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/trading/live_trader.py#L159-L209)). Historical data defaults to `1Day` ([data_manager.py L50-L71](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/data/data_manager.py#L50-L71)). Changing `--interval 5` does not create a five-minute-bar strategy.

Stops and takes are local polling checks run once per iteration, not resting broker stop orders. They are suspended while the market is closed, during every long sleep, and while sequential model/news analysis runs. A Mac sleep pauses them too. Use independent broker-event handling and a completed-bar scheduler; a control or fill must not wait for strategy calculations. Do not describe local price thresholds as broker-held protection.

### T10. Three signal paths currently call an invalid API

`DataManager.get_historical_data` accepts `symbol,start,end,timeframe,use_cache`, not `days_back`. Yet [ai_strategy.py L139](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/strategy/ai_strategy.py#L139), [L184](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/strategy/ai_strategy.py#L184), [L287](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/strategy/ai_strategy.py#L287), [risk_manager.py L196](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/risk/risk_manager.py#L196), and [quick_start.py L34](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/scripts/quick_start.py#L34) pass that keyword. Signal exceptions are caught and converted to neutral scores; volatility falls back to 0.02; quick_start's call propagates its TypeError.

With ML, technical and volume scores zeroed, intended bounded sentiment can contribute only ±0.25, below the ±0.3 recommendation thresholds. This can produce a superficially healthy loop that never generates actionable recommendations. Replace silent degradation with data/component health states. The initial two deterministic MVP strategies should not depend on these legacy paths.

### T11. The ML weight does not match the analysis key

[ai_strategy.py L47-L52](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/strategy/ai_strategy.py#L47-L52) defines `ml_prediction`, while [L99-L102](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/strategy/ai_strategy.py#L99-L102) stores score as `ml`. `_combine_signals()` looks up the weight key at [L318-L338](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/strategy/ai_strategy.py#L318-L338), so the ML contribution is zero even after fixing data retrieval. Confidence here is an uncalibrated score heuristic, not an estimated probability of profit.

### T12. Feature target construction removes every training row

[feature_engineering.py L99-L131](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/ml/feature_engineering.py#L99-L131) creates volatility targets for horizons 1, 5, 10. `rolling(1).std()` uses sample standard deviation and is NaN for every one-observation window. The subsequent DataFrame-wide `dropna()` therefore drops all rows whenever targets are included. Both training methods include targets ([models.py L73-L107](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/ml/models.py#L73-L107), [L237-L262](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/ml/models.py#L237-L262)). An isolated pandas probe reproduced zero surviving rows.

After correcting this, train/test boundaries also need horizon-aware purging: current chronological `shuffle=False` splits do not remove training labels that reference the test period. The scaler is fit to training rows only, which is reusable. Do not describe it as scaler leakage. Features named `5d` actually mean five rows, so their names/semantics must change when bars are five minutes. Preserve dataset, adjustment, training cutoff and model versions.

### T13. Backtests use another strategy, unrealistic timing and another risk model

[backtest_engine.py L58-L103](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/backtesting/backtest_engine.py#L58-L103) explicitly uses a simplified SMA/RSI strategy, while importing but never invoking `AITradingStrategy`. It calculates the signal from the current close and fills at that same close; it buys with essentially all cash. Starting capital is $100,000, each symbol has its own portfolio, declared commission is not applied, and there is no slippage, partial-fill, pending order, settlement, shared risk or stop model. `strategy_params` is accepted but unused; `compare_strategies()` consequently compares named configurations without applying their settings.

Rewrite replay around the same strategy, allocator, risk, OMS and ledger as paper mode. Require next-bar fill eligibility, documented costs, a shared $10,000 simulation account per the earlier plan, and reproducible experiment identity. The current 252-based annualization assumes one daily return per observation and cannot carry over unchanged to five-minute returns. Insufficient warmup can produce empty metrics followed by a KeyError at lines 123-126. Monte Carlo is unseeded and IID return resampling; do not treat it as validated forward performance.

### T14. Price and cache provenance are insufficient for admission

The cache key truncates start/end to dates and never checks TTL or last completed bar ([data_manager.py L25-L39](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/data/data_manager.py#L25-L39), [L73-L89](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/data/data_manager.py#L73-L89)). Requests later in the same day can receive earlier cached data. Alpaca failure silently falls through to yfinance and caches the result under the same provider-free name. Adjustment, feed, entitlement, revision and timestamp timezone are not stored.

`get_latest_price()` discards quote timestamp and returns an unchecked midpoint; failure falls back to a daily Yahoo close ([L197-L215](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/data/data_manager.py#L197-L215)). A stale fallback can become an order-sizing price. Add positive/finite bid/ask and timestamp checks, explicit source modes, completed-bar watermarks, gap/out-of-order handling, calendar sessions, and no trading on silent data substitution.

SDK parsing at [client.py L244-L249](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/alpaca/client.py#L244-L249) assumes `bars[symbol].df`. The [official SDK guide](https://alpaca.markets/sdks/python/market_data.html) confirms that per-symbol access returns a list and `.df` belongs to BarSet. This is a documented API mismatch; the wrapper hides the failure as empty data. The review did not execute the SDK. Add an actual SDK-model/fake-transport test against the selected version, including the preceding membership check, before accepting the repair.

### T15. Database is a collection of mutable snapshots, not a recovery ledger

[database.py L17-L89](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/data/database.py#L17-L89) stores money and quantity as Float, naive timestamps, no environment/account IDs and no fill/event IDs. `create_all()` runs at construction ([L96-L103](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/data/database.py#L96-L103)); each save uses its own transaction. There are no migrations, reservation constraints, ledger entries, gate state, deduplication keys, event cursors or restart recovery. `get_sentiment_history()` uses `timedelta` at line 221 without importing it; the import in another method at line 235 is local and does not fix that NameError.

Use exact amounts with specified rounding, whole shares initially, UTC-aware times, immutable append events with idempotency constraints, WAL/durable transactions and schema migrations. Preserve legacy rows as separately labeled observations; do not silently relabel them actual fills.

### T16. Imports and optional dependencies block offline use

[config.py L8](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/utils/config.py#L8) loads dotenv, then instantiates a global Config requiring API keys at lines 79-80. Logging config creates directories/files and changes global logger sinks at import ([logger.py L7-L48](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/utils/logger.py#L7-L48)). `main.py` imports the full ML/news/social stack before argument parsing. `--help` consequently is not isolated from configuration/dependency initialization.

`pydantic_settings` is imported in config.py line 5, but `pydantic-settings` is absent from requirements. The exact impact of incidental transitive installations was not tested; this is an undeclared required dependency. Both legacy `alpaca-trade-api` and `alpaca-py` are pinned, but source uses `alpaca-py`. TensorFlow, Torch, LightGBM, Transformers, psycopg2 and other packages are required for the whole installation even though the initial offline deterministic core does not need them. Split core/paper/research extras and create a lockfile on the actual target Mac; do not assert compatibility from package names alone.

### T17. Research I/O is on the trading critical path

Every `analyze_symbol()` sequentially performs ML, technical, news/Reddit/Twitter and volume work; `_get_ml_signal()` can synchronously train when loading fails ([ai_strategy.py L99-L120](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/strategy/ai_strategy.py#L99-L120), [L147-L153](https://github.com/NurseDan/Trader/blob/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0/src/strategy/ai_strategy.py#L147-L153)). Model jobs use `n_jobs=-1`. The news adapter attempts Alpha Vantage with a literal demo key and Yahoo news even if NewsAPI is unconfigured. These are useful research adapters only after independent credential, entitlement, timeout, provenance and result-schema checks. They are not evidence of an implemented multi-agent architecture.

### T18. Documented safety and testing claims exceed the implementation

README claims automatic stop-loss orders, full paper support and historical validation. Source demonstrates only local periodic threshold checks, limited submission wrappers and a distinct simplistic backtest. README instructs `pytest tests/`, but the tracked tree contains no tests. Its performance numbers are labeled example output and must not be cited as measured returns. FastAPI/uvicorn are dependencies and dashboard remains an unchecked roadmap item; no UI implementation exists in this tree.

## Required ordering of changes

1. Freeze current commit evidence; on the actual Mac record Git status and preserve existing work. No legacy trading entrypoint should be run for discovery.
2. Define the paper-only authority boundary and typed contracts. Add import-safe configuration with SIMULATED/SYNTHETIC defaults, no credentials required, and no live adapter in the initial release.
3. Add the shared operational schema, durable order intent/reservation/outbox, ledger, gate/latch state, process authority lock and simulated broker.
4. Implement completed five-minute data and the two specified deterministic strategies behind the shared allocator. Reuse validated math, not the broken legacy AI flow.
5. Integrate a local authenticated dashboard with distinct pause, stop-new-orders, cancel and reduction commands; show actual pending exposure and freshness.
6. Implement the official Alpaca paper adapter behind a fake transport first. Verify refusal of live routes, ambiguous submission recovery, partial fills, cancel races and restart before any future explicitly authorized external paper session.
7. Bring optional research components back as bounded jobs; keep their credentials, CPU usage and failures separate from execution.

## Verification evidence from this review

| Check | What ran | Observed result | Limitation |
| --- | --- | --- | --- |
| Syntax inventory | Python `ast.parse()` for every source file | 30 Python files parsed | No imports, package installation or runtime claim |
| One-period volatility | Isolated pandas 2.2.3 series expression matching source's `pct_change().rolling(1).std().shift(-1)` | 0 non-null values; 0 rows remain after adding target and `dropna()` | Environment pandas differs from repository pin 2.1.4; actual dependency install not attempted |
| Risk reduction | Only AST-extracted `check_trade_approval`, compiled separately with in-memory stub broker/state | $1,500 sale rejected by $1,000 cap; $900 reduction at 2% current risk rejected as 2.18% | No broker SDK/module import; no API or order execution |

No claim is made that the repository runs on the Mac, passes an integration suite, reaches a broker successfully, or produces profitable results. The accompanying implementation package should distinguish proposed acceptance tests from these already observed review probes.
