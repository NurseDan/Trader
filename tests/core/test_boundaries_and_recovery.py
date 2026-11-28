from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from acceptance_contract import FakeBroker, arm_paper, canonical_config, proposal
from production_driver import create_driver

from dobar_quant.domain import DomainError


def child_environment():
    root = Path(__file__).resolve().parents[2]
    return {"PYTHONPATH": os.pathsep.join([str(root / "src"), str(root / "tests" / "acceptance")]),
            "PYTHONNOUSERSITE": "1"}


def test_account_ownership_is_independent_of_database_path_and_persists(make_engine):
    first, _ = make_engine(mode="BROKER_PAPER")
    arm_paper(first)
    second, _ = make_engine(mode="BROKER_PAPER")
    assert second.command("paper_preflight", {"command_id": "concurrent"})["code"] == "ACCOUNT_ALREADY_OWNED"
    first.close()
    assert second.command("paper_preflight", {"command_id": "different-database"})["code"] == "ACCOUNT_DATABASE_BINDING_CONFLICT"
    assert second.snapshot()["paper_dispatch_armed"] is False


def test_os_process_cannot_own_same_database_or_account(make_engine):
    engine, _ = make_engine(mode="BROKER_PAPER")
    arm_paper(engine)
    program = '''
import sys
from pathlib import Path
from dobar_quant.domain import DomainError
from dobar_quant.engine import Engine
from dobar_quant.locks import AccountOwnership
for kind in ("database", "account"):
    try:
        obj = Engine(Path(sys.argv[1])) if kind == "database" else AccountOwnership("paper-fixture-account", "other-db", registry_dir=Path(sys.argv[2]))
    except DomainError as exc:
        print(exc.code)
    else:
        obj.close()
        raise SystemExit("lock unexpectedly acquired")
'''
    result = subprocess.run([sys.executable, "-c", program, str(engine.workdir), str(engine.inputs.account_registry_dir)], capture_output=True, text=True, check=True, timeout=10, env=child_environment())
    assert result.stdout.splitlines() == ["DATABASE_ALREADY_OWNED", "ACCOUNT_ALREADY_OWNED"]


def test_abrupt_process_exit_preserves_committed_reservation_and_receipt(tmp_path):
    workdir = tmp_path / "abrupt"
    program = '''
import os, sys
from pathlib import Path
from acceptance_contract import FakeBroker, canonical_config, proposal
from production_driver import create_driver
engine = create_driver(workdir=Path(sys.argv[1]), config=canonical_config(mode="SIMULATED"), broker=FakeBroker())
assert engine.command("propose", proposal("durable-before-exit"))["accepted"]
os._exit(23)
'''
    result = subprocess.run([sys.executable, "-c", program, str(workdir)], capture_output=True, text=True, timeout=10, env=child_environment())
    assert result.returncode == 23, result.stderr
    engine = create_driver(workdir=workdir, config=canonical_config(mode="SIMULATED"), broker=FakeBroker())
    try:
        state = engine.snapshot(durable=True)
        assert len(state["orders"]) == 1
        assert state["cash"]["reserved"] == "400.00"
        assert state["outbox"][0]["state"] == "PREPARED"
        assert engine.command("propose", proposal("durable-before-exit"))["intent_id"] == state["orders"][0]["intent_id"]
        assert len(engine.snapshot()["orders"]) == 1
    finally:
        engine.close()


def test_consistent_backup_preserves_journal_receipts_and_cannot_overwrite(make_engine, tmp_path):
    engine, _ = make_engine()
    receipt = engine.command("propose", proposal("to-backup"))
    path = tmp_path / "backup.sqlite"
    engine.backup(path)
    with sqlite3.connect(path) as copy:
        assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert copy.execute("SELECT count(*) FROM commands WHERE command_id='to-backup'").fetchone()[0] == 1
        assert copy.execute("SELECT count(*) FROM journal").fetchone()[0] == 1
    with pytest.raises(DomainError, match="BACKUP_DESTINATION_EXISTS"):
        engine.backup(path)
    assert engine.command_receipt("to-backup") == receipt


