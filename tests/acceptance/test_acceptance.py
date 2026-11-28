"""Offline integration contracts for a future production adapter.

These tests do not import or execute the existing Trader repository.
"""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
from pathlib import Path

import pytest

from acceptance_contract import (
    FakeBroker, amount, arm_paper, canonical_config, closed_bar, paper_preflight, proposal,
)


def one_order(driver):
    orders = driver.snapshot()["orders"]
    assert len(orders) == 1
    return orders[0]


def buy_and_dispatch(driver):
    arm_paper(driver)
    result = driver.command("propose", proposal())
    assert result["accepted"] is True
    driver.dispatch()
    return one_order(driver)


def test_default_start_has_no_external_execution_or_credentials(driver_factory):
    d, broker = driver_factory(config={})
    state = d.snapshot()
    assert state["execution_mode"] == "SIMULATED"
    assert state["data_mode"] == "SYNTHETIC"
    assert state["paper_dispatch_armed"] is False
    assert state["orders"] == []
    assert broker.calls == []


@pytest.mark.parametrize("mode", ["LIVE", "live", "", "paper ", "typo"])
def test_unknown_or_live_execution_mode_rejected_before_transport(driver_factory, mode):
    broker = FakeBroker()
    with pytest.raises(ValueError, match="EXECUTION_MODE_DISABLED|INVALID_EXECUTION_MODE"):
        driver_factory(config=canonical_config(mode=mode), broker=broker)
    assert broker.calls == []


@pytest.mark.parametrize("endpoint", [
    "https://api.alpaca.markets",
    "http://paper-api.alpaca.markets",
    "https://paper-api.alpaca.markets.evil.example",
    "https://paper-api.alpaca.markets@evil.example",
    "https://paper-api.alpaca.markets:8443",
    "https://paper-api.alpaca.markets/v2/orders",
    "https://paper-api.alpaca.markets?target=live",
    "https://evil.example/#https://paper-api.alpaca.markets",
])
def test_paper_origin_is_exact_and_cannot_be_overridden(driver_factory, endpoint):
    broker = FakeBroker()
    with pytest.raises(ValueError, match="PAPER_ENDPOINT_REJECTED"):
        driver_factory(config=canonical_config(paper_endpoint=endpoint), broker=broker)
    assert broker.calls == []


def test_sdk_url_override_is_not_a_supported_production_setting(driver_factory):
    broker = FakeBroker()
    with pytest.raises(ValueError, match="ENDPOINT_OVERRIDE_FORBIDDEN|UNKNOWN_CONFIG_FIELD"):
        driver_factory(config=canonical_config(url_override="https://api.alpaca.markets"),
                       broker=broker)
    assert broker.calls == []


def test_config_cannot_arm_paper_at_startup(driver_factory):
    broker = FakeBroker()
    with pytest.raises(ValueError, match="CONFIG_ARMING_FORBIDDEN|UNKNOWN_CONFIG_FIELD"):
        driver_factory(config=canonical_config(paper_dispatch_armed=True), broker=broker)
    assert broker.calls == []


def test_paper_start_and_restart_are_disarmed(driver_factory):
    d, broker = driver_factory()
    assert d.snapshot()["paper_dispatch_armed"] is False
    arm_paper(d)
    assert d.command("propose", proposal())["accepted"] is True
    d.crash_restart()
    assert d.snapshot()["paper_dispatch_armed"] is False
    d.dispatch()
    assert broker.submit_calls == []


def test_inherited_legacy_live_environment_cannot_enable_submission(driver_factory, monkeypatch):
    monkeypatch.setenv("TRADING_MODE", "live")
    monkeypatch.setenv("APCA_API_BASE_URL", "https://api.alpaca.markets")
    monkeypatch.setenv("ALPACA_API_KEY", "fixture-not-a-key")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "fixture-not-a-secret")
    d, broker = driver_factory(config={})
    assert d.snapshot()["execution_mode"] == "SIMULATED"
    assert broker.calls == []


def test_simulated_order_waits_for_next_open_and_books_exact_costs(driver_factory):
    d, broker = driver_factory(config=canonical_config(
        mode="SIMULATED", slippage_bps="5", fee_bps="1"))
    assert d.command("propose", proposal(price="100.10"))["accepted"] is True
    d.dispatch()
    assert d.snapshot()["positions"].get("XONE", 0) == 0
    d.deliver({"kind": "bar_open", "symbol": "XONE", "bar_id": "next-bar",
               "at": "2026-11-23T14:40:00Z", "price": "100.00",
               "prior_completed_volume": 100000})
    d.advance("2026-11-23T14:40:00Z")
    state = d.snapshot()
    assert state["positions"]["XONE"] == 4
    assert amount(state["cash"]["settled"]) == Decimal("9599.76")
    assert amount(state["fees"]) == Decimal("0.04")
    assert one_order(d)["status"] == "FILLED"
    assert amount(one_order(d)["limit_price"]) == Decimal("100.10")
    assert state["fill_count"] == 1
    assert broker.calls == []


