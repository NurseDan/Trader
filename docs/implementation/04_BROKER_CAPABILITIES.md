# Official broker API verification

> Historical review and implementation specification, recorded November 27, 2026.
> The user subsequently authorized implementation. Current behavior and test evidence
> are in the repository README, MIGRATION.md and ../verification/IMPLEMENTATION.md.
> Review-time statements about proposed work or unrun tests describe the original baseline.

Reviewed November 27, 2026, America/Chicago. This is documentation and source
verification only. No broker login, account read, order, cancellation, approval
change or other account action was performed. None of these findings is a
target-Mac or account-eligibility test.

## Alpaca: useful existing integration, requiring a stricter boundary

| Capability | Official evidence | Consequence for this repository |
| --- | --- | --- |
| Personal paper Trading API | Separate `https://paper-api.alpaca.markets` endpoint and paper keys; live uses `https://api.alpaca.markets` | Explicit paper-only construction; never infer paper from a key prefix. [A01] [A02] |
| Official Python SDK | Existing client already imports `alpaca-py`; old `alpaca-trade-api-python` is archived | Keep/refactor this wrapper; remove the unused legacy dependency after checkout verification. [A03] [A04] |
| Client routing | `TradingClient` accepts `paper` and `url_override` | Set `paper=True`; prohibit public override inputs and validate transport destination. The current wrapper does not use url_override. [A05] |
| Market data | Historical HTTP and real-time WebSocket; Basic plan lists IEX, 30 stock stream symbols and 200 historical calls/minute | One shared ingestion connection; explicit `feed=iex`; separate data and order budgets. Actual entitlement remains unverified. [A06] [A07][A08] |
| Stock bars | BarSet exposes `.df`; `bars[symbol]` is a list of Bar objects | Repair `bars[symbol].df`; normalize the requested symbol from `bars.df` or `bars.data`. [A09] [A10] |
| Orders | Market/limit/stop/stop-limit/trailing-stop and advanced classes, subject to asset/session constraints | MVP deliberately limits itself to simple, regular-session, whole-share DAY limit orders. [A11] |
| Stable client IDs | Caller `client_order_id`; lookup by client ID or broker ID | Persist original ID before submission and recover ambiguous outcomes. This is not an exactly-once guarantee. [A11] [A12] |
| Trade updates | Paper stream at `wss://paper-api.alpaca.markets/stream`, including lifecycle and partial-fill events | Separate market-data and trade streams; deduplicate fills and reconcile after reconnect. [A13] |
| Clock/calendar | Market-open/next open/close; session calendars include early closes | Drive scheduling and fail closed on unknown session state. [A14] [A15] |
| Paper execution | Simulated fills, not exchange execution | Label balances/fills/performance as paper; preserve simulator limitations. [A01] |

### SDK compatibility is a coordinated dependency task

Trader pins both `alpaca-trade-api==3.0.2` and `alpaca-py==0.12.2`, and Pydantic
2.5.3. Its code already uses alpaca-py. Current official v0.45.0 release notes
require Pydantic 2.7 or newer and flag deprecated account fields, including
fields the wrapper reads. Select and lock a compatible set on the Mac mini M4;
do not upgrade one package blindly. Direct `pydantic_settings` imports also need
an explicit dependency. Pin actual versions after native-arm64 checks. [A03]

Verify SDK response handling with real SDK model objects and a fake transport.
Use a synthetic two-symbol BarSet to assert symbol extraction, aware timestamps,
empty-symbol handling and typed malformed-response errors. The old SDK's
membership behavior should not be assumed; use its documented data mapping.

### Data quality and entitlement

IEX is one exchange; SIP consolidates U.S. exchanges. An IEX quote is not a
consolidated NBBO quote. Paper-only accounts receive IEX. The FAQ requires the
appropriate subscription for recent SIP queries. An entitlement error must stay
visible, not trigger a silent fallback to Yahoo or delayed data. [A01] [A07]

Many market-data subscriptions allow one connection per endpoint. Fan out one
connection internally to strategies and research jobs. The documented test
feed/FAKEPACA is suitable for a separately authorized connectivity exercise,
not a substitute for the offline integration suite. [A08]

The support article documenting 200 trading calls/minute is older than the
review date. Treat it as a documentation baseline, not a guaranteed account
limit. Honor observed limits/Retry-After where available, reserve budget for
reconciliation, and never automatically retry an ambiguous write. [A16]

