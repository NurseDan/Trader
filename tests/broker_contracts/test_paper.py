import json
from uuid import uuid4
import pytest
from requests import Response
from requests.adapters import BaseAdapter
from dobar_quant.brokers.alpaca_paper import (
    AlpacaPaperBroker,
    BrokerFailure,
    PaperCredentials,
    normalize_barset,
    normalize_trade_update,
)


class Transport(BaseAdapter):
    def __init__(self, handler):
        self.handler, self.calls = handler, []

    def send(self, request, **kwargs):
        self.calls.append((request, kwargs))
        code, data, headers = self.handler(request)
        response = Response()
        response.status_code, response.request, response.headers = code, request, headers
        response._content = json.dumps(data).encode()
        response.url = request.url
        return response

    def close(self):
        pass


ACCOUNT = {
    "id": str(uuid4()),
    "account_number": "fixture",
    "status": "ACTIVE",
    "currency": "USD",
    "buying_power": "10000",
    "cash": "10000",
    "equity": "10000",
    "portfolio_value": "10000",
    "pattern_day_trader": False,
    "trading_blocked": False,
    "transfers_blocked": False,
    "account_blocked": False,
    "created_at": "2026-11-23T14:00:00Z",
    "trade_suspended_by_user": False,
    "multiplier": "1",
    "shorting_enabled": False,
    "long_market_value": "0",
    "short_market_value": "0",
    "initial_margin": "0",
    "maintenance_margin": "0",
    "last_equity": "10000",
    "last_maintenance_margin": "0",
    "daytrade_count": 0,
    "options_approved_level": 0,
    "options_trading_level": 0,
}
ORDER = {
    "id": str(uuid4()),
    "client_order_id": "fixture-intent",
    "created_at": "2026-11-23T14:35:02Z",
    "updated_at": "2026-11-23T14:35:02Z",
    "submitted_at": "2026-11-23T14:35:02Z",
    "asset_id": str(uuid4()),
    "symbol": "XONE",
    "asset_class": "us_equity",
    "qty": "4",
    "filled_qty": "0",
    "filled_avg_price": None,
    "order_class": "simple",
    "order_type": "limit",
    "type": "limit",
    "side": "buy",
    "time_in_force": "day",
    "limit_price": "100.00",
    "status": "accepted",
    "extended_hours": False,
}
REQUEST = {
    "symbol": "XONE",
    "side": "buy",
    "qty": 4,
    "order_type": "LIMIT",
    "time_in_force": "DAY",
    "limit_price": "100.00",
    "client_order_id": "fixture-intent",
}


def broker(transport, **kwargs):
    return AlpacaPaperBroker(
        PaperCredentials("fixture-key", "fixture-secret"), transport=transport, **kwargs
    )


def test_sdk_fixed_paper_route_and_default_no_account_access(monkeypatch):
    t = Transport(lambda r: (200, ACCOUNT, {}))
    monkeypatch.setenv("HTTPS_PROXY", "https://evil.example")
    b = broker(t)
    assert b._client._base_url.value == "https://paper-api.alpaca.markets"
    assert b._client._sandbox is True
    with pytest.raises(BrokerFailure, match="PAPER_ACCESS_NOT_AUTHORIZED"):
        b.get_account()
    assert t.calls == []


def test_real_sdk_model_request_and_order_mapping():
    def handler(r):
        return (200, ACCOUNT if r.method == "GET" else ORDER, {})

    t = Transport(handler)
    b = broker(t, read_authorized=True, write_authorizer=lambda *_: True)
    account = b.get_account()
    assert account["settled_cash_verified"] is False and account["settled_cash"] is None
    o = b.submit(REQUEST)
    assert o["status"] == "ACKNOWLEDGED" and o["filled_qty"] == 0
    sent, options = t.calls[-1]
    body = json.loads(sent.body)
    assert sent.url == "https://paper-api.alpaca.markets/v2/orders"
    assert body["client_order_id"] == "fixture-intent" and body["limit_price"] == 100.0
    assert body["time_in_force"] == "day" and body["order_class"] == "simple"
    assert options["verify"] is True and not options.get("proxies")
    assert options["timeout"] == (5, 10)


@pytest.mark.parametrize("status", [301, 302, 307, 308, 401, 403, 429])
def test_redirect_auth_throttle_fail_without_retry(status):
    t = Transport(
        lambda r: (
            status,
            {},
            {"Location": "https://api.alpaca.markets/v2/account", "Retry-After": "5"},
        )
    )
    b = broker(t, read_authorized=True)
    with pytest.raises(BrokerFailure):
        b.get_account()
    assert len(t.calls) == 1


def test_final_sdk_origin_change_blocked_before_transport():
    t = Transport(lambda r: (200, ACCOUNT, {}))
    b = broker(t, read_authorized=True)
    b._client._base_url = "https://api.alpaca.markets"
    with pytest.raises(BrokerFailure, match="PAPER_ENDPOINT_REJECTED"):
        b.get_account()
    assert t.calls == []