def test_two_strategies_cannot_double_spend_one_gross_budget(driver_factory):
    d, broker = driver_factory(config=canonical_config(max_gross_fraction="0.05"))
    arm_paper(d)
    requests = [proposal("trend", symbol="XONE"),
                proposal("mean", symbol="XTWO", strategy="filtered_mean_reversion_v1")]
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda p: d.command("propose", p), requests))
    assert sum(r["accepted"] is True for r in responses) == 1
    assert [r["code"] for r in responses if not r["accepted"]] == ["GROSS_EXPOSURE_LIMIT"]
    state = d.snapshot(durable=True)
    assert amount(state["cash"]["reserved"]) == Decimal("400.00")
    assert amount(state["potential_gross_exposure"]) == Decimal("400.00")
    d.dispatch()
    assert len(broker.submit_calls) == 1


def test_same_command_has_one_effect_but_changed_payload_conflicts(driver_factory):
    d, broker = driver_factory()
    arm_paper(d)
    first = d.command("propose", proposal())
    again = d.command("propose", proposal())
    assert first == again
    changed = d.command("propose", proposal(qty=3))
    assert changed["accepted"] is False
    assert changed["code"] == "IDEMPOTENCY_CONFLICT"
    d.dispatch()
    assert len(broker.submit_calls) == 1
    assert amount(d.snapshot()["cash"]["reserved"]) == Decimal("400.00")


def test_intent_reservation_and_outbox_committed_before_submit(driver_factory):
    d, broker = driver_factory()
    arm_paper(d)
    assert d.command("propose", proposal())["accepted"] is True
    checked = []

    def inspect_committed_state(request):
        state = d.snapshot(durable=True)
        order = state["orders"][0]
        assert order["client_order_id"] == request["client_order_id"]
        assert amount(state["cash"]["reserved"]) == Decimal("400.00")
        assert any(row["client_order_id"] == request["client_order_id"]
                   and row["qty"] == 4 for row in state["outbox"])
        checked.append(True)

    broker.before_submit = inspect_committed_state
    d.dispatch()
    assert checked == [True]


def test_timeout_after_server_acceptance_recovers_without_second_submit(driver_factory):
    broker = FakeBroker(timeout_after_accept=True)
    d, _ = driver_factory(broker=broker)
    buy_and_dispatch(d)
    assert one_order(d)["status"] == "SUBMISSION_UNKNOWN"
    assert amount(d.snapshot()["cash"]["reserved"]) == Decimal("400.00")
    original_key = broker.submit_calls[0]["request"]["client_order_id"]
    d.crash_restart()
    assert d.snapshot()["paper_dispatch_armed"] is False
    d.command("reconcile", {"command_id": "reconcile-1"})
    d.dispatch()
    assert len(broker.submit_calls) == 1
    assert len(broker.orders) == 1
    assert one_order(d)["client_order_id"] == original_key
    assert one_order(d)["status"] == "ACKNOWLEDGED"
    assert any(c["kind"] == "lookup" and c["client_order_id"] == original_key
               for c in broker.calls)


def test_unresolved_timeout_keeps_reservation_and_never_blindly_retries(driver_factory):
    broker = FakeBroker(timeout_after_accept=True, hide_lookup_results=True)
    d, _ = driver_factory(broker=broker)
    buy_and_dispatch(d)
    d.crash_restart()
    for i in range(3):
        d.command("reconcile", {"command_id": f"retry-lookup-{i}"})
        d.dispatch()
    state = d.snapshot()
    assert len(broker.submit_calls) == 1
    assert amount(state["cash"]["reserved"]) == Decimal("400.00")
    assert state["gate"]["recovery_required"] is True
    result = d.command("propose", proposal("new", symbol="XTWO"))
    assert result["accepted"] is False
    assert result["code"] == "RECOVERY_REQUIRED"


