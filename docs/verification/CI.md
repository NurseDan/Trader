# Hosted CI evidence

All three jobs passed for implementation commit
[`cbd4132d5ed9b48bc7e04b64cbc8381349f67815`](https://github.com/NurseDan/Trader/commit/cbd4132d5ed9b48bc7e04b64cbc8381349f67815).
Its Git tree, `2a8c3d645063396d0c611b056a3315699167660d`, exactly matched the
locally tested source at publication. This evidence update changes documentation
only; `validation.json` retains hashes of every verified source/config/test file.

[Successful workflow run 46103979826](https://github.com/NurseDan/Trader/actions/runs/46103979826).
Run began November 27, 2026 at 9:40 p.m. America/Chicago (03:40 UTC November 28).
Job conclusions and actual log output were retrieved after completion.

| Job | Actual environment | Observed result |
| --- | --- | --- |
| [Python Linux](https://github.com/NurseDan/Trader/actions/runs/46103979826/job/140852483847) | Ubuntu 24.04, x86_64, Python 3.12.16 | Locked install succeeded; **221 passed**, one non-failing deprecation warning, **34.92 seconds**; Ruff passed |
| [Python macOS](https://github.com/NurseDan/Trader/actions/runs/46103979826/job/140852483987) | Image macos-15-arm64, recorded `uname -m` = arm64, Python 3.12.10 | Locked install succeeded; **221 passed**, one non-failing deprecation warning, **54.44 seconds**; Ruff passed |
| [Browser](https://github.com/NurseDan/Trader/actions/runs/46103979826/job/140852484047) | Ubuntu 24.04.5, Python 3.12.16, Node 24.22.3, Chrome for Testing 159.0.8154.6 / Playwright Chromium v1255 | Chromium install and TypeScript/Vite build succeeded; **2 passed in 20.8 seconds** |

The browser suite ran the compiled React application against the actual
production service and Engine. Scenario one passed in 15.2 seconds and exercised
continued replay after tab closure, reconnection, distinct strategy pause and
order stop, successful fixed local research, a successful isolated same-engine
backtest with fills, and a narrow mobile viewport. Scenario two passed in 1.0
seconds and verified missing-token control locks and visibly stale connection
failure. No code correction or retry was needed in that hosted job.

This establishes native macOS arm64 dependency/test compatibility and real browser
integration. It does not establish behavior on the user's physical Mac mini M4,
measure that device's resources, exercise sleep/wake/reboot there, access a real
account, verify feed entitlement, or perform a hosted paper order. Those remain
separate explicitly recorded gates. No test is a profitability measurement.
