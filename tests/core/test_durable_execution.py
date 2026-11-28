from __future__ import annotations

import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from decimal import Decimal

import pytest
from acceptance_contract import FakeBroker, arm_paper, proposal


@pytest.mark.parametrize("value", [True, 1.5, "NaN", "Infinity", "-1", "0", "1e200"])
def test_invalid_money_never_reserves_or_submits(make_engine, value):
    engine, broker = make_engine()
    result = engine.command("propose", dict(proposal(), reference_price=value, limit_price=value))
    assert result["accepted"] is False
    assert engine.snapshot()["orders"] == []
    assert engine.snapshot()["cash"]["reserved"] == "0.00"
    assert broker.calls == []


def test_state_version_is_atomic_but_equal_command_retry_wins(make_engine):
    engine, _ = make_engine()
    version = engine.snapshot()["state_version"]
    payload = {"command_id": "pause", "expected_state_version": version}
    first = engine.command("pause_strategies", payload)
    engine.command("stop_new_orders", {"command_id": "stop"})
    assert engine.command("pause_strategies", payload) == first
    assert engine.command("resume_strategies", {"command_id": "stale-resume", "expected_state_version": version})["code"] == "STATE_VERSION_CONFLICT"
    assert engine.snapshot()["gate"]["paused_strategies"] is True
    assert engine.snapshot()["gate"]["operator_stop"] is True
    assert engine.command("pause_strategies", dict(payload, expected_state_version=999))["code"] == "IDEMPOTENCY_CONFLICT"


def test_before_commit_failure_rolls_back_intent_reservation_and_receipt(make_engine):
    engine, broker = make_engine(mode="BROKER_PAPER")
    arm_paper(engine)

    def full_disk(stage, state):
        if stage == "before_commit" and state["orders"]:
            raise sqlite3.OperationalError("injected disk full")

    engine.store.fault = full_disk
    with pytest.raises(sqlite3.OperationalError):
        engine.command("propose", proposal("atomic-intent"))
    assert engine.snapshot(durable=True)["orders"] == []
    assert engine.command_receipt("atomic-intent") is None
    assert engine.snapshot()["paper_dispatch_armed"] is False
    engine.dispatch()
    assert broker.submit_calls == []


def test_ack_commit_failure_recovers_by_lookup_without_second_post(make_engine):
    engine, broker = make_engine(mode="BROKER_PAPER")
    arm_paper(engine)
    assert engine.command("propose", proposal())["accepted"]

    def fail_ack(stage, state):
        if stage == "before_commit" and any(o["status"] == "ACKNOWLEDGED" for o in state["orders"].values()):
            raise sqlite3.OperationalError("injected lost durable acknowledgement")

    engine.store.fault = fail_ack
    with pytest.raises(sqlite3.OperationalError):
        engine.dispatch()
    assert len(broker.submit_calls) == 1
    assert engine.snapshot(durable=True)["orders"][0]["status"] == "DISPATCHING"
    assert engine.snapshot(durable=True)["cash"]["reserved"] == "400.00"
    engine.store.fault = None
    engine.crash_restart()
    assert engine.snapshot()["orders"][0]["status"] == "SUBMISSION_UNKNOWN"
    assert engine.command("reconcile", {"command_id": "recover"})["accepted"]
    engine.dispatch()
    assert len(broker.submit_calls) == 1
    assert engine.snapshot()["orders"][0]["status"] == "ACKNOWLEDGED"


def test_stop_wins_before_final_external_send_even_after_outbox_claim(make_engine):
    engine, broker = make_engine(mode="BROKER_PAPER")
    arm_paper(engine)
    engine.command("propose", proposal())
    claimed, proceed = threading.Event(), threading.Event()

    def pause_before_send(stage, state):
        if stage == "before_external_send":
            claimed.set()
            assert proceed.wait(5)

    engine.inputs.fault = pause_before_send
    with ThreadPoolExecutor(max_workers=1) as workers:
        pending = workers.submit(engine.dispatch)
        assert claimed.wait(5)
        assert engine.command("stop_new_orders", {"command_id": "stop-before-post"})["accepted"]
        proceed.set()
        pending.result(timeout=5)
    assert broker.submit_calls == []
    assert engine.snapshot()["cash"]["reserved"] == "0.00"
    assert engine.snapshot()["gate"]["operator_stop"] is True