def test_partial_cancel_race_preserves_cash_and_confirmed_fills(driver_factory):
    d, broker = driver_factory()
    order = buy_and_dispatch(d)
    oid = order["broker_order_id"]
    partial = broker.cumulative_event(oid, filled_qty=2, price="100.00",
                                      status="PARTIALLY_FILLED", event_id="fill-2")
    d.deliver(partial)
    d.deliver(partial)
    state = d.snapshot()
    assert state["positions"]["XONE"] == 2
    assert amount(state["cash"]["settled"]) == Decimal("9800.00")
    assert amount(state["cash"]["reserved"]) == Decimal("200.00")
    d.command("cancel_order", {"command_id": "cancel-1", "intent_id": order["intent_id"]})
    d.dispatch()
    assert one_order(d)["status"] == "CANCEL_PENDING"
    assert amount(d.snapshot()["cash"]["reserved"]) == Decimal("200.00")
    d.deliver(broker.cumulative_event(oid, filled_qty=3, price="100.00",
                                     status="PARTIALLY_FILLED", event_id="late-fill-3"))
    d.deliver(broker.cumulative_event(oid, filled_qty=3, price="100.00",
                                     status="CANCELED", event_id="cancel-confirmed"))
    d.deliver(partial)  # Old cumulative total must never remove a confirmed fill.
    state = d.snapshot()
    assert state["positions"]["XONE"] == 3
    assert amount(state["cash"]["settled"]) == Decimal("9700.00")
    assert amount(state["cash"]["reserved"]) == Decimal("0.00")
    assert one_order(d)["filled_qty"] == 3
    assert one_order(d)["status"] == "CANCELED"
    d.crash_restart()
    assert d.snapshot()["positions"]["XONE"] == 3
    assert amount(d.snapshot()["cash"]["settled"]) == Decimal("9700.00")


def test_operator_stop_invalidates_unsent_permit_and_survives_restart(driver_factory):
    d, broker = driver_factory()
    arm_paper(d)
    assert d.command("propose", proposal())["accepted"] is True
    d.command("stop_new_orders", {"command_id": "stop-1"})
    d.dispatch()
    assert broker.submit_calls == []
    d.crash_restart()
    assert d.snapshot()["paper_dispatch_armed"] is False
    d.dispatch()
    assert d.snapshot()["gate"]["operator_stop"] is True
    assert broker.submit_calls == []
    close = d.command("close_positions", {"command_id": "close-1"})
    assert close["accepted"] is False
    assert close["code"] == "STOP_GATE_ACTIVE"


def test_loss_latch_blocks_new_risk_but_not_fill_accounting(driver_factory):
    d, broker = driver_factory()
    order = buy_and_dispatch(d)
    d.deliver(broker.cumulative_event(order["broker_order_id"], filled_qty=2,
                                     price="100.00", status="PARTIALLY_FILLED", event_id="first-2"))
    # $9,800 cash + 2 shares marked at $50 = $9,900, exactly the 1% trigger.
    broker.set_mark("XONE", "50.00")
    d.deliver({"kind": "mark", "event_id": "loss-mark", "symbol": "XONE",
               "price": "50.00", "observed_at": "2026-11-23T14:35:01Z",
               "fresh": True})
    assert d.snapshot()["gate"]["entry_latched"] is True
    d.deliver(broker.cumulative_event(order["broker_order_id"], filled_qty=4,
                                     price="100.00", status="FILLED", event_id="fill-after-loss"))
    assert d.snapshot()["positions"]["XONE"] == 4
    d.crash_restart()
    assert d.snapshot()["gate"]["entry_latched"] is True
    rejected = d.command("propose", proposal("blocked", symbol="XTWO"))
    assert rejected["accepted"] is False
    assert rejected["code"] == "ENTRY_LATCH_ACTIVE"


@pytest.mark.parametrize("problem,code", [
    ({"clock_state": "UNKNOWN"}, "CLOCK_UNAVAILABLE"),
    ({"clock_state": "CLOSED"}, "SESSION_CLOSED"),
    ({"quote_age_seconds": 11}, "STALE_QUOTE"),
])
def test_unknown_market_clock_or_stale_quote_blocks_new_entries(driver_factory, problem, code):
    d, broker = driver_factory(config=canonical_config(**problem))
    preflight = d.command("paper_preflight", {"command_id": "blocked-preflight"})
    assert preflight["accepted"] is False
    assert preflight["code"] == code
    assert d.snapshot()["paper_dispatch_armed"] is False
    result = d.command("propose", proposal())
    assert result["accepted"] is False
    assert result["code"] in {code, "PAPER_DISARMED", "NOT_READY"}
    d.dispatch()
    assert broker.submit_calls == []


