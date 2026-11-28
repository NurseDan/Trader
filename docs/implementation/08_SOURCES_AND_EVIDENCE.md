# Source register and evidence boundaries

> Historical review and implementation specification, recorded November 27, 2026.
> The user subsequently authorized implementation. Current behavior and test evidence
> are in the repository README, MIGRATION.md and ../verification/IMPLEMENTATION.md.
> Review-time statements about proposed work or unrun tests describe the original baseline.

## Repository evidence

Repository: [NurseDan/Trader](https://github.com/NurseDan/Trader).
Pinned review commit:
[ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0](https://github.com/NurseDan/Trader/commit/ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0).
Observed default branch:
`claude/trading-bot-automation-01YJ9u6ZrSCXWqE1vJJGR5kh`.
Commit date: December 7, 2025. A later repository pushed timestamp is not a
substitute for that commit date.

The full Git tree contained 35 blobs and 30 Python files. Each read-only audit
copy was verified against the Git blob SHA. `sources/repository_inventory.json`
records paths, hashes and original byte sizes. No repository source is bundled
in this package. `sources/static_audit.json` records a reproducible AST/text
inspection of the pinned paths. The 18 findings in the review have pinned
GitHub file/line links. No claim is made about unseen branches or the user's
current local modifications.

## Recovered prior requirements

| Artifact | Exact retained source | Treatment |
| --- | --- | --- |
| Dobar_Quant_Full_Plan.md | Original full plan (retained user-provided artifact; private locator omitted) | Full text read; project architecture and illustrative defaults |
| CODEX_KICKOFF.md | Original Codex kickoff (retained user-provided artifact; private locator omitted) | Full text read; coordination, authority and implementation intent |
| START_MVP.md | November 27 starter notes (retained user-provided artifact; private locator omitted) | Full text read; separate starter's described behavior and explicit gaps |

These artifacts are evidence of the prior handoff, not independent proof of
software correctness or a complete verbatim conversation. The starter source
was not imported into Trader. This review does not attribute its earlier
reported tests to the repository. The newest user instruction identifies the
Mac mini M4 and keeps the current task read-only with no trades.

## Official broker sources

The capability document links specific facts to current official Alpaca API/SDK
documentation, the official Alpaca SDK repositories/releases, and Robinhood's
own onboarding/trading/API documentation. Important source groups:

- Alpaca paper/authentication establish separate endpoints and keys.
- Alpaca market-data docs establish feed scope, entitlements and streaming.
- SDK model docs establish BarSet shape and current client options.
- Order/stream docs establish supported order types, correlation and lifecycle.
- Clock/calendar docs establish session information and early-close handling.
- Robinhood official MCP onboarding establishes a supported future integration.
- Robinhood's trading guide establishes current approval defaults and scope.

Documented capability is not target verification. Current SDK release notes
do not establish that the repository's 0.12.2 pin supports later APIs. Conversely,
a future SDK capability must not be called an existing application feature.
Keep the fractional-order documentation conflict visible. No numerical trading
rate is presented as a guarantee for an uninspected account.

## Codex sources

- [Subagents](https://learn.chatgpt.com/docs/agent-configuration/subagents)
- [Configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference)

Current docs support standalone role files and a concurrency cap excluding the
primary. The supplied templates deliberately inherit model/reasoning settings.
Actual installed-client schema, available tools and permissions must be checked
on the Mac; configuration text does not create an independent security boundary.

## Evidence classification

| Label | Meaning in this package |
| --- | --- |
| SOURCE_CONFIRMED | Directly observed in the pinned repository or retrieved original handoff |
| DOCUMENTED | Supported by current official broker/SDK/Codex documentation |
| ISOLATED_PROBE | A source-derived calculation tested independently with fixtures |
| PACKAGE_VERIFIED | Syntax, collection, content consistency or archive checks performed here |
| PROPOSED | A required architecture, policy, assignment or test for implementation |
| NOT_RUN | Actual product, native Mac, connected account or broker execution untested |

The verification record preserves those distinctions. There is no claim of
profitability, live readiness, or a completed Mac application.