def test_final_external_send_rechecks_intent_expiry_after_outbox_claim(make_engine):
    engine, broker = make_engine(mode="BROKER_PAPER", proposal_ttl_seconds=1)
    arm_paper(engine)
    engine.command("propose", proposal())

    def delayed_send(stage, state):
        if stage == "before_external_send":
            engine.advance("2026-11-23T14:35:03Z")

    engine.inputs.fault = delayed_send
    engine.dispatch()
    assert broker.submit_calls == []
    assert engine.snapshot()["cash"]["reserved"] == "0.00"
    assert engine.snapshot()["orders"][0]["terminal_reason"] == "EVIDENCE_EXPIRED"


def test_dispatch_recalculates_limits_after_capital_withdrawal(make_engine):
    engine, broker = make_engine()
    assert engine.command("propose", proposal())["accepted"]
    engine.deliver({"kind": "cash_flow", "event_id": "withdraw-before-dispatch", "amount": "-5000.00"})
    engine.dispatch()
    assert engine.snapshot()["orders"][0]["status"] == "EXPIRED"
    assert engine.snapshot()["orders"][0]["terminal_reason"] == "ORDER_ALLOCATION_LIMIT"
    assert engine.snapshot()["cash"]["reserved"] == "0.00"
    assert broker.calls == []


def test_definitive_broker_rejection_releases_but_unknown_failure_retains(make_engine):
    class Rejection(ValueError):
        definitive_rejection = True
        code = "BROKER_REJECTED"

    class RejectingBroker(FakeBroker):
        def submit(self, request):
            self.calls.append({"kind": "submit", "request": deepcopy(request)})
            raise Rejection("authoritative rejection")

    engine, broker = make_engine(mode="BROKER_PAPER", broker=RejectingBroker())
    arm_paper(engine)
    engine.command("propose", proposal())
    engine.dispatch()
    state = engine.snapshot()
    assert state["orders"][0]["status"] == "REJECTED"
    assert state["cash"]["reserved"] == "0.00"
    assert state["positions"] == {}
    assert len(broker.submit_calls) == 1
    engine.dispatch()
    assert len(broker.submit_calls) == 1


def test_confirmed_excess_fill_and_excess_fees_are_journaled_then_quarantined(make_engine):
    engine, broker = make_engine(mode="BROKER_PAPER")
    arm_paper(engine)
    engine.command("propose", proposal())
    engine.dispatch()
    order = engine.snapshot()["orders"][0]
    event = {"kind": "broker_order", "event_id": "external-overfill",
             "order_id": order["broker_order_id"], "client_order_id": order["client_order_id"],
             "symbol": "XONE", "side": "buy", "qty": 4, "filled_qty": 6,
             "filled_avg_price": "100.00", "cumulative_fee": "25.00", "status": "FILLED"}
    engine.deliver(event)
    state = engine.snapshot(durable=True)
    assert state["positions"] == {"XONE": 6}
    assert state["cash"]["settled"] == "9375.00"
    assert state["fees"] == "25.00"
    assert state["gate"]["recovery_required"] is True
    assert state["paper_dispatch_armed"] is False
    assert state["orders"][0]["filled_qty"] == 6
    assert state["orders"][0]["reserved_cash"] == "0.00"
    for posting in state["journal"]:
        assert sum(Decimal(p["amount"]) for p in posting["postings"]) == 0


def test_unknown_positions_is_not_empty_positions(make_engine):
    class UnknownPositions(FakeBroker):
        def get_positions(self):
            return None

    unknown, _ = make_engine(mode="BROKER_PAPER", broker=UnknownPositions())
    assert unknown.command("paper_preflight", {"command_id": "unknown"})["code"] == "BROKER_SNAPSHOT_INVALID"
    assert unknown.snapshot()["gate"]["recovery_required"] is True
    assert unknown.snapshot()["paper_dispatch_armed"] is False
    empty, _ = make_engine(mode="BROKER_PAPER", broker=FakeBroker(account_ref="different-empty-account"))
    assert empty.command("paper_preflight", {"command_id": "known-empty"})["accepted"] is True


