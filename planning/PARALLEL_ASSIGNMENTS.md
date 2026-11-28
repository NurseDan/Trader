# Actual parallel implementation and integration

Three specialist worktrees ran beside the coordinator. No child spawned another
agent. Models and reasoning settings were inherited. The eight role templates in
`.codex/agents/` remain reusable development roles; they are not eight concurrent
workers or runtime trading agents.

The baseline was `ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0`. The shared contract and
initial safe scaffold were committed as `70de619`. The user's Mac was offline,
so native validation remained an open target gate while implementation proceeded
on the available Linux host. No worker accessed a brokerage account or keys.

## Ownership

| Lane | Branch and assigned worktree | Exclusive source ownership | Handoff |
| --- | --- | --- | --- |
| Core | `codex/engine-core`, `/workspace/scratch/240f7cd816da/Trader_engine` | Engine, config/domain values, SQLite storage, locks, thin acceptance driver, core fault tests | `planning/handoffs/ENGINE.md` |
| Data and research | `codex/data-research`, `/workspace/scratch/240f7cd816da/Trader_data` | Data, calendars, strategies, replay, snapshots, experiments, bounded jobs, corresponding tests | `planning/handoffs/DATA.md` |
| Local application | `codex/local-app`, `/workspace/scratch/240f7cd816da/Trader_app` | API, service, CLI, React sources, API/browser tests, local scripts and Mac operating runbook | `planning/handoffs/APP.md` |
| Coordinator | `codex/paper-mvp-m4`, `/workspace/scratch/240f7cd816da/Trader_implementation` | Frozen contracts, dependencies/locks, legacy quarantine, guarded SDK adapter, CI, current evidence, integration | `docs/verification/IMPLEMENTATION.md` |

These absolute paths record this implementation session, not required locations
on the Mac. A later task should create its own isolated worktrees and record the
actual paths before assigning writers.

The coordinator delegated the config/domain/storage implementation to Core after
freezing its boundary. Specialists proposed shared interface changes directly;
only the coordinator changed shared manifests and dependencies. Source imports
from the real sibling modules allowed early lane checks. Final verification uses
the integrated checkout without those temporary overlays.

## Eight development roles

| Role | Responsibility represented in this implementation |
| --- | --- |
| `dq_architect` | Contract freeze, independent risk/security review, evidence gates |
| `dq_backend` | Durable account core, API and browser-independent service |
| `dq_risk_execution` | Shared budgets, exact ledger, OMS, persistent gates and recovery |
| `dq_broker` | Official SDK models, paper-only transport, bounded reads and event normalization |
| `dq_data_quant` | Exact strategy rules, versioned data, causal replay and research |
| `dq_frontend` | React/TypeScript dashboard and actual API controls |
| `dq_quality` | Unchanged acceptance suite, fault and cross-module regressions, final combined tests |
| `dq_macops` | Native target preflight, operating runbook, backup and lifecycle checks |

## Review and integration

1. Integrate each lane sequentially with its contract and owned-path review.
2. Have a different specialist review the money, order and adapter boundaries.
3. Convert reproduced findings into permanent offline regression tests before
   accepting the affected boundary.
4. Run the complete suite against the combined production implementation.
5. Record frontend compilation, browser execution and native target evidence
   separately. A blocked browser or offline Mac is not a passing gate.
6. Publish the reviewed implementation on its isolated branch. Do not deploy,
   merge to the default branch, install a background Mac service, access an
   account or execute any order as part of development validation.

The data specialist independently reviewed the coordinator's paper boundary and
the Core lane. The application specialist independently reviewed the legacy
quarantine, dependency/install paths and publication-sensitive material. The
coordinator reviewed the integrated API and service, combined tests and artifacts.
Resolved findings and remaining environment gates are recorded under
`docs/verification/`.

Runtime research consists of fixed credential-free jobs with bounded resources.
Development agents and research jobs do not receive execution authority. The
single Engine remains the only account state and order authority.