def test_bar_waits_for_availability_and_is_consumed_once(driver_factory):
    d, _ = driver_factory(config=canonical_config(mode="SIMULATED", now="2026-11-23T14:34:59Z"))
    bar = closed_bar("bar-1435", start="2026-11-23T14:30:00Z",
                     end="2026-11-23T14:35:00Z", available_at="2026-11-23T14:35:02Z")
    d.deliver(bar)
    d.advance("2026-11-23T14:35:00Z")
    assert "bar-1435" not in d.snapshot()["processed_bar_ids"]
    d.advance("2026-11-23T14:35:02Z")
    assert d.snapshot()["processed_bar_ids"].count("bar-1435") == 1
    d.deliver(bar)
    d.crash_restart()
    d.deliver(bar)
    assert d.snapshot()["processed_bar_ids"].count("bar-1435") == 1


def test_suspend_resume_requires_reconciliation_and_fresh_inputs(driver_factory):
    d, broker = driver_factory()
    arm_paper(d)
    d.deliver({"kind": "system_resume", "event_id": "wake-1",
               "slept_seconds": 3600, "at": "2026-11-23T15:35:01Z"})
    d.advance("2026-11-23T15:35:01Z")
    result = d.command("propose", proposal("after-wake"))
    assert result["accepted"] is False
    assert result["code"] in {"RECOVERY_REQUIRED", "STALE_QUOTE", "STALE_PROPOSAL", "PAPER_DISARMED"}
    d.dispatch()
    assert broker.submit_calls == []
    assert d.snapshot()["gate"]["ready"] is False
    assert d.snapshot()["paper_dispatch_armed"] is False


@pytest.mark.parametrize("strategy_id", ["trend_breakout_v1", "filtered_mean_reversion_v1"])
def test_real_reference_strategy_emits_one_target_after_warmup(driver_factory, strategy_id):
    data = json.loads((Path(__file__).parent / "fixtures" / "strategy_bars.json").read_text())
    fixture = next(s for s in data["scenarios"] if s["strategy_id"] == strategy_id)
    d, broker = driver_factory(config=canonical_config(
        mode="SIMULATED", now=fixture["bars"][0]["start"],
        active_strategy_ids=[strategy_id],
        evaluation_start=fixture["evaluation_start"],
        strategy_target_weight=fixture["expected_target_weight"]))
    for bar in fixture["bars"][:-1]:
        d.deliver(bar)
        d.advance(bar["available_at"])
    assert d.snapshot()["targets"] == []
    last = fixture["bars"][-1]
    d.deliver(last)
    d.advance(last["available_at"])
    targets = d.snapshot()["targets"]
    assert len(targets) == 1
    target = targets[0]
    assert target["strategy_id"] == strategy_id
    assert target["symbol"] == "XONE"
    assert target["source_bar_id"] == last["bar_id"]
    assert amount(target["target_weight"]) == Decimal("0.04")
    assert broker.calls == []


def test_reduce_only_closes_oversized_holding_without_entry_cap_or_oversell(driver_factory):
    d, broker = driver_factory()
    entry = buy_and_dispatch(d)
    d.deliver(broker.cumulative_event(entry["broker_order_id"], filled_qty=4,
                                     price="100.00", status="FILLED", event_id="entry-filled"))
    broker.set_mark("XONE", "450.00")
    d.deliver({"kind": "mark", "event_id": "large-mark", "symbol": "XONE",
               "price": "450.00", "observed_at": "2026-11-23T14:35:01Z", "fresh": True})
    d.deliver({"kind": "quote", "event_id": "large-quote", "symbol": "XONE",
               "bid": "449.99", "ask": "450.01", "observed_at": "2026-11-23T14:35:01Z"})
    # $1,800 holding / $11,400 equity exceeds the 10% entry concentration cap.
    # A $1,800 exit also exceeds the 5% ($570) entry-order cap.
    assert d.snapshot()["positions"]["XONE"] == 4
    d.command("stop_new_orders", {"command_id": "stop-before-exit"})
    close = d.command("close_positions", {"command_id": "blocked-close"})
    assert close["accepted"] is False
    assert close["code"] == "STOP_GATE_ACTIVE"
    d.dispatch()
    assert len(broker.submit_calls) == 1
    ready = paper_preflight(d, command_id="reductions-preflight")
    resumed = d.command("resume_reductions_only", {
        "command_id": "reduce-resume", "readiness_id": ready["readiness_id"],
        "account_ref": ready["account_ref"], "policy_hash": ready["policy_hash"],
    })
    assert resumed["accepted"] is True
    assert d.snapshot()["gate"]["exposure_policy"] == "REDUCE_ONLY"
    exit_receipt = d.command("propose", proposal("exit-4", side="sell", qty=4, price="450.00"))
    assert exit_receipt["accepted"] is True
    d.dispatch()
    assert len(broker.submit_calls) == 2
    exit_request = broker.submit_calls[-1]["request"]
    assert exit_request["side"] == "sell" and exit_request["qty"] == 4
    assert amount(exit_request["limit_price"]) == Decimal("450.00")
    assert d.snapshot()["reserved_sell_qty"]["XONE"] == 4
    assert amount(d.snapshot()["potential_gross_exposure"]) == Decimal("1800.00")
    oversell = d.command("propose", proposal("extra-exit", side="sell", qty=1, price="450.00"))
    assert oversell["accepted"] is False
    assert oversell["code"] == "INSUFFICIENT_AVAILABLE_SHARES"
    entry_again = d.command("propose", proposal("entry-blocked", symbol="XTWO", qty=1))
    assert entry_again["accepted"] is False
    assert entry_again["code"] == "REDUCE_ONLY"
    d.dispatch()
    assert len(broker.submit_calls) == 2
    assert d.snapshot()["positions"]["XONE"] == 4  # An accepted exit is not a fill.


