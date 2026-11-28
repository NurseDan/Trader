"""Every ordinary Python test is offline; process tests only start local code."""

import os
import socket

import pytest


@pytest.fixture(autouse=True)
def no_outbound_network(monkeypatch):
    def denied(*args, **kwargs):
        raise AssertionError("Ordinary tests cannot use external network I/O")

    monkeypatch.setattr(socket, "create_connection", denied)
    monkeypatch.setattr(socket, "getaddrinfo", denied)
    monkeypatch.setattr(socket.socket, "connect", denied)
    monkeypatch.setattr(socket.socket, "connect_ex", denied)
    monkeypatch.setattr(socket.socket, "sendto", denied)
    for key in list(os.environ):
        if key.startswith(
            (
                "APCA_",
                "ALPACA_",
                "DQ_ALPACA_",
                "DQ_ROBINHOOD_",
                "DQ_BROKER_",
                "ROBINHOOD_",
                "OPENAI_",
                "ANTHROPIC_",
                "NEWS_API",
                "REDDIT_",
                "TWITTER_",
            )
        ):
            monkeypatch.delenv(key, raising=False)
