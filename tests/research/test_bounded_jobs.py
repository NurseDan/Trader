from copy import deepcopy
import subprocess
import threading
import time

import pytest

from dobar_quant.data import DataError, synthetic_bars
from dobar_quant.research import BoundedResearchQueue
from dobar_quant.research.jobs import run_local_job, validate_request
import dobar_quant.research.jobs as jobs


def payload():
    bars = synthetic_bars(count=106)
    return {"bars": bars, "as_of": bars[-1]["received_at"]}


def test_real_worker_has_no_credentials_or_execution_authority(monkeypatch):
    monkeypatch.setenv("APCA_API_SECRET_KEY", "fixture-secret-never-forward")
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-model-secret-never-forward")
    real_popen, environments = subprocess.Popen, []

    def capture(*args, **kwargs):
        environments.append(kwargs["env"].copy())
        return real_popen(*args, **kwargs)

    monkeypatch.setattr(jobs.subprocess, "Popen", capture)
    queue = BoundedResearchQueue(max_workers=1, max_jobs_per_day=1)
    try:
        job_id = queue.submit("DATASET_SUMMARY", payload(), timeout_seconds=10)
        queue._futures[job_id].result(timeout=12)
        result = queue.status(job_id)
        assert result["status"] == "SUCCEEDED"
        assert result["result"]["rows"] == 106
        assert result["result"]["external_cost_usd"] == "0.00"
        assert result["result"]["execution_authority"] == "NONE"
        assert set(environments[0]) == {"PATH", "PYTHONPATH", "PYTHONNOUSERSITE", "PYTHONDONTWRITEBYTECODE", "LANG"}
        assert "fixture-secret-never-forward" not in str(environments[0])
        with pytest.raises(DataError, match="RESEARCH_BUDGET"):
            queue.submit("DATASET_SUMMARY", payload())
    finally:
        queue.close()


def test_cited_proposal_is_typed_inert_data_and_future_evidence_rejected():
    request = payload()
    request.update(strategy_id="trend_breakout_v1", evidence=[{
        "source_id": "fixture-method-1", "source_url": "https://example.org/invented-method-fixture",
        "title": "__import__('os').system('untrusted input remains text')",
        "available_at": "2026-11-20T00:00:00Z", "retrieved_at": "2026-11-20T00:00:00Z",
    }])
    result = run_local_job("STRATEGY_REVIEW", request)
    assert result["kind"] == "RESEARCH_PROPOSAL"
    assert result["proposal_type"] == "RESEARCH_ONLY"
    assert result["execution_authority"] == "NONE"
    assert result["can_change_active_strategy"] is False
    assert result["candidate_target"]["strategy_id"] == "trend_breakout_v1"
    assert result["citations"] == request["evidence"]
    future = deepcopy(request)
    future["evidence"][0]["available_at"] = "2099-01-01T00:00:00Z"
    with pytest.raises(DataError, match="FUTURE_EVIDENCE"):
        validate_request("STRATEGY_REVIEW", future)
    with pytest.raises(DataError, match="UNSUPPORTED_RESEARCH_JOB"):
        validate_request("EXECUTE_PYTHON", {"code": "print('no')"})
    with pytest.raises(DataError, match="INVALID_RESEARCH_INPUT"):
        validate_request("DATASET_SUMMARY", {**payload(), "broker": {"submit": True}})
    with pytest.raises(DataError, match="EXTERNAL_RESEARCH_DISABLED"):
        BoundedResearchQueue(external_models_enabled=True)


class BlockedProcess:
    started = threading.Event()
    killed = 0

    def __init__(self, *args, **kwargs):
        self.returncode = None
        self.started.set()

    def communicate(self, timeout=None):
        if self.returncode is not None:
            return b"", b""
        time.sleep(min(timeout or 0.005, 0.005))
        raise subprocess.TimeoutExpired("fixed-test-worker", timeout)

    def kill(self):
        self.returncode = -9
        type(self).killed += 1

    def poll(self):
        return self.returncode


def test_queue_bound_cancellation_and_deadline_kill_worker(monkeypatch):
    monkeypatch.setattr(jobs.subprocess, "Popen", BlockedProcess)
    BlockedProcess.started.clear()
    BlockedProcess.killed = 0
    queue = BoundedResearchQueue(max_workers=1, max_pending=1)
    try:
        first = queue.submit("DATASET_SUMMARY", payload(), timeout_seconds=5)
        assert BlockedProcess.started.wait(timeout=2)
        second = queue.submit("DATASET_SUMMARY", payload(), timeout_seconds=5)
        with pytest.raises(DataError, match="RESEARCH_QUEUE_FULL"):
            queue.submit("DATASET_SUMMARY", payload())
        assert queue.cancel(second) is True
        assert queue.status(second)["status"] == "CANCELED"
        assert queue.cancel(first) is True
        queue._futures[first].result(timeout=2)
        assert queue.status(first)["status"] == "CANCELED"
        deadline = queue.submit("DATASET_SUMMARY", payload(), timeout_seconds=0.01)
        queue._futures[deadline].result(timeout=2)
        assert queue.status(deadline)["status"] == "TIMED_OUT"
        assert BlockedProcess.killed >= 2
    finally:
        queue.close()


@pytest.mark.parametrize("kwargs", [{"max_workers": True}, {"max_pending": 9}, {"max_jobs_per_day": 101}])
def test_invalid_queue_limits(kwargs):
    with pytest.raises(DataError, match="INVALID_RESEARCH_LIMITS"):
        BoundedResearchQueue(**kwargs)
