"""Explicitly constructed, fail-closed Alpaca paper boundary.

The official SDK handles request/response models. A final-request guard prevents
live destinations, redirects, proxies and unsupported mutation routes. Nothing
loads keys from the environment or authorizes account access on import/startup.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
import hashlib
import json
from collections import deque
import threading
import time
from typing import Any, Callable
from urllib.parse import urlsplit
from uuid import uuid4

PAPER_ORIGIN = "https://paper-api.alpaca.markets"
PAPER_STREAM = "wss://paper-api.alpaca.markets/stream"
DATA_ORIGIN = "https://data.alpaca.markets"
TERMINAL = {"FILLED", "CANCELED", "REJECTED", "EXPIRED"}
STATUSES = {
    "new": "ACKNOWLEDGED",
    "accepted": "ACKNOWLEDGED",
    "pending_new": "ACKNOWLEDGED",
    "accepted_for_bidding": "ACKNOWLEDGED",
    "partially_filled": "PARTIALLY_FILLED",
    "filled": "FILLED",
    "pending_cancel": "CANCEL_PENDING",
    "canceled": "CANCELED",
    "expired": "EXPIRED",
    "rejected": "REJECTED",
    "done_for_day": "UNKNOWN",
    "pending_replace": "UNKNOWN",
    "replaced": "UNKNOWN",
    "suspended": "UNKNOWN",
}


class BrokerFailure(RuntimeError):
    def __init__(
        self, code: str, *, retry_after: str | None = None, definitive_rejection: bool = False
    ):
        self.code = code
        self.retry_after = retry_after
        self.definitive_rejection = definitive_rejection
        super().__init__(code)


class RequestBudget:
    """Local rolling budget; keeps capacity available for reads and cancellation.

    The limit is an app policy, not an assertion about account entitlement.
    Broker 429 remains authoritative. Never sleeps or retries inside dispatch.
    """

    def __init__(self, limit=180, submit_limit=150, clock=time.monotonic):
        self.limit, self.submit_limit, self.clock = limit, submit_limit, clock
        self.calls = deque()
        self.lock = threading.Lock()

    def consume(self, method):
        with self.lock:
            now = self.clock()
            while self.calls and self.calls[0] <= now - 60:
                self.calls.popleft()
            cap = self.submit_limit if method == "POST" else self.limit
            if len(self.calls) >= cap:
                remaining = max(1, int(61 - (now - self.calls[0])))
                raise BrokerFailure(
                    "LOCAL_REQUEST_BUDGET", retry_after=str(remaining), definitive_rejection=True
                )
            self.calls.append(now)


@dataclass(frozen=True)
class PaperCredentials:
    key_id: str = field(repr=False)
    secret_key: str = field(repr=False)

    def __post_init__(self):
        if not self.key_id or not self.secret_key:
            raise ValueError("PAPER_CREDENTIALS_REQUIRED")


def decimal_text(value: Any, *, allow_zero: bool = True) -> str:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise BrokerFailure("MALFORMED_BROKER_AMOUNT") from exc
    if not number.is_finite() or number < 0 or (not allow_zero and number == 0):
        raise BrokerFailure("MALFORMED_BROKER_AMOUNT")
    return str(number)


def whole(value: Any, *, allow_zero: bool = True) -> int:
    number = Decimal(decimal_text(value, allow_zero=allow_zero))
    if isinstance(value, bool) or number != number.to_integral_value():
        raise BrokerFailure("FRACTIONAL_OR_INVALID_QUANTITY")
    return int(number)


def _value(obj: Any, key: str, default: Any = None) -> Any:
    value = obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)
    return getattr(value, "value", value)


def normalize_order(order: Any) -> dict:
    if (
        not _value(order, "id")
        or not _value(order, "client_order_id")
        or not _value(order, "symbol")
    ):
        raise BrokerFailure("MISSING_ORDER_IDENTITY")
    if _value(order, "asset_class", "us_equity") != "us_equity":
        raise BrokerFailure("UNSUPPORTED_BY_MVP")
    qty = whole(_value(order, "qty"), allow_zero=False)
    filled = whole(_value(order, "filled_qty", 0))
    side = _value(order, "side")
    if side not in {"buy", "sell"}:
        raise BrokerFailure("UNSUPPORTED_ORDER_SIDE")
    raw_status = str(_value(order, "status"))
    average = _value(order, "filled_avg_price") or "0"
    if filled and Decimal(decimal_text(average)) <= 0:
        raise BrokerFailure("MISSING_FILL_PRICE")
    return {
        "order_id": str(_value(order, "id")),
        "client_order_id": str(_value(order, "client_order_id")),
        "symbol": str(_value(order, "symbol")),
        "side": side,
        "qty": qty,
        "filled_qty": filled,
        "reported_overfill": filled > qty,
        "filled_avg_price": decimal_text(average),
        "order_type": str(_value(order, "type", "UNKNOWN")).upper(),
        "time_in_force": str(_value(order, "time_in_force", "UNKNOWN")).upper(),
        "limit_price": decimal_text(_value(order, "limit_price") or "0"),
        "status": STATUSES.get(raw_status, "UNKNOWN"),
        "provider_status": raw_status,
        "provider_at": str(_value(order, "updated_at") or _value(order, "created_at") or ""),
    }


def validate_destination(url: str, *, data_only: bool = False) -> None:
    p = urlsplit(url)
    origin = DATA_ORIGIN if data_only else PAPER_ORIGIN
    try:
        valid = (
            p.scheme == "https"
            and p.hostname == urlsplit(origin).hostname
            and p.port in (None, 443)
            and not p.username
            and not p.password
            and not p.fragment
            and "\\" not in url
            and not any(ord(c) < 32 for c in url)
            and p.path.startswith("/v2/")
        )
    except ValueError:
        valid = False
    if not valid:
        raise BrokerFailure(
            "PAPER_ENDPOINT_REJECTED" if not data_only else "DATA_ENDPOINT_REJECTED"
        )


def _session(*, transport=None, data_only=False, authorize: Callable | None = None):
    import requests

    class GuardedSession(requests.Session):
        def __init__(self):
            super().__init__()
            self.trust_env = False
            self.budget = RequestBudget(limit=180 if not data_only else 180)
            if transport is not None:
                self.mount("https://", transport)

        def send(self, request, **kwargs):
            validate_destination(request.url, data_only=data_only)
            method = request.method.upper()
            path = urlsplit(request.url).path
            if data_only and (method != "GET" or not path.startswith("/v2/stocks/")):
                raise BrokerFailure("DATA_MUTATION_FORBIDDEN")
            if data_only and (authorize is None or authorize(method, request) is not True):
                raise BrokerFailure("DATA_ACCESS_NOT_AUTHORIZED")
            if not data_only:
                if method == "POST" and path != "/v2/orders":
                    raise BrokerFailure("UNSUPPORTED_BY_MVP")
                if method == "DELETE" and not path.startswith("/v2/orders/"):
                    raise BrokerFailure("UNSUPPORTED_BY_MVP")
                if method not in {"GET", "POST", "DELETE"}:
                    raise BrokerFailure("UNSUPPORTED_BY_MVP")
                if authorize is None or authorize(method, request) is not True:
                    raise BrokerFailure("PAPER_ACCESS_NOT_AUTHORIZED")
            if kwargs.get("proxies"):
                raise BrokerFailure("CUSTOM_PROXY_FORBIDDEN")
            self.budget.consume(method)
            kwargs.update(allow_redirects=False, verify=True)
            # Requests passes timeout=None even when the SDK omitted it.
            # This final boundary owns the finite connect/read limits.
            kwargs["timeout"] = (5, 10)
            response = super().send(request, **kwargs)
            if 300 <= response.status_code < 400:
                raise BrokerFailure("BROKER_REDIRECT_REJECTED")
            if response.status_code in {401, 403}:
                raise BrokerFailure("BROKER_AUTH_FAILED")
            if response.status_code == 429:
                raise BrokerFailure(
                    "BROKER_THROTTLED", retry_after=response.headers.get("Retry-After")
                )
            return response

    return GuardedSession()


class AlpacaPaperBroker:
    """Optional adapter, disarmed unless the owning engine authorizes each call.

    read_authorized is an explicit composition decision, not config/env inference.
    write_authorizer is trusted engine dependency injection. No production HTTP
    route accepts a callback, transport, credentials, or startup arm setting.
    """

    def __init__(
        self,
        credentials: PaperCredentials,
        *,
        read_authorized: bool = False,
        write_authorizer: Callable[[str, dict], bool] | None = None,
        transport=None,
    ):
        from alpaca.trading.client import TradingClient

        self._reads = read_authorized is True
        self._write_authorizer = write_authorizer
        self._client = TradingClient(credentials.key_id, credentials.secret_key, paper=True)
        self._client._session.close()
        self._client._session = _session(transport=transport, authorize=self._authorize)
        # Explicitly disable SDK retry loops, especially automatic POST replay.
        self._client._retry = 0
        self._account_ref = None

    def _authorize(self, method, request):
        if not self._reads:
            return False
        if method == "GET":
            return True
        if not self._account_ref or self._write_authorizer is None:
            return False
        body = request.body
        if isinstance(body, bytes):
            body = body.decode("utf-8")
        payload = json.loads(body) if body else {}
        return (
            self._write_authorizer(
                method,
                {
                    "path": urlsplit(request.url).path,
                    "account_ref": self._account_ref,
                    "request": payload,
                },
            )
            is True
        )

    def _call(self, fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except BrokerFailure as exc:
            if exc.code in {"BROKER_AUTH_FAILED", "BROKER_ACCOUNT_CHANGED"}:
                self._reads = False
            raise
        except Exception as exc:
            from alpaca.common.exceptions import APIError
            import requests

            if isinstance(exc, APIError):
                status = getattr(exc, "status_code", None)
                if status == 404:
                    raise BrokerFailure("BROKER_NOT_FOUND") from exc
                if status and 400 <= status < 500:
                    raise BrokerFailure("BROKER_REJECTED", definitive_rejection=True) from exc
            if isinstance(exc, (requests.Timeout, requests.ConnectionError)):
                raise TimeoutError("BROKER_RESPONSE_UNKNOWN") from exc
            raise BrokerFailure("BROKER_STATE_UNAVAILABLE") from exc

    def get_account(self):
        account = self._call(self._client.get_account)
        ref = str(account.id)
        if self._account_ref is not None and ref != self._account_ref:
            self._reads = False
            raise BrokerFailure("BROKER_ACCOUNT_CHANGED")
        self._account_ref = ref
        return {
            "account_ref": ref,
            "status": _value(account, "status"),
            "account_blocked": account.account_blocked,
            "trading_blocked": account.trading_blocked,
            "cash": decimal_text(account.cash),
            "equity": decimal_text(account.equity),
            "settled_cash_verified": False,
            "settled_cash": None,
            "scope": "BROKER_PAPER",
        }

    def get_positions(self):
        return [
            {
                "symbol": p.symbol,
                "qty": whole(p.qty),
                "current_price": decimal_text(p.current_price, allow_zero=False),
                "average_price": decimal_text(p.avg_entry_price, allow_zero=False),
            }
            for p in self._call(self._client.get_all_positions)
        ]

    def get_clock(self):
        clock = self._call(self._client.get_clock)
        return {
            "state": "OPEN" if clock.is_open else "CLOSED",
            "at": clock.timestamp.isoformat(),
            "next_open": clock.next_open.isoformat(),
            "next_close": clock.next_close.isoformat(),
        }

    def get_calendar(self, start, end):
        from datetime import datetime, timezone
        from zoneinfo import ZoneInfo
        from alpaca.trading.requests import GetCalendarRequest

        rows = self._call(self._client.get_calendar, GetCalendarRequest(start=start, end=end))
        result = []
        for row in rows:

            def utc(value):
                if not isinstance(value, datetime):
                    raise BrokerFailure("MALFORMED_CALENDAR")
                if value.tzinfo is None:
                    value = value.replace(tzinfo=ZoneInfo("America/New_York"))
                return value.astimezone(timezone.utc).isoformat()

            result.append(
                {
                    "session": row.date.isoformat(),
                    "open": utc(row.open),
                    "close": utc(row.close),
                    "source": "alpaca-market-calendar",
                }
            )
        return result

    def get_asset(self, symbol):
        asset = self._call(self._client.get_asset, symbol)
        eligible = (
            _value(asset, "asset_class") == "us_equity"
            and _value(asset, "status") == "active"
            and asset.tradable is True
        )
        return {
            "symbol": asset.symbol,
            "asset_id": str(asset.id),
            "eligible": eligible,
            "asset_class": _value(asset, "asset_class"),
            "currency": "USD",
            "quantity_increment": 1,
        }

    def list_orders(self):
        from alpaca.trading.models import Order

        # The official REST cursor avoids dropping equal-timestamp submissions.
        # alpaca-py 0.45's GetOrdersRequest does not expose before_order_id yet;
        # use its public GET transport and real Order model for each response.
        # https://docs.alpaca.markets/us/reference/getallorders-1
        cursor = None
        seen_cursors = set()
        orders = {}
        for _ in range(20):
            query = {"status": "all", "limit": 500, "direction": "desc", "nested": False}
            if cursor is not None:
                query["before_order_id"] = cursor
            rows = self._call(self._client.get, "/orders", data=query)
            if not isinstance(rows, list):
                raise BrokerFailure("MALFORMED_ORDER_HISTORY")
            for raw in rows:
                order = normalize_order(Order(**raw))
                old = orders.get(order["order_id"])
                if old is None or order["filled_qty"] > old["filled_qty"]:
                    orders[order["order_id"]] = order
                elif order["filled_qty"] == old["filled_qty"] and order != old:
                    raise BrokerFailure("INCONSISTENT_ORDER_HISTORY")
            if len(rows) < 500:
                return list(orders.values())
            cursor = str(rows[-1]["id"])
            if cursor in seen_cursors:
                raise BrokerFailure("ORDER_HISTORY_CURSOR_STALLED")
            seen_cursors.add(cursor)
        raise BrokerFailure("ORDER_HISTORY_INCOMPLETE")

    def lookup_by_client_order_id(self, client_order_id):
        try:
            return normalize_order(self._call(self._client.get_order_by_client_id, client_order_id))
        except BrokerFailure as exc:
            if exc.code == "BROKER_NOT_FOUND":
                return None  # Not proof that an ambiguous prior write failed.
            raise

    def submit(self, request):
        from alpaca.trading.requests import LimitOrderRequest
        from alpaca.trading.enums import OrderSide, TimeInForce, OrderClass

        if (
            request.get("order_type") != "LIMIT"
            or request.get("time_in_force") != "DAY"
            or request.get("side") not in {"buy", "sell"}
            or request.get("order_class", "SIMPLE") != "SIMPLE"
            or request.get("extended_hours", False) is not False
            or any(k in request for k in ("notional", "stop_loss", "take_profit", "trail_price"))
        ):
            raise BrokerFailure("UNSUPPORTED_BY_MVP")
        if type(request.get("qty")) is not int:
            raise BrokerFailure("FRACTIONAL_OR_INVALID_QUANTITY")
        qty = whole(request.get("qty"), allow_zero=False)
        price = decimal_text(request.get("limit_price"), allow_zero=False)
        client_id = request.get("client_order_id", "")
        if not isinstance(client_id, str) or not client_id or len(client_id) > 48:
            raise BrokerFailure("INVALID_CLIENT_ORDER_ID")
        order = LimitOrderRequest(
            symbol=request["symbol"],
            qty=qty,
            side=OrderSide(request["side"]),
            time_in_force=TimeInForce.DAY,
            limit_price=float(Decimal(price)),
            extended_hours=False,
            order_class=OrderClass.SIMPLE,
            client_order_id=client_id,
        )
        return normalize_order(self._call(self._client.submit_order, order_data=order))

    def cancel(self, order_id):
        self._call(self._client.cancel_order_by_id, order_id)
        return {"order_id": order_id, "request_accepted": True}

    def close(self):
        self._client._session.close()


def normalize_barset(barset, symbol: str, *, feed: str, received_at: str) -> list[dict]:
    """Use the SDK's documented data mapping; bars[symbol] is a list, not a frame."""
    from datetime import datetime, timedelta

    received = datetime.fromisoformat(received_at.replace("Z", "+00:00"))
    if received.tzinfo is None:
        raise BrokerFailure("NAIVE_BROKER_TIMESTAMP")

    if feed != "iex":
        raise BrokerFailure("UNSUPPORTED_FEED")
    if not hasattr(barset, "data") or not isinstance(barset.data, dict):
        raise BrokerFailure("MALFORMED_BARSET")
    rows = barset.data.get(symbol, [])
    normalized = []
    for bar in rows:
        at = bar.timestamp
        if at.tzinfo is None:
            raise BrokerFailure("NAIVE_BROKER_TIMESTAMP")
        end = at + timedelta(minutes=5)
        if end > received:
            continue  # Current incomplete bar cannot become a completed strategy input.
        normalized.append(
            {
                "kind": "bar",
                "symbol": symbol,
                "bar_id": f"alpaca:{feed}:{symbol}:{at.isoformat()}",
                "start": at.isoformat(),
                "end": end.isoformat(),
                "available_at": received_at,
                "received_at": received_at,
                "open": decimal_text(bar.open, allow_zero=False),
                "high": decimal_text(bar.high, allow_zero=False),
                "low": decimal_text(bar.low, allow_zero=False),
                "close": decimal_text(bar.close, allow_zero=False),
                "volume": whole(bar.volume),
                "source": "alpaca",
                "feed": feed,
                "adjustment": "RAW",
                "complete": True,
            }
        )
    # Alpaca doesn't provide a revision counter. Identify observed content,
    # separately from the immutable response snapshot and observation time.
    for row in normalized:
        observed = {
            key: row[key]
            for key in ("bar_id", "open", "high", "low", "close", "volume", "adjustment")
        }
        row["revision_id"] = (
            "content:"
            + hashlib.sha256(
                json.dumps(observed, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
        )
    snapshot_id = hashlib.sha256(
        json.dumps(
            {
                "source": "alpaca",
                "feed": feed,
                "symbol": symbol,
                "received_at": received_at,
                "bars": normalized,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    from dobar_quant.data import validate_bar
    from dobar_quant.data.calendar import DataError

    for row in normalized:
        row["snapshot_id"] = snapshot_id
        row["quality"] = "VALID"
        try:
            validate_bar(row, now=received_at)
        except DataError as exc:
            raise BrokerFailure("INVALID_BROKER_BAR_" + exc.code) from exc
    return normalized


def normalize_trade_update(message: dict) -> dict:
    if message.get("stream") != "trade_updates" or not isinstance(message.get("data"), dict):
        raise BrokerFailure("UNEXPECTED_TRADE_STREAM_MESSAGE")
    data = message["data"]
    order = normalize_order(data.get("order", {}))
    identity = str(
        data.get("execution_id")
        or hashlib.sha256(
            json.dumps(data, sort_keys=True, separators=(",", ":"), default=str).encode()
        ).hexdigest()
    )
    return {
        "kind": "broker_order",
        "event_id": "alpaca:" + identity,
        "provider_event": data.get("event", "UNKNOWN"),
        **order,
    }


def _paper_connector(uri, **kwargs):
    """Lazy optional dependency, with redirects disabled before authentication."""
    from websockets.asyncio.client import connect
    from websockets.exceptions import InvalidStatus

    if uri != PAPER_STREAM:
        raise BrokerFailure("PAPER_ENDPOINT_REJECTED")

    class NoRedirectConnect(connect):
        def process_redirect(self, exc):
            if isinstance(exc, InvalidStatus) and 300 <= exc.response.status_code < 400:
                return BrokerFailure("BROKER_REDIRECT_REJECTED")
            return exc

    return NoRedirectConnect(uri, **kwargs)


class PaperTradeStream:
    def __init__(self, credentials: PaperCredentials, *, read_authorized=False):
        self._credentials = credentials
        self._authorized = read_authorized is True

    async def listen(self, deliver, *, connector=None):
        import asyncio

        if not self._authorized:
            raise BrokerFailure("PAPER_ACCESS_NOT_AUTHORIZED")
        factory = connector or _paper_connector
        loss_reason = "BROKER_STREAM_LOST"
        connection_id = uuid4().hex
        try:
            connection = factory(
                PAPER_STREAM,
                proxy=None,
                max_size=524288,
                open_timeout=10,
                close_timeout=5,
                ping_interval=20,
                ping_timeout=20,
            )
            async with connection as ws:
                # Trusted fake connectors are only dependency injection in tests.
                # The real connector retains the exact URI without redirects.
                if connector is None and connection.uri != PAPER_STREAM:
                    raise BrokerFailure("PAPER_ENDPOINT_REJECTED")
                await asyncio.wait_for(
                    ws.send(
                        json.dumps(
                            {
                                "action": "auth",
                                "key": self._credentials.key_id,
                                "secret": self._credentials.secret_key,
                            }
                        )
                    ),
                    timeout=10,
                )
                auth = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
                if (
                    not isinstance(auth, dict)
                    or not isinstance(auth.get("data"), dict)
                    or auth.get("stream") != "authorization"
                    or auth.get("data", {}).get("status") != "authorized"
                ):
                    raise BrokerFailure("BROKER_AUTH_FAILED")
                await asyncio.wait_for(
                    ws.send(
                        json.dumps({"action": "listen", "data": {"streams": ["trade_updates"]}})
                    ),
                    timeout=10,
                )
                listening = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
                if (
                    not isinstance(listening, dict)
                    or listening.get("stream") != "listening"
                    or not isinstance(listening.get("data"), dict)
                    or listening.get("data", {}).get("streams") != ["trade_updates"]
                ):
                    raise BrokerFailure("BROKER_SUBSCRIPTION_FAILED")
                async for raw in ws:
                    message = json.loads(raw)
                    deliver(normalize_trade_update(message))
        except BrokerFailure as exc:
            loss_reason = exc.code
            raise
        except asyncio.CancelledError:
            loss_reason = "BROKER_STREAM_CANCELED"
            raise
        finally:
            # Normal close and CancelledError are loss of recovery evidence too.
            # Reconnection requires a new, explicitly authorized instance.
            self._authorized = False
            deliver(
                {
                    "kind": (
                        "authentication_failure"
                        if loss_reason == "BROKER_AUTH_FAILED"
                        else "system_resume"
                    ),
                    "event_id": "paper-stream-disconnected:" + connection_id,
                    "reason": loss_reason,
                    "slept_seconds": 0,
                }
            )


class AlpacaPaperData:
    """Read-only IEX data, constructed separately from execution authority."""

    def __init__(self, credentials: PaperCredentials, *, read_authorized=False, transport=None):
        from alpaca.data.historical import StockHistoricalDataClient

        self._reads = read_authorized is True
        self._client = StockHistoricalDataClient(credentials.key_id, credentials.secret_key)
        self._client._session.close()
        self._client._session = _session(
            transport=transport, data_only=True, authorize=lambda *_: self._reads
        )
        self._client._retry = 0

    def bars(self, symbol, *, start, end, received_at):
        from datetime import timedelta
        from alpaca.data.models import BarSet
        from alpaca.data.requests import StockBarsRequest
        from alpaca.data.enums import DataFeed, Adjustment
        from alpaca.data.timeframe import TimeFrame, TimeFrameUnit

        if (
            start.tzinfo is None
            or end.tzinfo is None
            or end <= start
            or end - start > timedelta(days=31)
        ):
            raise ValueError("INVALID_HISTORY_WINDOW")
        request = StockBarsRequest(
            symbol_or_symbols=symbol,
            start=start,
            end=end,
            timeframe=TimeFrame(5, TimeFrameUnit.Minute),
            feed=DataFeed.IEX,
            adjustment=Adjustment.RAW,
        )
        # The SDK convenience method paginates without a completion bound.
        # Use its public transport + models with explicit token/page/deadline
        # bounds, returning nothing if any page fails. No feed fallback.
        params = request.to_request_fields()
        params["limit"] = 10000
        rows, seen_tokens, seen_bars = [], set(), set()
        deadline = time.monotonic() + 60
        for _ in range(20):
            if time.monotonic() >= deadline:
                raise BrokerFailure("BAR_HISTORY_DEADLINE")
            response = self._client.get("/stocks/bars", data=params)
            if time.monotonic() >= deadline:
                raise BrokerFailure("BAR_HISTORY_DEADLINE")
            if not isinstance(response, dict) or not isinstance(response.get("bars"), dict):
                raise BrokerFailure("MALFORMED_BAR_HISTORY")
            if any(key != symbol for key in response["bars"]):
                raise BrokerFailure("UNEXPECTED_BAR_SYMBOL")
            page = response["bars"].get(symbol, [])
            if not isinstance(page, list) or len(page) > 10000:
                raise BrokerFailure("MALFORMED_BAR_HISTORY")
            for raw in page:
                if not isinstance(raw, dict) or not raw.get("t"):
                    raise BrokerFailure("MALFORMED_BAR_HISTORY")
                if raw["t"] in seen_bars:
                    raise BrokerFailure("DUPLICATE_BAR_HISTORY")
                seen_bars.add(raw["t"])
                rows.append(raw)
            token = response.get("next_page_token")
            if token is None:
                return normalize_barset(
                    BarSet({symbol: rows}), symbol, feed="iex", received_at=received_at
                )
            if not isinstance(token, str) or not token or token in seen_tokens:
                raise BrokerFailure("BAR_HISTORY_CURSOR_STALLED")
            seen_tokens.add(token)
            params["page_token"] = token
        raise BrokerFailure("BAR_HISTORY_INCOMPLETE")

    def latest_quote(self, symbol, *, received_at):
        from datetime import datetime
        from alpaca.data.requests import StockLatestQuoteRequest
        from alpaca.data.enums import DataFeed

        quotes = self._client.get_stock_latest_quote(
            StockLatestQuoteRequest(symbol_or_symbols=symbol, feed=DataFeed.IEX)
        )
        if symbol not in quotes:
            raise BrokerFailure("QUOTE_UNAVAILABLE")
        quote = quotes[symbol]
        bid = decimal_text(quote.bid_price, allow_zero=False)
        ask = decimal_text(quote.ask_price, allow_zero=False)
        received = datetime.fromisoformat(received_at.replace("Z", "+00:00"))
        if (
            quote.timestamp.tzinfo is None
            or received.tzinfo is None
            or quote.timestamp > received
            or Decimal(bid) > Decimal(ask)
        ):
            raise BrokerFailure("INVALID_QUOTE")
        return {
            "kind": "quote",
            "symbol": symbol,
            "bid": bid,
            "ask": ask,
            "observed_at": quote.timestamp.isoformat(),
            "received_at": received_at,
            "source": "alpaca",
            "feed": "iex",
        }

    def close(self):
        self._client._session.close()
