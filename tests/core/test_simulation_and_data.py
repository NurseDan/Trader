from __future__ import annotations

from decimal import Decimal

import pytest
from acceptance_contract import closed_bar, proposal

from dobar_quant.domain import DomainError
from dobar_quant.engine import Engine


def opening(engine, *, at="2026-11-23T14:40:00Z", price="100.00", volume=100000, event_id="opening"):
    engine.deliver({"kind": "bar_open", "event_id": event_id, "bar_id": event_id, "symbol": "XONE",
                    "at": at, "price": price, "prior_completed_volume": volume})
    engine.advance(at)


def test_participation_and_open_dedup_survive_restart_and_new_event_id(make_engine):
    engine, broker = make_engine()
    engine.command("propose", proposal())
    engine.dispatch()
    opening(engine, volume=200)
    assert engine.snapshot()["positions"] == {"XONE": 2}
    assert engine.snapshot()["cash"]["reserved"] == "200.00"
    engine.crash_restart()
    opening(engine, volume=200, event_id="same-economic-open-new-envelope")
    assert engine.snapshot()["positions"] == {"XONE": 2}
    opening(engine, at="2026-11-23T14:45:00Z", volume=200, event_id="next-open")
    assert engine.snapshot()["positions"] == {"XONE": 4}
    assert engine.snapshot()["fill_count"] == 2
    assert broker.calls == []


def test_no_fill_before_latency_or_above_limit_and_day_expiry_releases(make_engine):
    engine, _ = make_engine(modeled_latency_ms=300000)
    engine.command("propose", proposal())
    engine.dispatch()
    opening(engine)
    assert engine.snapshot()["positions"] == {}
    opening(engine, at="2026-11-23T14:45:00Z", price="101.00", event_id="over-limit")
    assert engine.snapshot()["positions"] == {}
    assert engine.snapshot()["cash"]["reserved"] == "400.00"
    engine.advance("2026-11-23T21:00:00Z")
    assert engine.snapshot()["orders"][0]["status"] == "EXPIRED"
    assert engine.snapshot()["cash"]["reserved"] == "0.00"


def test_sale_proceeds_remain_unsettled_until_explicit_calendar_timestamp(make_engine):
    engine, _ = make_engine()
    engine.command("propose", proposal())
    engine.dispatch()
    opening(engine)
    sell = proposal("exit", side="sell")
    assert engine.command("propose", sell)["accepted"]
    engine.dispatch()
    opening(engine, at="2026-11-23T14:45:00Z", price="110.00", event_id="exit-open")
    state = engine.snapshot()
    assert state["positions"] == {}
    assert state["cash"]["settled"] == "9600.00"
    assert state["cash"]["unsettled"] == "440.00"
    assert state["cash"]["available"] == "9600.00"
    assert state["realized_pnl"] == "40.00"
    engine.advance("2026-11-24T00:00:00Z")
    assert engine.snapshot()["cash"]["unsettled"] == "440.00"
    engine.advance("2026-11-24T14:30:00Z")
    assert engine.snapshot()["cash"]["settled"] == "10040.00"
    assert engine.snapshot()["cash"]["unsettled"] == "0.00"
    engine.advance("2026-11-24T14:30:00Z")
    settlements = [j for j in engine.snapshot()["journal"] if j["reason"] == "calendar-dated settlement"]
    assert len(settlements) == 1


def test_unit_nav_and_loss_ignore_deposits_withdrawals_then_keep_real_loss_latch(make_engine):
    engine, _ = make_engine()
    engine.command("propose", proposal())
    engine.dispatch()
    opening(engine)
    engine.deliver({"kind": "cash_flow", "event_id": "deposit", "amount": "5000.00"})
    assert Decimal(engine.snapshot()["unit_nav"]) == 100
    engine.deliver({"kind": "cash_flow", "event_id": "withdrawal", "amount": "-4000.00"})
    assert engine.snapshot()["gate"]["entry_latched"] is False
    engine.deliver({"kind": "mark", "event_id": "real-loss", "symbol": "XONE", "price": "50.00",
                    "observed_at": engine.now, "fresh": True})
    state = engine.snapshot()
    assert state["daily_pnl"] == "-200.00"
    assert state["gate"]["daily_loss_latched"] is True
    engine.deliver({"kind": "cash_flow", "event_id": "mask-loss-deposit", "amount": "10000.00"})
    engine.crash_restart()
    assert engine.snapshot()["gate"]["entry_latched"] is True
    assert Decimal(engine.snapshot()["unit_nav"]) < 100


def test_daily_opening_baseline_waits_for_actual_open_not_prior_session_mark(make_engine):
    engine, _ = make_engine()
    engine.command("propose", proposal())
    engine.dispatch()
    opening(engine)
    engine.deliver({"kind": "mark", "event_id": "prior-close-value", "symbol": "XONE", "price": "200.00", "observed_at": engine.now, "fresh": True})
    engine.advance("2026-11-24T14:30:00Z")
    waiting = engine.snapshot()
    assert waiting["session_baseline"]["pending"] is True
    assert waiting["daily_pnl"] is None
    assert "OPENING_VALUATION_PENDING" in waiting["gate"]["reasons"]
    opening(engine, at="2026-11-24T14:30:00Z", price="100.00", event_id="actual-session-open")
    state = engine.snapshot()
    assert state["session_baseline"]["pending"] is False
    assert state["session_baseline"]["opening_equity"] == "10000.00"
    assert state["daily_pnl"] == "0.00"
    assert state["gate"]["daily_loss_latched"] is False
    assert Decimal(state["drawdown_fraction"]) > 0  # Overnight loss still counts in NAV drawdown.
    engine.deliver({"kind": "mark", "event_id": "intraday-loss", "symbol": "XONE", "price": "75.00", "observed_at": engine.now, "fresh": True})
    assert engine.snapshot()["daily_pnl"] == "-100.00"
    assert engine.snapshot()["gate"]["daily_loss_latched"] is True


