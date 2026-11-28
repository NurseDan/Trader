"""Bounded, credential-free subprocess research over fixed local algorithms.

No user callables, generated Python, model loading or broker operations exist.
The worker receives only validated JSON. It is not a hostile-code OS sandbox.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Mapping
from urllib.parse import urlparse
from uuid import uuid4

from dobar_quant.data import DataError, utc, validate_bar
from dobar_quant.strategies import STRATEGY_IDS, analyze, evaluate
from .snapshots import canonical_json, digest

ALLOWED_JOBS = {"DATASET_SUMMARY", "STRATEGY_REVIEW"}


@dataclass(frozen=True)
class EvidenceReference:
    source_id: str
    source_url: str
    title: str
    available_at: str
    retrieved_at: str

    @classmethod
    def parse(cls, value: Mapping[str, Any], *, as_of: str) -> "EvidenceReference":
        if set(value) != {"source_id", "source_url", "title", "available_at", "retrieved_at"}:
            raise DataError("INVALID_EVIDENCE", "Evidence must use the fixed citation schema")
        if any(not isinstance(v, str) or not v or len(v) > 2000 for v in value.values()):
            raise DataError("INVALID_EVIDENCE", "Evidence fields must be bounded nonempty strings")
        url = urlparse(value["source_url"])
        if url.scheme != "https" or not url.netloc or url.username or url.password:
            raise DataError("INVALID_EVIDENCE", "Citation requires an HTTPS source, never credentials")
        if utc(value["available_at"]) > utc(as_of) or utc(value["retrieved_at"]) > utc(as_of):
            raise DataError("FUTURE_EVIDENCE", "Future evidence cannot inform an earlier proposal")
        return cls(**dict(value))


def validate_request(job_type: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    if job_type not in ALLOWED_JOBS:
        raise DataError("UNSUPPORTED_RESEARCH_JOB", "Only predefined offline jobs are allowed")
    allowed = {"bars", "as_of"} if job_type == "DATASET_SUMMARY" else {"bars", "as_of", "strategy_id", "evidence"}
    if set(payload) != allowed:
        raise DataError("INVALID_RESEARCH_INPUT", "Unknown or missing research fields")
    bars = payload["bars"]
    if not isinstance(bars, list) or not 1 <= len(bars) <= 10000:
        raise DataError("RESEARCH_INPUT_SIZE", "Research accepts 1..10000 local bars")
    as_of = payload["as_of"]
    utc(as_of)
    clean = [validate_bar(bar, now=as_of) for bar in bars]
    result = {"bars": clean, "as_of": as_of}
    if job_type == "STRATEGY_REVIEW":
        if payload["strategy_id"] not in STRATEGY_IDS:
            raise DataError("UNKNOWN_STRATEGY", "Cannot load generated or unversioned strategies")
        evidence = payload["evidence"]
        if not isinstance(evidence, list) or not 1 <= len(evidence) <= 20:
            raise DataError("INVALID_EVIDENCE", "Cited proposals require 1..20 sources")
        references = [EvidenceReference.parse(item, as_of=as_of).__dict__ for item in evidence]
        if len({ref['source_id'] for ref in references}) != len(references):
            raise DataError("INVALID_EVIDENCE", "Citation source IDs must be unique")
        result.update(strategy_id=payload["strategy_id"], evidence=references)
    if len(canonical_json(result)) > 12 * 1024 * 1024:
        raise DataError("RESEARCH_INPUT_SIZE", "Research input exceeds byte budget")
    return result


def run_local_job(job_type: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    """Fixed worker entry point. Strings are data; no exec/eval or imports by name."""
    value = validate_request(job_type, payload)
    bars = value["bars"]
    if job_type == "DATASET_SUMMARY":
        by_symbol: dict[str, int] = {}
        for bar in bars:
            by_symbol[bar['symbol']] = by_symbol.get(bar['symbol'], 0) + 1
        return {"kind": "DATASET_SUMMARY", "rows": len(bars), "symbols": by_symbol,
                "dataset_hash": digest(bars), "feeds": sorted({bar['feed'] for bar in bars}),
                "external_cost_usd": "0.00", "execution_authority": "NONE"}
    status = analyze(bars)
    return {"kind": "RESEARCH_PROPOSAL", "proposal_type": "RESEARCH_ONLY",
            "proposal_id": digest({"job_type": job_type, "payload": value}),
            "strategy_version": value["strategy_id"], "created_as_of": value["as_of"],
            "dataset_hash": digest(bars), "readiness": status,
            "candidate_target": evaluate(value["strategy_id"], bars),
            "citations": value["evidence"], "external_cost_usd": "0.00",
            "execution_authority": "NONE", "can_change_active_strategy": False}


class BoundedResearchQueue:
    def __init__(self, *, max_workers: int = 2, max_pending: int = 4,
                 max_jobs_per_day: int = 20, daily_external_budget_usd: str = "0.00",
                 external_models_enabled: bool = False):
        if external_models_enabled:
            raise DataError("EXTERNAL_RESEARCH_DISABLED", "No model/network execution is implemented")
        if any(isinstance(value, bool) or not isinstance(value, int) for value in (max_workers, max_pending, max_jobs_per_day)) or not 1 <= max_workers <= 2 or not 1 <= max_pending <= 8 or not 1 <= max_jobs_per_day <= 100:
            raise DataError("INVALID_RESEARCH_LIMITS", "Research concurrency/queue/daily limits exceeded")
        if Decimal(daily_external_budget_usd) != 0:
            raise DataError("EXTERNAL_RESEARCH_DISABLED", "This local-only worker spends no external budget")
        self.max_workers, self.max_pending, self.max_jobs_per_day = max_workers, max_pending, max_jobs_per_day
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="dq-research-monitor")
        self._jobs, self._events, self._futures = {}, {}, {}
        self._lock = threading.Lock()
        self._closed = False
        self._budget_day, self._submitted = datetime.now(timezone.utc).date(), 0

    def submit(self, job_type: str, payload: Mapping[str, Any], *, timeout_seconds: float = 120) -> str:
        if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)) or not 0 < timeout_seconds <= 120:
            raise DataError("INVALID_RESEARCH_DEADLINE", "Deadline must be >0 and <=120 seconds")
        clean = validate_request(job_type, payload)
        with self._lock:
            if self._closed:
                raise DataError("RESEARCH_CLOSED", "Queue is closed")
            day = datetime.now(timezone.utc).date()
            if day != self._budget_day:
                self._budget_day, self._submitted = day, 0
            if self._submitted >= self.max_jobs_per_day:
                raise DataError("RESEARCH_BUDGET", "Daily local job budget exhausted")
            active = sum(job["status"] in {"QUEUED", "RUNNING"} for job in self._jobs.values())
            if active >= self.max_workers + self.max_pending:
                raise DataError("RESEARCH_QUEUE_FULL", "Bounded research queue is full")
            job_id = uuid4().hex
            deadline = time.monotonic() + timeout_seconds
            self._jobs[job_id] = {"job_id": job_id, "job_type": job_type, "status": "QUEUED",
                                  "input_hash": digest(clean), "timeout_seconds": timeout_seconds,
                                  "budget_day_utc": str(day), "external_cost_usd": "0.00"}
            self._events[job_id] = threading.Event()
            self._submitted += 1
            self._futures[job_id] = self._pool.submit(self._execute, job_id, job_type, clean, deadline)
        return job_id

    def _execute(self, job_id, job_type, payload, deadline):
        event = self._events[job_id]
        with self._lock:
            if event.is_set():
                self._jobs[job_id]["status"] = "CANCELED"
                return
            self._jobs[job_id]["status"] = "RUNNING"
        status, result, error = "FAILED", None, None
        # Construct environment from an allowlist; never copy os.environ or
        # forward broker keys. The child has no Engine or broker object.
        environment = {"PATH": os.defpath, "PYTHONPATH": str(Path(__file__).resolve().parents[2]),
                       "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1", "LANG": "C.UTF-8"}
        try:
            with tempfile.TemporaryDirectory(prefix="dq-research-") as directory:
                request = Path(directory) / "request.json"
                request.write_bytes(canonical_json({"job_type": job_type, "payload": payload}))
                process = subprocess.Popen([sys.executable, "-s", "-m", "dobar_quant.research.worker", str(request)],
                                           cwd=directory, env=environment,
                                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                try:
                    while True:
                        if event.is_set():
                            process.kill()
                            status = "CANCELED"
                            break
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            process.kill()
                            status, error = "TIMED_OUT", "RESEARCH_DEADLINE"
                            break
                        try:
                            output, _ = process.communicate(timeout=min(0.05, remaining))
                            if process.returncode != 0 or len(output) > 256 * 1024:
                                error = "RESEARCH_WORKER_FAILED"
                            else:
                                response = json.loads(output)
                                if response.get("ok"):
                                    status, result = "SUCCEEDED", response["result"]
                                else:
                                    error = response.get("code", "RESEARCH_WORKER_FAILED")
                            break
                        except subprocess.TimeoutExpired:
                            pass
                finally:
                    if process.poll() is None:
                        process.kill()
                    process.communicate()
        except Exception:
            error = "RESEARCH_WORKER_FAILED"
        with self._lock:
            # Cancellation before result publication takes precedence.
            self._jobs[job_id].update(status="CANCELED" if event.is_set() else status,
                                      result=None if event.is_set() else result, error=error)

    def status(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            if job_id not in self._jobs:
                raise DataError("RESEARCH_NOT_FOUND", "Unknown research job")
            return deepcopy(self._jobs[job_id])

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            if job_id not in self._jobs:
                raise DataError("RESEARCH_NOT_FOUND", "Unknown research job")
            if self._jobs[job_id]["status"] not in {"QUEUED", "RUNNING"}:
                return False
            self._events[job_id].set()
            if self._futures[job_id].cancel():
                self._jobs[job_id]["status"] = "CANCELED"
            return True

    def close(self):
        with self._lock:
            self._closed = True
            for event in self._events.values():
                event.set()
        self._pool.shutdown(wait=True, cancel_futures=False)
