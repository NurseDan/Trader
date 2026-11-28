import json
from pathlib import Path
import sqlite3
import time
from uuid import uuid4

import pytest

from dobar_quant.service import LocalService, backup_database


def wait_until(predicate, seconds=5):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("Condition did not arrive before the bounded test deadline")


def step(service, count=8):
    service.command("replay_step", {"command_id": uuid4().hex, "count": count})
    for _ in range(count):
        assert service.tick()


def test_background_replay_runs_without_browser_and_restart_is_stopped(tmp_path):
    directory = tmp_path / "active"
    service = LocalService.build(directory, count=101, replay_interval=0.01)
    service.start()
    initial = service.snapshot()
    assert service.command("replay_start", {"command_id": "run", "expected_state_version": initial["state_version"]})["accepted"]
    # No HTTP client or browser exists. The service itself owns all progress.
    wait_until(lambda: service.snapshot()["replay"]["cursor"] >= 10)
    service.command("replay_pause", {"command_id": "pause"})
    cursor = service.snapshot()["replay"]["cursor"]
    service.close()
    restored = LocalService.build(directory)
    try:
        state = restored.snapshot()
        assert state["replay"]["cursor"] == cursor
        assert state["replay"]["running"] is False
        assert state["replay"]["steps_remaining"] == 0
        assert state["gate"]["operator_stop"] is True
        assert state["paper_dispatch_armed"] is False
        assert restored.process_id != initial["service"]["id"]
        assert not restored.tick()
    finally:
        restored.close()


def test_sleep_watchdog_stops_and_requires_explicit_ready_simulation_resume(service):
    step(service)
    service.command("replay_start", {"command_id": "run-before-sleep", "expected_state_version": service.snapshot()["state_version"]})
    service._last_monotonic -= 60
    service._last_wall -= 60
    assert not service.tick()
    state = service.snapshot()
    assert state["replay"]["running"] is False
    assert state["gate"]["operator_stop"] is True
    assert state["gate"]["paused_strategies"] is True
    assert state["gate"]["recovery_required"] is False
    result = service.command("resume_normal", {"command_id": "safe-wake", "expected_state_version": state["state_version"]})
    assert result["accepted"]
    assert service.snapshot()["gate"]["paused_strategies"] is True


def test_online_backup_includes_wal_and_is_a_valid_restartable_ledger(service, tmp_path):
    step(service, 12)
    service.command("stop_new_orders", {"command_id": "backup-stop"})
    before = service.snapshot()
    backup = tmp_path / "restored" / "engine.sqlite"
    result = backup_database(Path(service.engine.database_path), backup)
    assert result["integrity_check"] == "ok"
    assert result["bytes"] > 0
    with sqlite3.connect(backup) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    with pytest.raises(ValueError, match="DESTINATION_EXISTS"):
        backup_database(Path(service.engine.database_path), backup)
    restored = LocalService.build(backup.parent)
    try:
        after = restored.snapshot()
        assert after["cash"] == before["cash"]
        assert after["positions"] == before["positions"]
        assert after["replay"]["cursor"] == before["replay"]["cursor"]
        assert after["gate"]["operator_stop"] is True
    finally:
        restored.close()


def test_dataset_change_does_not_reinterpret_existing_state(service):
    directory = service.engine.workdir
    service.close()
    with pytest.raises(ValueError, match="DATASET_CHANGED"):
        LocalService.build(directory, seed=99)


def test_dataset_summary_uses_only_observed_bars_and_persists(service):
    before = service.analysis_command("research", "start", {"command_id": "empty-observations"})
    assert before["code"] == "NO_COMPLETED_OBSERVATIONS"
    step(service, 12)
    state = service.snapshot()
    request = {"command_id": "observed-summary"}
    receipt = service.analysis_command("research", "start", request)
    assert receipt["accepted"]
    assert service.analysis_command("research", "start", request) == receipt
    wait_until(lambda: service.analysis("research")["jobs"][0]["status"] == "SUCCEEDED", seconds=10)
    job = service.analysis("research")["jobs"][0]
    assert job["result"]["rows"] == len(state["processed_bar_ids"])
    assert job["result"]["execution_authority"] == "NONE"
    assert job["result"]["external_cost_usd"] == "0.00"
    assert service.snapshot()["orders"] == state["orders"]
    directory = service.engine.workdir
    service.close()
    restored = LocalService.build(directory)
    try:
        assert restored.analysis("research")["jobs"][0]["result"] == job["result"]
        assert restored.analysis_command("research", "start", request) == receipt
    finally:
        restored.close()


def test_backtest_isolated_actual_engine_result_and_cancel(service):
    before = service.snapshot()
    first = service.analysis_command("backtest", "start", {"command_id": "first-backtest"})
    assert first["accepted"]
    wait_until(lambda: service.analysis("backtest")["runs"][0]["status"] not in {"QUEUED", "RUNNING"}, seconds=45)
    job = service.analysis("backtest")["runs"][0]
    assert job["status"] == "SUCCEEDED", job
    result = job["result"]
    assert result["done"] is True
    assert result["event_count"] == 720
    assert result["fill_count"] > 0
    assert result["manifest"]["source_content_hash"]
    assert result["manifest"]["trial_count"] == 1
    assert result["manifest"]["split"]["market_evidence"] is False
    namespace = service._analysis_root / first["job_id"] / "engine"
    assert (namespace / "engine.sqlite").is_file()
    assert json.loads((namespace / "experiment.json").read_text())["config_hash"] == result["manifest"]["config_hash"]
    assert service.snapshot()["cash"] == before["cash"]
    assert service.snapshot()["replay"]["cursor"] == before["replay"]["cursor"]
    second = service.analysis_command("backtest", "start", {"command_id": "cancel-backtest"})
    cancel = service.analysis_command("backtest", "cancel", {"command_id": "cancel-job", "job_id": second["job_id"]})
    assert cancel["code"] == "CANCEL_REQUESTED"
    wait_until(lambda: service.analysis("backtest")["runs"][0]["status"] == "CANCELED")