def test_receipt_time_and_bar_identity_control_processing_not_envelope_id(make_engine):
    engine, _ = make_engine()
    bar = closed_bar("received-later", start="2026-11-23T14:35:00Z", end="2026-11-23T14:40:00Z", available_at="2026-11-23T14:40:01Z")
    bar["received_at"] = "2026-11-23T14:40:03Z"
    engine.deliver(bar)
    engine.advance("2026-11-23T14:40:01Z")
    assert engine.snapshot()["processed_bar_ids"] == []
    engine.advance("2026-11-23T14:40:03Z")
    assert engine.snapshot()["processed_bar_ids"] == ["received-later"]
    engine.deliver(dict(bar, event_id="different-envelope"))
    assert engine.snapshot()["processed_bar_ids"] == ["received-later"]
    engine.deliver(dict(bar, event_id="revision", close="100.50", revision_id="1"))
    assert engine.snapshot()["processed_bar_ids"] == ["received-later"]
    assert engine.snapshot()["observations"][-1]["reason"] == "BAR_REVISION_RESEARCH_ONLY"


def test_strict_production_ingestion_rejects_missing_provenance_and_latches(make_engine):
    engine, _ = make_engine()
    engine.inputs.allow_fixture_provenance = False
    invalid = closed_bar("no-provenance", start="2026-11-23T14:30:00Z", end="2026-11-23T14:35:00Z", available_at=engine.now)
    with pytest.raises(DomainError, match="MISSING_PROVENANCE"):
        engine.deliver(invalid)
    assert engine.snapshot()["processed_bar_ids"] == []
    assert engine.snapshot()["gate"]["recovery_required"] is True
    assert engine.command("propose", proposal())["code"] == "RECOVERY_REQUIRED"


def test_simulated_wake_pauses_and_requires_explicit_separate_safe_resumes(make_engine):
    engine, _ = make_engine()
    engine.command("propose", proposal())
    engine.deliver({"kind": "system_resume", "event_id": "wake", "reason": "WATCHDOG_GAP"})
    state = engine.snapshot()
    assert state["gate"]["operator_stop"] is True
    assert state["gate"]["paused_strategies"] is True
    assert state["gate"]["recovery_required"] is False
    assert state["replay"]["running"] is False
    assert state["cash"]["reserved"] == "0.00"
    assert engine.command("resume_normal", {"command_id": "no-version"})["code"] == "STATE_VERSION_REQUIRED"
    result = engine.command("resume_normal", {"command_id": "fresh-resume", "expected_state_version": engine.snapshot()["state_version"]})
    assert result["accepted"]
    assert engine.snapshot()["gate"]["paused_strategies"] is True
    assert engine.snapshot()["replay"]["running"] is False
    assert engine.command("resume_strategies", {"command_id": "strategies"})["accepted"]
    assert engine.snapshot()["gate"]["paused_strategies"] is False


def test_simulation_resume_cannot_clear_loss_or_recovery_or_stale_valuation(make_engine):
    engine, _ = make_engine()
    engine.command("stop_new_orders", {"command_id": "stop"})
    engine.advance("2026-11-23T15:35:01Z")
    result = engine.command("resume_normal", {"command_id": "stale", "expected_state_version": engine.snapshot()["state_version"]})
    assert result["code"] == "STALE_VALUATION"
    assert engine.snapshot()["gate"]["operator_stop"] is True
    engine.deliver({"kind": "authentication_failure", "event_id": "unknown-state"})
    result = engine.command("resume_normal", {"command_id": "unsafe", "expected_state_version": engine.snapshot()["state_version"]})
    assert result["code"] == "RECOVERY_REQUIRED"


def test_persisted_replay_and_config_reopen_without_automatic_execution(make_engine):
    engine, broker = make_engine(fee_bps="3", symbols=["XONE", "XTWO"])
    source = {"generator": "synthetic_bars", "version": 1, "bars_per_symbol": 160, "seed": 7, "symbols": ["XONE", "XTWO"]}
    payload = {"command_id": "checkpoint", "dataset_id": "dataset-sha", "cursor": 10, "total": 640,
               "running": False, "source": source, "speed_seconds": 0.1, "last_bar_id": "bar-2"}
    receipt = engine.command("replay_checkpoint", payload)
    assert receipt["accepted"]
    workdir, inputs = engine.workdir, engine.inputs
    engine.close()
    restarted = Engine(workdir, config=None, inputs=inputs)
    try:
        assert restarted.config["fee_bps"] == "3"
        assert restarted.snapshot()["replay"]["source"] == source
        assert restarted.snapshot()["replay"]["cursor"] == 10
        assert restarted.command("replay_checkpoint", payload) == receipt
        assert restarted.command("replay_checkpoint", {"command_id": "regress", "cursor": 9})["code"] == "REPLAY_CURSOR_REGRESSION"
        assert restarted.snapshot()["orders"] == []
        assert broker.calls == []
    finally:
        restarted.close()
