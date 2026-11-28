# Implementation preflight

User authorization: implement the reviewed recommendations on November 27, 2026.
The execution boundary still excludes brokerage account access and trades.

Repository source HEAD was verified unchanged at
`ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0` before cloning. The original branch is
preserved. Work is isolated on `codex/paper-mvp-m4` with three task worktrees.

Development host: Linux x86_64; Python 3.12.14; Node 24.22.3; uv 0.13.9.
The sole registered Desktop Commander Mac was offline when checked. No hardware,
RAM, OS, runtime, sleep/wake or installation claim about the user's M4 is made.
Target remains Mac mini M4 / native macOS arm64. A native arm64 CI runner adds
compatibility evidence if its job passes, but is not the user's physical M4.

No broker connector, account, credential store, hosted paper order, cancellation,
replacement, position-close command or external message was used. Fake transports
and invented symbols exercise the implementation. Python tests prohibit socket
connections; this test tripwire is not a complete OS security boundary.

Dependencies are isolated in the checkout virtual environment and npm project.
The old `src/alpaca` package was renamed because it shadowed the official SDK.
Legacy mutation paths are explicitly retired, not conditionally routed to live.

GitHub runner source (checked November 27, 2026):
https://docs.github.com/en/actions/reference/runners/github-hosted-runners
The standard macos-15 label is documented as arm64; actual job output remains
required before reporting a pass.
