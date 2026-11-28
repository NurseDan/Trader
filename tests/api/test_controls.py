from uuid import uuid4


def command(client, auth, name, **payload):
    return client.post("/api/commands", headers=auth,
                       json={"name": name, "payload": {"command_id": uuid4().hex, **payload}})


def test_pause_and_stop_have_distinct_durable_meanings(client, auth):
    assert command(client, auth, "pause_strategies").json()["accepted"]
    paused = client.get("/api/snapshot").json()
    assert paused["gate"]["paused_strategies"] is True
    assert paused["gate"]["operator_stop"] is False
    assert command(client, auth, "stop_new_orders").json()["accepted"]
    stopped = client.get("/api/snapshot").json()
    assert stopped["gate"]["operator_stop"] is True
    assert command(client, auth, "close_positions").json()["code"] == "STOP_GATE_ACTIVE"
    resumed = command(client, auth, "resume_strategies", expected_state_version=client.get("/api/snapshot").json()["state_version"])
    assert resumed.json()["accepted"]
    final = client.get("/api/snapshot").json()
    assert final["gate"]["operator_stop"] is True
    assert final["gate"]["paused_strategies"] is False


def test_stale_resume_cannot_clear_a_new_stop(client, auth, service):
    command(client, auth, "replay_step", count=8)
    for _ in range(8):
        service.tick()
    stale = client.get("/api/snapshot").json()["state_version"]
    command(client, auth, "stop_new_orders")
    response = command(client, auth, "resume_normal", expected_state_version=stale)
    assert response.status_code == 409
    assert response.json()["code"] == "STATE_VERSION_CONFLICT"
    assert client.get("/api/snapshot").json()["gate"]["operator_stop"] is True


def test_equal_command_receipt_is_idempotent_and_changed_payload_conflicts(client, auth):
    body = {"name": "replay_step", "payload": {"command_id": "one-step-command", "count": 5}}
    first = client.post("/api/commands", json=body, headers=auth)
    version = client.get("/api/snapshot").json()["state_version"]
    second = client.post("/api/commands", json=body, headers=auth)
    assert first.json() == second.json()
    assert client.get("/api/snapshot").json()["state_version"] == version
    body["payload"]["count"] = 6
    assert client.post("/api/commands", json=body, headers=auth).status_code == 409
    assert client.get("/api/snapshot").json()["replay"]["steps_remaining"] == 5


def test_step_feeds_actual_completed_bars_and_preserves_stop(client, auth, service):
    command(client, auth, "stop_new_orders")
    assert command(client, auth, "replay_step", count=20).json()["accepted"]
    for _ in range(20):
        assert service.tick()
    assert not service.tick()
    state = client.get("/api/snapshot").json()
    assert state["replay"]["cursor"] == 20
    assert state["gate"]["operator_stop"] is True
    assert len(state["processed_bar_ids"]) > 0
    assert not state["orders"]
    resume = command(client, auth, "resume_reductions_only", expected_state_version=state["state_version"])
    assert resume.json()["accepted"]
    state = client.get("/api/snapshot").json()
    assert state["gate"]["exposure_policy"] == "REDUCE_ONLY"
    assert state["gate"]["operator_stop"] is False


def test_http_analysis_command_queues_real_observed_data(client, auth, service):
    command(client, auth, "replay_step", count=8)
    for _ in range(8):
        service.tick()
    body = {"action": "start", "payload": {"command_id": "http-summary"}}
    first = client.post("/api/research/commands", json=body, headers=auth)
    assert first.status_code == 200
    assert first.json()["accepted"]
    assert client.post("/api/research/commands", json=body, headers=auth).json() == first.json()
    jobs = client.get("/api/research").json()
    assert len(jobs["jobs"]) == 1
    assert jobs["jobs"][0]["observed_bar_count"] > 0
    assert jobs["broker_access"] is False
    assert client.post("/api/backtests/commands", json=body).status_code == 403


def test_cancel_after_dataset_completion_releases_pending_orders_without_more_bars(client, auth, service):
    from decimal import Decimal

    version = client.get("/api/snapshot").json()["state_version"]
    assert command(client, auth, "replay_start", expected_state_version=version).json()["accepted"]
    while service.tick():
        pass
    before = client.get("/api/snapshot").json()
    assert before["replay"]["complete"]
    assert Decimal(before["cash"]["reserved"]) > 0
    assert any(order["status"] == "ACKNOWLEDGED" for order in before["orders"])
    body = {"name": "cancel_open_orders", "payload": {"command_id": "cancel-after-dataset"}}
    first = client.post("/api/commands", headers=auth, json=body)
    assert first.json()["accepted"]
    after = client.get("/api/snapshot").json()
    assert after["replay"]["cursor"] == before["replay"]["cursor"]
    assert after["processed_bar_ids"] == before["processed_bar_ids"]
    assert Decimal(after["cash"]["reserved"]) == 0
    assert all(order["status"] in {"FILLED", "CANCELED", "REJECTED", "EXPIRED"}
               for order in after["orders"])
    assert client.post("/api/commands", headers=auth, json=body).json() == first.json()
    assert client.get("/api/snapshot").json()["state_version"] == after["state_version"]
