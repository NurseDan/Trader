# Mac mini M4 implementation and operating runbook

> Historical review and implementation specification, recorded November 27, 2026.
> The user subsequently authorized implementation. Current behavior and test evidence
> are in the repository README, MIGRATION.md and ../verification/IMPLEMENTATION.md.
> Review-time statements about proposed work or unrun tests describe the original baseline.

The target is the user's Mac mini M4. This review ran in a Linux workspace and
did not inspect or operate the Mac. Do not infer RAM, storage, macOS version,
network availability, FileVault/login behavior or installed runtimes from the
chip name. Native arm64 is the target; Rosetta-based dependency installation is
not an accepted default.

## 1. Read-only preflight

From the actual checkout, inspect:

```sh
uname -m
sw_vers
sysctl -n hw.memsize
df -h .
git status --short --branch
git rev-parse --show-toplevel
git rev-parse HEAD
git worktree list
python3 --version
uv --version
node --version
pnpm --version
codex --version
```

Missing commands are findings, not an instruction to install everything
globally. `tools/mac_preflight.sh` automates these read-only checks and handles
missing optional commands. It does not print environment variables, credentials
or raw global configuration and does not install or start anything.

Compare the current checkout with the pinned review SHA. Existing newer work
takes precedence over a stale defect report. Preserve modified and untracked
files. Do not assume the branch is main or that another Dobar Quant starter has
already been merged. Keep the handoff folder outside the checkout initially.

## 2. Reproducible native environment

The coordinator chooses a supported Python version compatible with the core
dependency set, verifies a native arm64 interpreter, and records Python and
platform information. Use a project-scoped virtual environment and lockfile.
Choose and record compatible Node/pnpm versions for React/TypeScript. Avoid
system Python and unreviewed global runtime changes.

Core runtime needs the API/domain/persistence/data stack. Put alpaca-py behind
an optional broker extra; put model, TensorFlow, Torch, XGBoost, LightGBM, social
and NLP dependencies behind separate optional research extras. Do not install
the existing all-in-one 2023 pins as the new default. Add direct dependencies
explicitly, including pydantic-settings if used. Resolve Pydantic/alpaca-py
compatibility together. Verify real wheels or a documented native build rather
than asserting that every old pin supports M4.

Start with one engine writer, one backtest worker and at most two optional
research jobs, as in the original plan. The Codex development team has a separate
cap of three concurrent specialists. Measure RAM pressure and responsiveness
before changing those admission limits. Neither local GPU use nor a local LLM
is required for the MVP. The engine must work with cloud models disabled.

## 3. Worktrees and agent setup

After reviewing Git status, the coordinator creates an integration branch and
three separate worktrees from the selected base. Do not provide an automatic
reset script. Each task must receive its actual absolute worktree and commit.
Integrate one reviewed result at a time. Shared schemas/manifests/migrations
belong to the coordinator, even when their proposals come from specialists.

The package includes eight standalone agent TOML templates. Current official
documentation uses `.codex/agents/` with `name`, `description` and
`developer_instructions`, and the parent setting
`agents.max_concurrent_threads_per_session`. Verify the installed client's
schema before copying templates. No model override is included. Inherited
permissions/MCP tools must be reviewed at the parent session. Instructions in
a child file do not remove brokerage tools or establish a sandbox. [C01] [C02]

Do not overwrite existing `.codex/config.toml` or user/global configuration.
Merge only compatible project-scoped settings. If unsupported, continue using
the Markdown assignments. Do not install an unverified experimental flag.

## 4. First launch requirements

The future app must expose a documented simulation-only command, offline
doctor/help, and a loopback dashboard. The exact command is established by Codex
during implementation and recorded in the project README; this package does
not pretend `python -m dobar_quant` already works in the current checkout.

Required first-run demonstration:

1. Start with no broker/model keys and an empty dedicated simulation database.
2. Open the local dashboard and see SIMULATED / SYNTHETIC prominently.
3. Run deterministic replay through warmup and both reference strategies.
4. Observe order intent, reservation, later fill, exact cash/positions and journal.
5. Close the browser while the service continues an explicitly started replay;
   reconnect and observe current persisted state without duplicate engine loops.
6. Stop new orders, verify already-working simulated orders have distinct
   treatment, cancel explicitly, and inspect the order timeline.
7. Restart with the same database. No duplicate intent/fill, changed baseline or
   silently reset loss latch. Any BROKER_PAPER instance restarts DISARMED.

Expected installed artifact: a private local service and dashboard. Tauri comes
after core acceptance. LaunchAgent/login-item installation, energy-setting
changes, firewall changes and public hosting are not part of bootstrap.

## 5. Lifecycle on a desktop Mac

The engine owns scheduling, not the browser and not Codex. A terminal-started
service remains subject to its process/session lifecycle. If closing the terminal
stops it, say so plainly. A future packaged controller can manage the service
without changing order semantics. Do not claim unattended uptime until its
actual lifecycle has been tested.

Sleep, reboot and power/network loss are expected faults. Local stops do not
run while the Mac is asleep or off. On wake/restart, mark data/connection status
stale, expire old signals, reconcile orders/positions/cash, and keep paper
dispatch disarmed until readiness and explicit rearming. Closing a browser or
seeing an old page must not be mistaken for engine health.

On shutdown, persist the stop state and checkpoints, stop new dispatch, drain
safe event processing with a bounded timeout, close resources, and record any
unknown submission. Do not automatically cancel every broker order or flatten
positions as a side effect of quitting.

## 6. Backups and release evidence

Use SQLite's consistent backup mechanism or a clean controlled shutdown; do
not copy a live database file while ignoring its WAL. Backups include schema,
policy/strategy versions and snapshot manifests. Keep credentials separate.
Restores never restore an armed paper session. Reconcile before any paper write.

On the M4, record native architecture, dependency lock hashes, exact test commands
and results, browser controls, CPU/RAM responsiveness under a bounded backtest,
sleep/wake, process restart, second-process lock rejection and backup restoration.
Do not publish synthetic returns as measured market performance.

## 7. Optional later paper preflight

Only after a separate user request, bind one paper account through the fixed
paper endpoint, verify assets/data entitlement/clock and reconcile existing
orders. Read-only preflight performs no submits, cancels, replacements or closes.
It does not arm automatically. A later bounded paper-order exercise needs an
explicit scope and an observed reconciliation record. No live-mode activation
exists in this release.

[C01]: https://learn.chatgpt.com/docs/agent-configuration/subagents
[C02]: https://learn.chatgpt.com/docs/config-file/config-reference