def test_manual_activity_latch_survives_missing_history_and_restart(make_engine):
    engine, broker = make_engine(mode="BROKER_PAPER")
    arm_paper(engine)
    broker.orders["manual"] = {"order_id": "manual", "client_order_id": "unowned", "symbol": "XONE", "side": "buy", "qty": 1,
                               "filled_qty": 0, "filled_avg_price": "0.00", "status": "ACKNOWLEDGED"}
    assert engine.command("reconcile", {"command_id": "manual-detected"})["code"] == "RECOVERY_REQUIRED"
    del broker.orders["manual"]
    engine.crash_restart()
    assert engine.command("reconcile", {"command_id": "manual-history-missing"})["code"] == "RECOVERY_REQUIRED"
    assert engine.snapshot()["paper_dispatch_armed"] is False
    assert any(o["reason"] == "UNOWNED_BROKER_ACTIVITY" for o in engine.snapshot()["observations"])


def test_known_working_order_missing_from_broker_reads_blocks_readiness(make_engine):
    engine, broker = make_engine(mode="BROKER_PAPER")
    arm_paper(engine)
    engine.command("propose", proposal())
    engine.dispatch()
    broker.hide_lookup_results = True
    assert engine.command("reconcile", {"command_id": "missing-acknowledged"})["code"] == "RECOVERY_REQUIRED"
    assert any(call["kind"] == "lookup" for call in broker.calls)
    assert engine.snapshot()["cash"]["reserved"] == "400.00"
    assert engine.snapshot()["paper_dispatch_armed"] is False


def test_cancel_timeout_holds_resources_until_broker_terminal_evidence(make_engine):
    class CancelTimeout(FakeBroker):
        def cancel(self, order_id):
            raise TimeoutError("cancel outcome unknown")

    engine, broker = make_engine(mode="BROKER_PAPER", broker=CancelTimeout())
    arm_paper(engine)
    engine.command("propose", proposal())
    engine.dispatch()
    order = engine.snapshot()["orders"][0]
    engine.command("cancel_order", {"command_id": "cancel", "intent_id": order["intent_id"]})
    engine.dispatch()
    assert engine.command("reconcile", {"command_id": "still-open"})["code"] == "RECOVERY_REQUIRED"
    assert engine.snapshot()["cash"]["reserved"] == "400.00"
    engine.deliver(broker.cumulative_event(order["broker_order_id"], filled_qty=0, price="0", status="CANCELED", event_id="final-cancel"))
    assert engine.command("reconcile", {"command_id": "terminal-known"})["accepted"]
    assert engine.snapshot()["cash"]["reserved"] == "0.00"


def test_late_prior_strategy_fill_records_economics_without_reassigning_new_sleeve(make_engine):
    engine, broker = make_engine(mode="BROKER_PAPER")
    arm_paper(engine)
    engine.command("propose", proposal("old-strategy"))
    engine.dispatch()
    first = engine.snapshot()["orders"][0]
    engine.deliver(broker.cumulative_event(first["broker_order_id"], filled_qty=0, price="0", status="CANCELED", event_id="old-canceled"))
    admitted = engine.command("propose", proposal("new-strategy", strategy="filtered_mean_reversion_v1"))
    engine.dispatch()
    second = next(order for order in engine.snapshot()["orders"] if order["intent_id"] == admitted["intent_id"])
    engine.deliver(broker.cumulative_event(second["broker_order_id"], filled_qty=4, price="100", status="FILLED", event_id="new-filled"))
    engine.deliver(broker.cumulative_event(first["broker_order_id"], filled_qty=2, price="100", status="CANCELED", event_id="old-late-fill"))
    state = engine.snapshot()
    assert state["positions"] == {"XONE": 6}
    assert state["cash"]["settled"] == "9400.00"
    assert state["position_details"]["XONE"]["strategy_id"] is None
    assert set(state["position_details"]["XONE"]["ownership_conflict"]) == {"trend_breakout_v1", "filtered_mean_reversion_v1"}
    assert state["gate"]["recovery_required"] is True
    assert state["paper_dispatch_armed"] is False
