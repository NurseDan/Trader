# Trader implementation instructions

Implement the reviewed paper-only Dobar Quant specification in docs/implementation.
The user authorized implementation on November 27, 2026. The earlier review-only
restriction applies to the historical report, not this implementation branch.
No broker account access, orders (including paper), messages, public deployment,
real-money adapter, persistent installation or credentials are authorized.
Target Mac mini M4 / macOS arm64; development host is Linux. Record actual evidence.
Keep eight roles available, at most three children, no recursive spawning.
No worker may call a brokerage connector or read broker credentials. No network
is needed for trading tests. Root owns dependencies, contracts, migrations and integration.
Use assigned isolated worktrees and owned paths. Never overwrite unrelated work.
Read planning/CONTRACT.md and the acceptance protocol before writing components.
All money uses decimal strings; quantities use whole shares. No live mode.
Default operation is offline simulation with synthetic data, no keys or model downloads.
