from __future__ import annotations

import socket

import pytest
from acceptance_contract import FakeBroker, canonical_config
from production_driver import create_driver


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Core tests permit no network")
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(socket.socket, "sendto", forbidden)


@pytest.fixture
def make_engine(tmp_path):
    engines = []

    def make(*, mode="SIMULATED", broker=None, **overrides):
        broker = broker or FakeBroker()
        workdir = tmp_path / f"engine-{len(engines)}"
        engine = create_driver(workdir=workdir, config=canonical_config(mode=mode, **overrides), broker=broker)
        engines.append(engine)
        return engine, broker

    yield make
    for engine in reversed(engines):
        engine.close()