def test_mutation_needs_authority_and_bound_account():
    t = Transport(lambda r: (200, ACCOUNT, {}))
    b = broker(t, read_authorized=True)
    b.get_account()
    with pytest.raises(BrokerFailure, match="PAPER_ACCESS_NOT_AUTHORIZED"):
        b.submit(REQUEST)
    assert len(t.calls) == 1


@pytest.mark.parametrize(
    "change",
    [
        {"qty": True},
        {"qty": 1.2},
        {"side": "typo"},
        {"limit_price": "NaN"},
        {"order_type": "MARKET"},
        {"notional": "20"},
        {"extended_hours": True},
    ],
)
def test_invalid_order_rejected_locally(change):
    t = Transport(lambda r: (200, ACCOUNT, {}))
    b = broker(t, read_authorized=True)
    with pytest.raises(BrokerFailure):
        b.submit({**REQUEST, **change})
    assert t.calls == []


def test_barset_maps_two_symbols_using_real_sdk_models():
    from alpaca.data.models import BarSet

    values = {
        "t": "2026-11-23T14:30:00Z",
        "o": 100,
        "h": 101,
        "l": 99,
        "c": 100,
        "v": 1000,
        "n": 5,
        "vw": 100,
    }
    bars = BarSet({"XONE": [values], "XTWO": [{**values, "o": 200, "h": 201, "l": 199, "c": 200}]})
    rows = normalize_barset(bars, "XONE", feed="iex", received_at="2026-11-23T14:35:01Z")
    assert len(rows) == 1 and rows[0]["symbol"] == "XONE" and rows[0]["close"] == "100.0"
    assert normalize_barset(bars, "MISSING", feed="iex", received_at="2026-11-23T14:35:01Z") == []


def test_trade_update_cumulative_mapping_and_stable_identity():
    raw = {
        "stream": "trade_updates",
        "data": {
            "event": "partial_fill",
            "timestamp": "2026-11-23T14:35:03Z",
            "order": {
                **ORDER,
                "status": "partially_filled",
                "filled_qty": "2",
                "filled_avg_price": "99.95",
            },
        },
    }
    event = normalize_trade_update(raw)
    assert event["filled_qty"] == 2 and event["status"] == "PARTIALLY_FILLED"
    assert event == normalize_trade_update(raw)


def test_history_pagination_uses_order_cursor_and_deduplicates_overlap():
    from urllib.parse import parse_qs, urlsplit

    many = [{**ORDER, "id": str(uuid4()), "client_order_id": f"o-{i}"} for i in range(501)]

    def handler(r):
        q = parse_qs(urlsplit(r.url).query)
        if "before_order_id" not in q:
            return 200, many[:500], {}
        assert q["before_order_id"] == [many[499]["id"]]
        return 200, many[498:], {}

    t = Transport(handler)
    b = broker(t, read_authorized=True)
    rows = b.list_orders()
    assert len(rows) == 501 and len(t.calls) == 2


def test_failed_later_page_never_returns_partial_history():
    many = [{**ORDER, "id": str(uuid4())} for _ in range(500)]
    t = Transport(lambda r: (500, {}, {}) if "before_order_id" in r.url else (200, many, {}))
    b = broker(t, read_authorized=True)
    with pytest.raises(BrokerFailure, match="BROKER_STATE_UNAVAILABLE"):
        b.list_orders()
    assert len(t.calls) == 2


def test_auth_failure_revokes_subsequent_access():
    t = Transport(lambda r: (401, {}, {}))
    b = broker(t, read_authorized=True)
    with pytest.raises(BrokerFailure, match="BROKER_AUTH_FAILED"):
        b.get_account()
    with pytest.raises(BrokerFailure, match="PAPER_ACCESS_NOT_AUTHORIZED"):
        b.get_positions()
    assert len(t.calls) == 1


def test_data_client_always_iex_five_minute_and_no_fallback():
    from datetime import datetime, timezone
    from dobar_quant.brokers.alpaca_paper import AlpacaPaperData

    t = Transport(
        lambda r: (
            200,
            {
                "bars": {
                    "XONE": [
                        {
                            "t": "2026-11-23T14:30:00Z",
                            "o": 100,
                            "h": 101,
                            "l": 99,
                            "c": 100,
                            "v": 1000,
                            "n": 5,
                            "vw": 100,
                        }
                    ]
                },
                "next_page_token": None,
            },
            {},
        )
    )
    d = AlpacaPaperData(PaperCredentials("fixture", "fixture"), read_authorized=True, transport=t)
    rows = d.bars(
        "XONE",
        start=datetime(2026, 11, 23, 14, 30, tzinfo=timezone.utc),
        end=datetime(2026, 11, 23, 14, 35, tzinfo=timezone.utc),
        received_at="2026-11-23T14:35:01Z",
    )
    assert rows[0]["feed"] == "iex"
    url = t.calls[0][0].url
    assert url.startswith("https://data.alpaca.markets/v2/stocks/bars?")
    assert "timeframe=5Min" in url and "feed=iex" in url and "adjustment=raw" in url


