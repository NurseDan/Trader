# Verification record

> Historical review and implementation specification, recorded November 27, 2026.
> The user subsequently authorized implementation. Current behavior and test evidence
> are in the repository README, MIGRATION.md and ../verification/IMPLEMENTATION.md.
> Review-time statements about proposed work or unrun tests describe the original baseline.

Review date: November 27, 2026, America/Chicago.
Reviewed repository commit: `ec6fb4bf8043ed485acca3ecf90fb51d1ea11ae0`.
Implementation target: Mac mini M4. Review host: Linux x86_64, Python 3.12.14.

## What was actually checked

| Check | Observed result | What it establishes |
| --- | --- | --- |
| Complete repository tree | 35 files retrieved and all Git blob hashes matched | Review corresponds to the pinned commit |
| Repository Python syntax | 30 files passed AST parsing | Source parses; no import/runtime correctness claim |
| Review of original requirements | Full plan, kickoff and starter notes read | Traceable comparison to recovered handoff artifacts |
| Volatility-target probe | One-period rolling std produced no valid targets; global dropna left zero rows | Isolated reproduction of the feature-construction defect |
| Exit-risk probes | $1,500 sale rejected by $1,000 entry cap; $900 sale at 2% existing risk rejected as 2.18% | Isolated reproduction of incorrect reduction checks |
| Official broker verification | Alpaca and Robinhood primary documentation and SDK sources reviewed | Documented capabilities, not target account behavior |
| Test-fixture arithmetic | Next-open example yields $9,599.76 cash after four $100.05 shares and $0.04 fee | Independently specified exact expected result |
| Strategy golden fixtures | Two synthetic 101-bar datasets satisfy the intended reference conditions | Mechanism fixtures, not market evidence |
| Acceptance test collection | 36 cases collected with isolated pytest 9.2.0 | Test syntax/discovery, not product passes |
| Missing-driver negative control | Explicit PRODUCT_ADAPTER_NOT_IMPLEMENTED error, expected exit 1 | No fallback implementation can produce a false acceptance pass |
| Package integrity | Reproducible validator checks JSON/TOML/Python, role count, task DAG, profile consistency and manifest | Deliverable structure only; see sources/package_validation.json |
| Mac preflight script | Shell syntax checked; read-only by design | No claim it was run on the Mac |

The isolated calculation probes did not import or run repository modules or
entrypoints. The risk probe extracted only the approval function into a fixture
with in-memory stub state. No order-execution method or broker API was called.
The pandas probe used 2.2.3, not the repository's 2.1.4 pin; dependency resolution
and runtime behavior of the full repository were not tested.

Pytest was initially absent. A separate temporary validation environment was
created for package collection and the negative control, with pytest 9.2.0.
No repository dependencies were installed. This did not add anything to the
repository or the Mac. Exact collection evidence is retained under sources/.

## Explicitly unverified

- The current Trader application running successfully, or passing these tests.
- Any future production adapter or integrated Dobar Quant engine.
- The actual Mac mini M4's RAM, disk, macOS, runtimes or native wheel compatibility.
- Actual local browser interaction, service persistence, sleep/wake or backup
  restore on that Mac.
- Actual alpaca-py HTTP/WebSocket transport behavior against the revised adapter.
- Broker credentials, account type/restrictions, feed entitlement or read access.
- Hosted Alpaca paper submissions, cancellations, replacements or fills.
- Robinhood authentication/session renewal, paper capability or any trade.
- Real-market strategy performance or profitability.

Those checks remain NOT_RUN. Collection and static checks must never be described
as 36 passing trading integration tests. The supplied production acceptance
suite intentionally fails until Codex supplies and validates the real adapter.

## Repository and account boundary

No commits, branches, issues, pull requests or files were changed on GitHub.
The user's Mac checkout was not accessed or modified. A separate pinned
read-only audit copy was used locally. No brokerage account was accessed and no
trade, paper order, cancellation, replacement, position close, funds movement or
approval change was executed. No external message was sent.

## Future release evidence format

For each actual implementation test record:

```json
{
  "test_id": "EXAMPLE_ONLY",
  "source_commit": "ACTUAL_IMPLEMENTATION_SHA",
  "fixture_hash": "ACTUAL_HASH",
  "configuration_hash": "ACTUAL_HASH",
  "runtime": "ACTUAL_VERSION",
  "platform": "ACTUAL_OS_AND_ARCHITECTURE",
  "command": "EXACT_COMMAND",
  "expected": "DECLARED_BEHAVIOR",
  "observed": "ACTUAL_OUTPUT",
  "scope": "OFFLINE_FAKE",
  "status": "NOT_RUN",
  "evidence_files": []
}
```

Allow PASS, FAIL, BLOCKED and NOT_RUN. Use HOSTED_PAPER or TARGET_MAC only when
those environments were actually used under the required authorization.
