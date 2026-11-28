from uuid import uuid4

import pytest

from dobar_quant.api import MAX_BODY_BYTES, create_app


def envelope(name="stop_new_orders", **payload):
    return {"name": name, "payload": {"command_id": uuid4().hex, **payload}}


def test_snapshot_is_real_safe_simulation_and_token_is_not_exposed(client):
    response = client.get("/api/snapshot")
    assert response.status_code == 200
    state = response.json()
    assert state["execution_mode"] == "SIMULATED"
    assert state["data_mode"] == "SYNTHETIC"
    assert state["cash"]["settled"] == "10000.00"
    assert state["paper_dispatch_armed"] is False
    assert state["replay"]["running"] is False
    assert state["replay"]["cursor"] == 0
    assert state["service"]["broker_connected"] is False
    assert state["service"]["browser_required"] is False
    assert "database_path" not in state
    assert "control_token" not in response.text
    assert response.headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]


@pytest.mark.parametrize("host", ["evil.example:8765", "127.0.0.1.evil.example:8765", "127.0.0.1:9999", "[::1]:8765", "localhost"])
def test_dns_rebinding_and_wrong_host_rejected(client, host):
    assert client.get("/api/snapshot", headers={"Host": host}).status_code == 400


@pytest.mark.parametrize("origin", ["https://evil.example", "null", "http://127.0.0.1:5173", "http://localhost:8765.evil.example"])
def test_foreign_and_unapproved_dev_origins_rejected(client, auth, origin):
    assert client.post("/api/commands", json=envelope(), headers={**auth, "Origin": origin}).status_code == 403


@pytest.mark.parametrize("headers", [{}, {"Origin": "http://127.0.0.1:8765"}, {"X-DQ-Control-Token": "offline-test-control-token-that-is-not-a-secret"}, {"Origin": "http://127.0.0.1:8765", "X-DQ-Control-Token": "wrong"}])
def test_mutations_need_both_origin_and_this_process_token(client, headers):
    assert client.post("/api/commands", json=envelope(), headers=headers).status_code == 403


def test_cross_site_metadata_and_non_json_rejected(client, auth):
    assert client.get("/api/snapshot", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.post("/api/commands", content="name=stop", headers={**auth, "Content-Type": "application/x-www-form-urlencoded"}).status_code == 415


def test_oversized_declared_and_chunked_bodies_rejected_before_dispatch(client, auth):
    before = client.get("/api/snapshot").json()["state_version"]
    assert client.post("/api/commands", content=b"{}", headers={**auth, "Content-Type": "application/json", "Content-Length": str(MAX_BODY_BYTES + 1)}).status_code == 413
    def chunks():
        for _ in range(20):
            yield b"x" * 1024
    assert client.post("/api/commands", content=chunks(), headers={**auth, "Content-Type": "application/json"}).status_code == 413
    assert client.get("/api/snapshot").json()["state_version"] == before


@pytest.mark.parametrize("name", ["propose", "target", "deliver", "arm_paper_session", "paper_preflight", "reconcile", "replay_checkpoint", "replay_control", "reset_loss"])
def test_internal_and_paper_commands_have_no_public_path(client, auth, name):
    assert client.post("/api/commands", json=envelope(name), headers=auth).status_code == 403


def test_unknown_fields_bad_quantity_and_missing_version_rejected(client, auth):
    assert client.post("/api/commands", json=envelope("stop_new_orders", endpoint="https://example.com"), headers=auth).status_code == 422
    assert client.post("/api/commands", json=envelope("replay_step", count=True), headers=auth).status_code == 422
    assert client.post("/api/commands", json=envelope("replay_step", count=201), headers=auth).status_code == 422
    assert client.post("/api/commands", json=envelope("resume_normal"), headers=auth).status_code == 428


def test_analysis_routes_reject_data_code_paths_and_configuration(client, auth):
    for path in ("/api/research/commands", "/api/backtests/commands"):
        for field in ("bars", "code", "path", "config", "credentials", "job_type"):
            body = {"action": "start", "payload": {"command_id": uuid4().hex, field: "forbidden"}}
            assert client.post(path, json=body, headers=auth).status_code == 422


def test_no_fixture_or_openapi_route(client, auth):
    for path in ("/api/deliver", "/api/propose", "/api/config", "/api/arm", "/api/fixtures"):
        assert client.post(path, json={}, headers=auth).status_code in {404, 405}
    assert client.get("/openapi.json").status_code != 200


def test_dev_origin_must_be_explicit_loopback(service):
    with pytest.raises(ValueError, match="LOOPBACK"):
        create_app(service, dev_origin="https://example.com")