@pytest.mark.asyncio
async def test_trade_stream_auth_scope_and_disconnect_event():
    from dobar_quant.brokers.alpaca_paper import PaperTradeStream

    class Socket:
        sent = []

        def __init__(self):
            self.receives = 0

        async def send(self, msg):
            self.sent.append(json.loads(msg))

        async def recv(self):
            self.receives += 1
            if self.receives == 2:
                return json.dumps({"stream": "listening", "data": {"streams": ["trade_updates"]}})
            return json.dumps({"stream": "authorization", "data": {"status": "authorized"}})

        def __aiter__(self):
            return self

        async def __anext__(self):
            raise ConnectionError("fixture disconnect")

    class Connection:
        async def __aenter__(self):
            return Socket()

        async def __aexit__(self, *args):
            return False

    calls = []

    def connector(url, **kwargs):
        calls.append((url, kwargs))
        return Connection()

    stream = PaperTradeStream(PaperCredentials("fixture", "fixture"), read_authorized=True)
    events = []
    with pytest.raises(ConnectionError):
        await stream.listen(events.append, connector=connector)
    assert calls[0][0] == "wss://paper-api.alpaca.markets/stream"
    assert calls[0][1]["proxy"] is None
    assert Socket.sent[1] == {"action": "listen", "data": {"streams": ["trade_updates"]}}
    assert events[-1]["kind"] == "system_resume"
    with pytest.raises(BrokerFailure):
        await stream.listen(events.append, connector=connector)
    assert len(calls) == 1


def test_not_found_is_distinct_from_unavailable_positions():
    t = Transport(lambda r: (404, {"code": 40410000, "message": "fixture absent"}, {}))
    b = broker(t, read_authorized=True)
    assert b.lookup_by_client_order_id("fixture-unknown") is None
    t.handler = lambda r: (500, {"message": "fixture outage"}, {})
    with pytest.raises(BrokerFailure, match="BROKER_STATE_UNAVAILABLE"):
        b.get_positions()


def test_transport_submit_timeout_is_not_retried_or_reported_rejected():
    import requests

    def handler(r):
        if r.method == "POST":
            raise requests.Timeout("fixture accepted then timeout")
        return 200, ACCOUNT, {}

    t = Transport(handler)
    b = broker(t, read_authorized=True, write_authorizer=lambda *_: True)
    b.get_account()
    with pytest.raises(TimeoutError, match="BROKER_RESPONSE_UNKNOWN"):
        b.submit(REQUEST)
    assert len([r for r, _ in t.calls if r.method == "POST"]) == 1


def test_incomplete_broker_bar_is_not_exposed_as_completed():
    from alpaca.data.models import BarSet

    bars = BarSet(
        {
            "XONE": [
                {
                    "t": "2026-11-23T14:30:00Z",
                    "o": 100,
                    "h": 101,
                    "l": 99,
                    "c": 100,
                    "v": 1000,
                    "n": 5,
                    "vw": 100,
                }
            ]
        }
    )
    assert normalize_barset(bars, "XONE", feed="iex", received_at="2026-11-23T14:34:59Z") == []


def test_actual_overfill_evidence_is_preserved_for_engine_recovery():
    from dobar_quant.brokers.alpaca_paper import normalize_order

    order = normalize_order(
        {**ORDER, "filled_qty": "5", "filled_avg_price": "100", "status": "filled"}
    )
    assert order["qty"] == 4 and order["filled_qty"] == 5
    assert order["reported_overfill"] is True


def test_request_budget_reserves_read_cancel_capacity_and_does_not_sleep():
    from dobar_quant.brokers.alpaca_paper import RequestBudget

    now = [0.0]
    budget = RequestBudget(limit=3, submit_limit=2, clock=lambda: now[0])
    budget.consume("POST")
    budget.consume("POST")
    with pytest.raises(BrokerFailure, match="LOCAL_REQUEST_BUDGET") as error:
        budget.consume("POST")
    assert error.value.definitive_rejection is True
    budget.consume("GET")
    with pytest.raises(BrokerFailure):
        budget.consume("DELETE")
    now[0] = 61
    budget.consume("DELETE")


def test_authoritative_order_rejection_is_distinct_from_unknown_timeout():
    t = Transport(
        lambda r: (
            (200, ACCOUNT, {})
            if r.method == "GET"
            else (422, {"code": 42210000, "message": "invalid fixture order"}, {})
        )
    )
    b = broker(t, read_authorized=True, write_authorizer=lambda *_: True)
    b.get_account()
    with pytest.raises(BrokerFailure) as error:
        b.submit(REQUEST)
    assert error.value.code == "BROKER_REJECTED" and error.value.definitive_rejection is True
    assert len(t.calls) == 2
