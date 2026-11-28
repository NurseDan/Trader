"""Actual engine/API fixtures. No broker, account, key or market endpoint exists."""
from pathlib import Path
import socket

import pytest
from fastapi.testclient import TestClient

from dobar_quant.api import create_app
from dobar_quant.service import LocalService

TOKEN = "offline-test-control-token-that-is-not-a-secret"
ORIGIN = "http://127.0.0.1:8765"


@pytest.fixture(autouse=True)
def no_external_network(monkeypatch):
    # This guards in-process connections. Fixed job subprocesses use a minimal
    # environment and code with no network clients; OS network isolation is a
    # separate deployment boundary, not a claim made by this monkeypatch.
    def denied(*args, **kwargs):
        raise AssertionError("Unexpected socket connection in offline API test")
    monkeypatch.setattr(socket.socket, "connect", denied)
    monkeypatch.setattr(socket, "create_connection", denied)
    for name in tuple(__import__("os").environ):
        if name.startswith(("APCA_", "ALPACA_", "DQ_ALPACA_", "ROBINHOOD_", "DQ_ROBINHOOD_", "OPENAI_", "ANTHROPIC_")):
            monkeypatch.delenv(name, raising=False)


@pytest.fixture
def service(tmp_path: Path):
    instance = LocalService.build(tmp_path / "main", count=180)
    yield instance
    instance.close()


@pytest.fixture
def client(service):
    app = create_app(service, token=TOKEN, start_worker=False)
    with TestClient(app, base_url=ORIGIN) as browser:
        yield browser


@pytest.fixture
def auth():
    return {"Origin": ORIGIN, "X-DQ-Control-Token": TOKEN}