### Fractional and bracket details

The current fractional guide lists fractional/notional market, limit, stop and
stop-limit DAY orders. The create-order schema and SDK overview retain narrower
market/DAY wording. Record that documentation mismatch. Whole-share-only is
this MVP's deliberate restriction; do not claim the broker universally lacks
fractional limits/stops. [A17] [A18]

Bracket exits activate after a complete entry fill; a partial entry is not
equivalent to a fully active exit bracket. Brackets have order/TIF/session
restrictions, and cancel/fill races remain possible. Leave advanced order
classes disabled until tested. Local strategy exit thresholds are sampled
rules, not broker-held protection. [A11]

Paper simulation omits market impact, latency slippage, queue position, price
improvement, regulatory fees and dividends. Order size is not constrained by
displayed NBBO size in its fill simulation. Those omissions prevent paper
returns from proving live execution quality or profitability. [A01]

Options and crypto capabilities do not make them part of this MVP. Alpaca's
options documentation says paper options are enabled by default, making an
application asset allowlist necessary. Crypto has its own order/TIF rules.
No derivatives or crypto routes are implemented in this package. [A19] [A20]

## Robinhood: retain the original future direction

Robinhood officially documents its Trading MCP endpoint,
`https://agent.robinhood.com/mcp/trading`, Codex connection instructions and
localhost clients. Its dedicated MCP account separates trading funds from other
accounts; documented read access is broader than that trading account. [R01]

Its current detailed trading guide lists long equities, options and crypto,
but explicitly excludes agent-placed multi-leg options. External MCP trade
approvals default OFF, whereas built-in Robinhood Agent approvals default ON.
With approvals enabled, proposed trades require manual placement in the app.
Do not change settings or assume an official connector is approval-gated. [R02]

The reviewed official pages do not establish a paper account/endpoint, an
unattended authentication-refresh contract, or a transferable Codex credential
for a standalone FastAPI service. Mark those properties UNVERIFIED. An order
preview is not a paper fill simulator. Preserve any earlier connection-specific
metadata conflict as unresolved, never as enabled capability. [R01] [R02]

Robinhood's separate Crypto Trading API uses its own signed authentication and
asset scope. Its existence does not establish a general equities REST API.
It is outside this stock/ETF MVP. [R03] [R04]

**Package decision:** local simulation first, optional guarded Alpaca paper
second, Robinhood documentation/interface design only. No Robinhood login,
MCP connection or execution capability is installed by the handoff.

## Sources

[A01]: https://docs.alpaca.markets/us/docs/paper-trading
[A02]: https://docs.alpaca.markets/us/docs/authentication
[A03]: https://github.com/alpacahq/alpaca-py/releases
[A04]: https://github.com/alpacahq/alpaca-trade-api-python
[A05]: https://alpaca.markets/sdks/python/api_reference/trading/trading-client.html
[A06]: https://docs.alpaca.markets/us/docs/about-market-data-api
[A07]: https://docs.alpaca.markets/us/docs/market-data-faq
[A08]: https://docs.alpaca.markets/us/docs/streaming-market-data
[A09]: https://alpaca.markets/sdks/python/market_data.html
[A10]: https://alpaca.markets/sdks/python/api_reference/data/models.html
[A11]: https://docs.alpaca.markets/us/docs/orders-at-alpaca
[A12]: https://docs.alpaca.markets/us/reference/getorderbyclientorderid
[A13]: https://docs.alpaca.markets/us/docs/websocket-streaming
[A14]: https://alpaca.markets/sdks/python/api_reference/trading/clock.html
[A15]: https://alpaca.markets/sdks/python/api_reference/trading/calendar.html
[A16]: https://alpaca.markets/support/usage-limit-api-calls
[A17]: https://docs.alpaca.markets/us/docs/fractional-trading
[A18]: https://docs.alpaca.markets/us/reference/postorder
[A19]: https://docs.alpaca.markets/us/docs/options-trading
[A20]: https://docs.alpaca.markets/us/docs/crypto-orders
[R01]: https://robinhood.com/us/en/support/articles/onboarding-an-external-agent/
[R02]: https://robinhood.com/us/en/support/articles/trading-with-your-agent/
[R03]: https://robinhood.com/us/en/support/articles/crypto-api/
[R04]: https://docs.robinhood.com/crypto/trading/