def test_ten_percent_target_uses_capped_orders_without_duplicates(driver_factory):
    d, broker = driver_factory()
    arm_paper(d)

    def target(command_id, *, at="2026-11-23T14:35:01Z", bar="XONE-20261123-1435"):
        return {"command_id": command_id, "strategy_id": "trend_breakout_v1",
                "symbol": "XONE", "target_weight": "0.10", "reference_price": "100.00",
                "order_type": "LIMIT", "time_in_force": "DAY", "limit_price": "100.00",
                "decision_at": at, "source_bar_id": bar}

    assert d.command("target", target("target-10pct"))["accepted"] is True
    first = one_order(d)
    assert first["qty"] == 5  # $500 cap, not a truncated permanent 5% target.
    assert amount(d.snapshot()["cash"]["reserved"]) == Decimal("500.00")
    d.dispatch()
    first = one_order(d)
    d.command("target", target("same-target-new-command"))
    d.dispatch()
    assert len(d.snapshot()["orders"]) == 1
    assert len(broker.submit_calls) == 1
    d.deliver(broker.cumulative_event(first["broker_order_id"], filled_qty=2,
                                     price="100.00", status="PARTIALLY_FILLED", event_id="cap-partial"))
    d.command("target", target("same-target-partial"))
    d.dispatch()
    assert len(d.snapshot()["orders"]) == 1
    assert len(broker.submit_calls) == 1
    assert d.snapshot()["positions"]["XONE"] == 2
    assert amount(d.snapshot()["cash"]["reserved"]) == Decimal("300.00")
    d.deliver(broker.cumulative_event(first["broker_order_id"], filled_qty=5,
                                     price="100.00", status="FILLED", event_id="cap-first-full"))
    assert d.snapshot()["positions"]["XONE"] == 5
    assert amount(d.snapshot()["cash"]["reserved"]) == Decimal("0.00")
    d.dispatch()
    assert len(d.snapshot()["orders"]) == 1
    assert len(broker.submit_calls) == 1  # Residual needs fresh evidence, not the old target watermark.
    fresh_at = "2026-11-23T14:40:01Z"
    fresh_bar = "XONE-20261123-1440"
    d.deliver(closed_bar(fresh_bar, start="2026-11-23T14:35:00Z",
                         end="2026-11-23T14:40:00Z", available_at=fresh_at))
    d.deliver({"kind": "quote", "event_id": "residual-quote", "symbol": "XONE",
               "bid": "99.99", "ask": "100.01", "observed_at": fresh_at})
    d.advance(fresh_at)
    assert d.command("target", target("fresh-residual", at=fresh_at, bar=fresh_bar))["accepted"] is True
    orders = d.snapshot()["orders"]
    assert len(orders) == 2
    residual = next(o for o in orders if o["intent_id"] != first["intent_id"])
    assert residual["qty"] == 5
    assert amount(d.snapshot()["cash"]["reserved"]) == Decimal("500.00")
    assert amount(d.snapshot()["potential_gross_exposure"]) == Decimal("1000.00")
    d.dispatch()
    assert len(broker.submit_calls) == 2
    residual = next(o for o in d.snapshot()["orders"] if o["intent_id"] != first["intent_id"])
    d.deliver(broker.cumulative_event(residual["broker_order_id"], filled_qty=5,
                                     price="100.00", status="FILLED", event_id="cap-residual-full"))
    assert d.snapshot()["positions"]["XONE"] == 10
    assert amount(d.snapshot()["cash"]["settled"]) == Decimal("9000.00")
    assert amount(d.snapshot()["cash"]["reserved"]) == Decimal("0.00")
