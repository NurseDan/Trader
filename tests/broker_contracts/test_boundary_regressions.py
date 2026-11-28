"""Offline integration regressions from independent adapter review."""

import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from alpaca.data.models import BarSet
from requests import Request
from websockets.exceptions import InvalidStatus
from websockets.http11 import Response
from websockets.datastructures import Headers

from dobar_quant.brokers.alpaca_paper import (
    AlpacaPaperData,
    BrokerFailure,
    PaperCredentials,
    PaperTradeStream,
    PAPER_STREAM,
    _paper_connector,
    _session,
    normalize_barset,
)
from dobar_quant.data import validate_bar
from test_paper import Transport

VALUE = {
    "t": "2026-11-23T14:30:00Z",
    "o": 100,
    "h": 101,
    "l": 99,
    "c": 100,
    "v": 1000,
    "n": 5,
    "vw": 100,
}
AUTH = {"stream": "authorization", "data": {"status": "authorized"}}
ACK = {"stream": "listening", "data": {"streams": ["trade_updates"]}}
CREDS = PaperCredentials("fixture-key", "fixture-secret")


def test_requests_explicit_none_timeout_is_overridden_at_final_boundary():
    transport = Transport(lambda _: (200, {}, {}))
    session = _session(transport=transport, authorize=lambda *_: True)
    session.send(
        Request("GET", "https://paper-api.alpaca.markets/v2/account").prepare(), timeout=None
    )
    assert transport.calls[0][1]["timeout"] == (5, 10)
    session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "location", [PAPER_STREAM, "wss://api.alpaca.markets/stream", "wss://untrusted.example/stream"]
)
async def test_real_connector_rejects_handshake_redirect_before_second_connection(location):
    attempts, aborts = [], []
    connector = _paper_connector(PAPER_STREAM, proxy=None)
    redirect = InvalidStatus(Response(307, "Temporary Redirect", Headers({"Location": location})))

    async def handshake(*_):
        raise redirect

    async def create():
        attempts.append(connector.uri)
        return SimpleNamespace(
            handshake=handshake, transport=SimpleNamespace(abort=lambda: aborts.append(True))
        )

    connector.create_connection = create
    with pytest.raises(BrokerFailure, match="BROKER_REDIRECT_REJECTED"):
        await connector
    assert attempts == [PAPER_STREAM] and aborts == [True]
    assert connector.uri == PAPER_STREAM


class Socket:
    def __init__(self, replies=None, ending=None):
        self.replies = iter([AUTH, ACK] if replies is None else replies)
        self.sent, self.ending = [], ending
        self.waiting = asyncio.Event()

    async def send(self, message):
        self.sent.append(json.loads(message))

    async def recv(self):
        value = next(self.replies)
        if value == "WAIT":
            self.waiting.set()
            await asyncio.Future()
        return json.dumps(value)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.ending == "WAIT":
            self.waiting.set()
            await asyncio.Future()
        if self.ending:
            raise self.ending
        raise StopAsyncIteration


class Connection:
    def __init__(self, socket):
        self.socket = socket
        self.exited = False

    async def __aenter__(self):
        return self.socket

    async def __aexit__(self, *_):
        self.exited = True