def test_append_only_journal_and_hash_detect_state_tampering(make_engine):
    engine, _ = make_engine()
    with pytest.raises(sqlite3.DatabaseError, match="append only"):
        engine.store.conn.execute("DELETE FROM journal")
    engine.store.conn.execute("UPDATE account_state SET payload='{}' WHERE id=1")
    with pytest.raises(DomainError, match="STATE_INTEGRITY_FAILURE"):
        engine.snapshot()
    with pytest.raises(DomainError, match="STATE_INTEGRITY_FAILURE"):
        engine.dispatch()


class EvidenceBroker(FakeBroker):
    def get_clock(self):
        return {"state": "OPEN", "at": "2026-11-23T14:35:01Z", "next_open": "2026-11-24T14:30:00Z", "next_close": "2026-11-23T21:00:00Z"}

    def get_asset(self, symbol):
        return {"symbol": symbol, "asset_id": "fixture-" + symbol, "eligible": True,
                "asset_class": "us_equity", "currency": "USD", "quantity_increment": 1}


def prepare_external_contract(engine):
    """Explicit fake clock/evidence exercising production checks, no network."""
    engine.inputs.allow_fixture_provenance = False
    engine.inputs.calendar.authoritative = True
    for symbol in engine.config["symbols"]:
        engine.deliver({"kind": "quote", "event_id": "provenance-" + symbol, "symbol": symbol,
                        "bid": "99.99", "ask": "100.01", "observed_at": engine.now, "received_at": engine.now,
                        "source": "alpaca", "feed": "iex"})


def test_external_paper_total_cash_never_implies_settled_cash(make_engine):
    engine, _ = make_engine(mode="BROKER_PAPER", data_mode="LIVE", broker=EvidenceBroker())
    prepare_external_contract(engine)
    # Even the legacy fixture Boolean is insufficient after fixture provenance is
    # disabled. Production requires independently bound, current cash evidence.
    assert engine.inputs.settled_cash_verified is True
    assert engine.command("paper_preflight", {"command_id": "unverified"})["code"] == "SETTLED_CASH_UNVERIFIED"
    assert engine.snapshot()["paper_dispatch_armed"] is False


def test_external_readiness_requires_account_bound_cash_clock_and_asset_evidence(make_engine):
    engine, broker = make_engine(mode="BROKER_PAPER", data_mode="LIVE", broker=EvidenceBroker())
    prepare_external_contract(engine)
    engine.inputs.settled_cash_evidence = {"account_ref": "paper-fixture-account", "amount": "10000.00", "as_of": engine.now, "source": "explicit-test-ledger-evidence"}
    ready = engine.command("paper_preflight", {"command_id": "verified"})
    assert ready["accepted"] is True
    assert engine.snapshot()["paper_dispatch_armed"] is False
    engine.advance("2026-11-23T14:35:04Z")
    # Quotes and broker clock age independently. Either stale input keeps writes
    # closed; neither cash evidence nor a read-only preflight is write authority.
    assert engine.command("propose", dict(proposal(), decision_at=engine.now))["accepted"] is False
    assert broker.submit_calls == []


def test_paper_arm_cannot_outlive_scope_session_or_network_failure(make_engine):
    engine, broker = make_engine(mode="BROKER_PAPER")
    arm_paper(engine)
    engine.deliver({"kind": "system_resume", "reason": "BROKER_STREAM_LOST", "slept_seconds": 0})
    assert engine.snapshot()["paper_dispatch_armed"] is False
    assert engine.snapshot()["gate"]["recovery_required"] is True
    assert engine.command("propose", proposal())["code"] == "RECOVERY_REQUIRED"
    assert engine.command("reconcile", {"command_id": "first-disconnect-recovery"})["accepted"]
    arm_paper(engine, command_id="second-arm")
    engine.deliver({"kind": "system_resume", "reason": "BROKER_STREAM_LOST", "slept_seconds": 0})
    assert engine.snapshot()["paper_dispatch_armed"] is False
    assert engine.snapshot()["gate"]["recovery_required"] is True
    engine.crash_restart()
    assert engine.snapshot()["paper_dispatch_armed"] is False
    assert broker.submit_calls == []
