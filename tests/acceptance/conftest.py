"""Offline acceptance harness. Product adapter absence is an explicit failure."""
from __future__ import annotations

import importlib
import os
from pathlib import Path
import socket
import subprocess
import pytest

from acceptance_contract import FakeBroker, canonical_config


@pytest.fixture(autouse=True)
def isolated_no_network(monkeypatch, tmp_path):
    def deny(*args, **kwargs):
        raise AssertionError("Acceptance kit forbids network and subprocess I/O")

    monkeypatch.setattr(socket, "create_connection", deny)
    monkeypatch.setattr(socket, "getaddrinfo", deny)
    monkeypatch.setattr(socket.socket, "connect", deny)
    monkeypatch.setattr(socket.socket, "connect_ex", deny)
    monkeypatch.setattr(socket.socket, "sendto", deny)
    if hasattr(socket.socket, "sendmsg"):
        monkeypatch.setattr(socket.socket, "sendmsg", deny)
    monkeypatch.setattr(subprocess, "Popen", deny)
    for key in list(os.environ):
        if key.startswith(("APCA_", "ALPACA_", "DQ_ALPACA_", "DQ_ROBINHOOD_",
                           "DQ_BROKER_", "ROBINHOOD_", "OPENAI_",
                           "ANTHROPIC_", "NEWS_API", "REDDIT_", "TWITTER_")):
            monkeypatch.delenv(key, raising=False)
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
                "http_proxy", "https_proxy", "all_proxy", "no_proxy",
                "TRADING_MODE", "DATABASE_URL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def driver_factory(tmp_path, isolated_no_network):
    reference = os.environ.get("DQ_ACCEPTANCE_DRIVER")
    if not reference or ":" not in reference:
        pytest.fail(
            "PRODUCT_ADAPTER_NOT_IMPLEMENTED: set DQ_ACCEPTANCE_DRIVER="
            "your_module:create_driver after implementing the production adapter. "
            "This handoff supplies acceptance tests, not a passing product.",
            pytrace=False,
        )
    module_name, name = reference.rsplit(":", 1)
    factory = getattr(importlib.import_module(module_name), name)
    instances = []

    def create(*, config=None, broker=None):
        broker = broker or FakeBroker()
        workdir = Path(tmp_path) / f"case-{len(instances)}"
        workdir.mkdir()
        driver = factory(workdir=workdir,
                         config=canonical_config() if config is None else config,
                         broker=broker)
        instances.append(driver)
        assert driver.snapshot()["paper_dispatch_armed"] is False
        return driver, broker

    yield create
    for driver in reversed(instances):
        driver.close()