@pytest.mark.asyncio
async def test_normal_stream_closure_disarms_and_each_loss_has_unique_identity():
    events, connections = [], []
    for _ in range(2):
        stream = PaperTradeStream(CREDS, read_authorized=True)
        connection = Connection(Socket())
        connections.append(connection)
        await stream.listen(events.append, connector=lambda *_, **kw: connection)
        assert stream._authorized is False and connection.exited
        with pytest.raises(BrokerFailure, match="PAPER_ACCESS_NOT_AUTHORIZED"):
            await stream.listen(events.append, connector=lambda *_, **kw: connection)
    assert len(events) == 2 and len({e["event_id"] for e in events}) == 2
    assert all(e["kind"] == "system_resume" for e in events)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "replies,code",
    [
        ([{"stream": "authorization", "data": {"status": "unauthorized"}}], "BROKER_AUTH_FAILED"),
        ([AUTH, {"stream": "listening", "data": {"streams": []}}], "BROKER_SUBSCRIPTION_FAILED"),
        (
            [AUTH, {"stream": "listening", "data": {"streams": ["quotes"]}}],
            "BROKER_SUBSCRIPTION_FAILED",
        ),
        ([AUTH, {"stream": "listening", "data": []}], "BROKER_SUBSCRIPTION_FAILED"),
    ],
)
async def test_stream_authentication_and_subscription_failure_disarm(replies, code):
    socket, events = Socket(replies), []
    connection = Connection(socket)
    stream = PaperTradeStream(CREDS, read_authorized=True)
    with pytest.raises(BrokerFailure, match=code):
        await stream.listen(events.append, connector=lambda *_, **kw: connection)
    assert not stream._authorized and connection.exited
    assert events[-1]["reason"] == code
    assert events[-1]["kind"] == (
        "authentication_failure" if code == "BROKER_AUTH_FAILED" else "system_resume"
    )
    assert len(socket.sent) == (1 if code == "BROKER_AUTH_FAILED" else 2)


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["authentication", "subscription", "listening"])
async def test_cancellation_at_every_stream_phase_disarms(stage):
    socket = Socket(
        ["WAIT"]
        if stage == "authentication"
        else [AUTH, "WAIT"]
        if stage == "subscription"
        else [AUTH, ACK],
        ending="WAIT",
    )
    stream, events = PaperTradeStream(CREDS, read_authorized=True), []
    connection = Connection(socket)
    task = asyncio.create_task(stream.listen(events.append, connector=lambda *_, **kw: connection))
    await asyncio.wait_for(socket.waiting.wait(), timeout=1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert stream._authorized is False and connection.exited
    assert len(events) == 1 and events[0]["reason"] == "BROKER_STREAM_CANCELED"


@pytest.mark.asyncio
async def test_stream_authentication_wait_has_finite_deadline(monkeypatch):
    original = asyncio.wait_for
    timeouts = []

    async def short_wait(awaitable, timeout):
        timeouts.append(timeout)
        return await original(awaitable, timeout=0.01)

    monkeypatch.setattr(asyncio, "wait_for", short_wait)
    stream, events = PaperTradeStream(CREDS, read_authorized=True), []
    connection = Connection(Socket(["WAIT"]))
    with pytest.raises(TimeoutError):
        await stream.listen(events.append, connector=lambda *_, **kw: connection)
    assert timeouts == [10, 10] and not stream._authorized
    assert len(events) == 1 and connection.exited


def test_real_sdk_bars_pass_production_validator_with_stable_revision_provenance():
    received = "2026-11-23T14:35:01Z"
    bars = BarSet({"XONE": [VALUE]})
    row = normalize_barset(bars, "XONE", feed="iex", received_at=received)[0]
    assert validate_bar(row, now=received)["adjustment"] == "RAW"
    assert row == normalize_barset(bars, "XONE", feed="iex", received_at=received)[0]
    later = normalize_barset(bars, "XONE", feed="iex", received_at="2026-11-23T14:36:01Z")[0]
    revised = normalize_barset(
        BarSet({"XONE": [{**VALUE, "c": 100.5}]}), "XONE", feed="iex", received_at=received
    )[0]
    assert row["revision_id"] == later["revision_id"]
    assert row["snapshot_id"] != later["snapshot_id"]
    assert revised["revision_id"] != row["revision_id"]


def read_bars(transport):
    client = AlpacaPaperData(CREDS, read_authorized=True, transport=transport)
    try:
        return client.bars(
            "XONE",
            start=datetime(2026, 11, 23, 14, 30, tzinfo=timezone.utc),
            end=datetime(2026, 11, 23, 14, 40, tzinfo=timezone.utc),
            received_at="2026-11-23T14:40:01Z",
        )
    finally:
        client.close()


def test_explicit_market_data_pages_return_only_complete_canonical_history():
    transport = Transport(
        lambda r: (
            200,
            {
                "bars": {
                    "XONE": [
                        {**VALUE, "t": "2026-11-23T14:35:00Z"} if "page_token=" in r.url else VALUE
                    ]
                },
                "next_page_token": None if "page_token=" in r.url else "page2",
            },
            {},
        )
    )
    rows = read_bars(transport)
    assert len(rows) == 2 and len(transport.calls) == 2
    for row in rows:
        validate_bar(row, now="2026-11-23T14:40:01Z")


def test_stalled_market_data_cursor_fails_without_returning_partial_rows():
    transport = Transport(
        lambda r: (
            200,
            {
                "bars": {"XONE": [] if "page_token=" in r.url else [VALUE]},
                "next_page_token": "stalled",
            },
            {},
        )
    )
    with pytest.raises(BrokerFailure, match="BAR_HISTORY_CURSOR_STALLED"):
        read_bars(transport)
    assert len(transport.calls) == 2


def test_market_data_page_count_is_bounded():
    calls = [0]

    def handler(_):
        calls[0] += 1
        return 200, {"bars": {"XONE": []}, "next_page_token": str(calls[0])}, {}

    transport = Transport(handler)
    with pytest.raises(BrokerFailure, match="BAR_HISTORY_INCOMPLETE"):
        read_bars(transport)
    assert len(transport.calls) == 20


def test_market_data_deadline_fails_without_returning_partial_rows(monkeypatch):
    import dobar_quant.brokers.alpaca_paper as module

    times = iter([0, 0, 60])
    monkeypatch.setattr(module.time, "monotonic", lambda: next(times))
    transport = Transport(lambda r: (200, {"bars": {"XONE": [VALUE]}, "next_page_token": None}, {}))
    with pytest.raises(BrokerFailure, match="BAR_HISTORY_DEADLINE"):
        read_bars(transport)
    assert len(transport.calls) == 1
