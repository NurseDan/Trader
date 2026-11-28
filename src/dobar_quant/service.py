"""Local, browser-independent orchestration of the production simulation engine."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import sqlite3
import subprocess
import sys
import threading
import time
from typing import Any
from uuid import uuid4


DEFAULT_SYMBOLS = ("XONE", "XTWO")
DEFAULT_STRATEGIES = ("trend_breakout_v1", "filtered_mean_reversion_v1")
REPLAY_COMMANDS = {"replay_start": "start", "replay_pause": "pause", "replay_step": "step"}
ENGINE_COMMANDS = frozenset({
    "pause_strategies", "resume_strategies", "stop_new_orders", "resume_normal",
    "resume_reductions_only", "cancel_order", "cancel_open_orders", "close_positions",
})
PUBLIC_COMMANDS = frozenset(REPLAY_COMMANDS) | ENGINE_COMMANDS


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def backup_database(source: Path, destination: Path) -> dict[str, Any]:
    """Use SQLite's online backup API, including committed WAL contents."""
    source, destination = source.resolve(), destination.resolve()
    if not source.is_file():
        raise ValueError("DATABASE_NOT_FOUND")
    if destination.exists() or destination == source:
        raise ValueError("BACKUP_DESTINATION_EXISTS")
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=5) as reader:
            with sqlite3.connect(destination) as writer:
                reader.backup(writer)
                result = writer.execute("PRAGMA integrity_check").fetchone()[0]
                if result != "ok":
                    raise ValueError("BACKUP_INTEGRITY_FAILED")
        destination.chmod(0o600)
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
    return {"path": str(destination), "bytes": destination.stat().st_size,
            "sha256": hashlib.sha256(destination.read_bytes()).hexdigest(),
            "integrity_check": "ok", "created_at": utc_now(),
            "paper_session_restored": False}


class LocalService:
    """One engine owner and one replay worker, independent of any web page.

    The only inputs are application-owned synthetic bars. HTTP callers cannot
    inject events, prices, broker clients, keys, or arbitrary configuration.
    """

    def __init__(self, engine: Any, bars: list[dict[str, Any]], *,
                 replay_interval: float = 0.05, start_worker: bool = False):
        from .research import ReplayRunner

        self.engine = engine
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._closing = threading.Event()
        self._thread: threading.Thread | None = None
        self._closed = False
        self._error: str | None = None
        self.started_at = utc_now()
        self.process_id = str(uuid4())
        self._started_monotonic = time.monotonic()
        self._last_monotonic = self._started_monotonic
        self._last_wall = time.time()
        self._bars = deepcopy(bars)
        self._analysis_root = Path(engine.database_path).parent / "analysis"
        self._analysis_root.mkdir(mode=0o700, exist_ok=True)
        self._analysis_db = sqlite3.connect(self._analysis_root / "analysis.sqlite", check_same_thread=False)
        self._analysis_db.execute("PRAGMA journal_mode=WAL")
        self._analysis_db.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, body TEXT NOT NULL)")
        self._analysis_db.execute("CREATE TABLE IF NOT EXISTS receipts (id TEXT PRIMARY KEY, hash TEXT NOT NULL, body TEXT NOT NULL)")
        self._jobs = {row[0]: json.loads(row[1]) for row in self._analysis_db.execute("SELECT id, body FROM jobs")}
        for job in self._jobs.values():
            if job["status"] in {"QUEUED", "RUNNING", "CANCEL_PENDING"}:
                job.update(status="INTERRUPTED", error="SERVICE_RESTARTED", finished_at=utc_now())
                self._save_job(job)
        self._analysis_db.commit()
        self._research_queue = None
        self._research_ids: set[str] = set()
        self._backtest_thread: threading.Thread | None = None
        self._backtest_cancel = threading.Event()
        self._replay_interval = min(max(float(replay_interval), 0.01), 5.0)
        snapshot = engine.snapshot()
        if snapshot["execution_mode"] != "SIMULATED":
            raise ValueError("LOCAL_SERVICE_SIMULATION_ONLY")
        previous = snapshot.get("replay") or {}
        self.runner = ReplayRunner(engine, self._bars, cursor=int(previous.get("cursor", 0)))
        prior_dataset = previous.get("dataset_id")
        if prior_dataset and prior_dataset != self.runner.dataset_id:
            raise ValueError("REPLAY_DATASET_CHANGED_USE_A_NEW_STATE_DIRECTORY")
        if prior_dataset:
            # Covers abrupt process loss as well as graceful shutdown. Opening
            # a page or restarting the service never grants dispatch permission.
            engine.command("stop_new_orders", {"command_id": "startup:" + str(uuid4())})
        self._checkpoint(running=False, steps_remaining=0,
                         speed_seconds=previous.get("speed_seconds", self._replay_interval))
        if start_worker:
            self.start()

    def _save_job(self, job: dict[str, Any]) -> None:
        self._analysis_db.execute("INSERT OR REPLACE INTO jobs(id, body) VALUES (?, ?)",
                                  (job["job_id"], json.dumps(job, sort_keys=True)))
        self._analysis_db.commit()

    def _refresh_research(self) -> None:
        if self._research_queue is None:
            return
        for job_id in self._research_ids:
            status = self._research_queue.status(job_id)
            job = self._jobs[job_id]
            if status != job.get("worker"):
                job.update(status=status["status"], worker=status, result=status.get("result"), error=status.get("error"))
                if status["status"] not in {"QUEUED", "RUNNING"}:
                    job.setdefault("finished_at", utc_now())
                self._save_job(job)

    def analysis(self, kind: str) -> dict[str, Any]:
        with self._lock:
            self._refresh_research()
            jobs = [deepcopy(job) for job in self._jobs.values() if job["kind"] == kind]
            jobs.sort(key=lambda job: job["created_at"], reverse=True)
            return {"jobs" if kind == "research" else "runs": jobs[:100],
                    "scope": "LOCAL_SIMULATOR", "external_models_enabled": False,
                    "broker_access": False, "external_cost_usd": "0.00",
                    "max_concurrent": 1, "max_jobs_per_day": 20,
                    "deadline_seconds": 120, "provenance": "SYNTHETIC"}

    def analysis_command(self, kind: str, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Fixed local jobs only. HTTP never supplies data, paths, code or config."""
        if kind not in {"research", "backtest"} or action not in {"start", "cancel"}:
            raise ValueError("ANALYSIS_ACTION_NOT_EXPOSED")
        with self._lock:
            if self._closed:
                raise RuntimeError("SERVICE_CLOSED")
            command_id = payload["command_id"]
            fingerprint = hashlib.sha256(json.dumps({"kind": kind, "action": action, "payload": payload}, sort_keys=True).encode()).hexdigest()
            previous = self._analysis_db.execute("SELECT hash, body FROM receipts WHERE id=?", (command_id,)).fetchone()
            if previous:
                return json.loads(previous[1]) if previous[0] == fingerprint else {"accepted": False, "code": "IDEMPOTENCY_CONFLICT"}
            self._refresh_research()
            if action == "cancel":
                job = self._jobs.get(payload.get("job_id"))
                if job is None or job["kind"] != kind:
                    result = {"accepted": False, "code": "JOB_NOT_FOUND"}
                elif job["status"] not in {"RUNNING", "QUEUED", "CANCEL_PENDING"}:
                    result = {"accepted": True, "code": "JOB_ALREADY_TERMINAL", "job_id": job["job_id"]}
                else:
                    if kind == "research":
                        self._research_queue.cancel(job["job_id"])
                    else:
                        self._backtest_cancel.set()
                    job["status"] = "CANCEL_PENDING"
                    self._save_job(job)
                    result = {"accepted": True, "code": "CANCEL_REQUESTED", "job_id": job["job_id"]}
            else:
                today = utc_now()[:10]
                same_kind = [job for job in self._jobs.values() if job["kind"] == kind]
                if sum(job["created_at"].startswith(today) for job in same_kind) >= 20:
                    result = {"accepted": False, "code": "LOCAL_JOB_BUDGET_EXHAUSTED"}
                elif any(job["status"] in {"QUEUED", "RUNNING", "CANCEL_PENDING"} for job in same_kind):
                    result = {"accepted": False, "code": "LOCAL_JOB_ALREADY_ACTIVE"}
                elif kind == "research":
                    from .data import utc
                    from .research import BoundedResearchQueue
                    as_of = self.engine.snapshot()["now"]
                    observed = [bar for bar in self._bars if max(utc(bar["available_at"]), utc(bar["received_at"])) <= utc(as_of)]
                    if not observed:
                        result = {"accepted": False, "code": "NO_COMPLETED_OBSERVATIONS", "message": "Advance the replay until completed bars are observable."}
                    else:
                        if self._research_queue is None:
                            self._research_queue = BoundedResearchQueue(max_workers=1, max_pending=1)
                        job_id = self._research_queue.submit("DATASET_SUMMARY", {"bars": observed, "as_of": as_of}, timeout_seconds=120)
                        self._research_ids.add(job_id)
                        job = {"job_id": job_id, "kind": kind, "job_type": "DATASET_SUMMARY", "created_at": utc_now(),
                               "status": "QUEUED", "as_of": as_of, "observed_bar_count": len(observed), "provenance": "SYNTHETIC"}
                        self._jobs[job_id] = job
                        self._save_job(job)
                        result = {"accepted": True, "job_id": job_id, "code": "JOB_QUEUED"}
                else:
                    job_id = uuid4().hex
                    source = deepcopy(self.engine.snapshot()["replay"]["source"])
                    # Bound expensive isolated verification independently of the main replay.
                    source["bars_per_symbol"] = min(source["bars_per_symbol"], 180)
                    job = {"job_id": job_id, "kind": kind, "name": "Fixed two-strategy synthetic verification", "created_at": utc_now(),
                           "status": "QUEUED", "source": source, "provenance": "SYNTHETIC", "deadline_seconds": 120,
                           "trial_count": len(same_kind) + 1, "execution_scope": "LOCAL_SIMULATOR"}
                    self._jobs[job_id] = job
                    self._save_job(job)
                    self._backtest_cancel = threading.Event()
                    self._backtest_thread = threading.Thread(target=self._run_backtest, args=(job_id,), name="dobar-backtest-monitor", daemon=True)
                    self._backtest_thread.start()
                    result = {"accepted": True, "job_id": job_id, "code": "JOB_QUEUED"}
            self._analysis_db.execute("INSERT INTO receipts(id, hash, body) VALUES (?, ?, ?)",
                                     (command_id, fingerprint, json.dumps(result, sort_keys=True)))
            self._analysis_db.commit()
            return result

    def _run_backtest(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs[job_id]
            job["status"] = "RUNNING"
            self._save_job(job)
            job_dir = self._analysis_root / job_id
            job_dir.mkdir(mode=0o700)
            request = job_dir / "request.json"
            request.write_text(json.dumps({"source": job["source"], "trial_count": job["trial_count"]}), encoding="utf-8")
        environment = {"PATH": os.defpath, "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
                       "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1", "LANG": "C.UTF-8"}
        status, error, report = "FAILED", None, None
        deadline = time.monotonic() + 120
        try:
            process = subprocess.Popen([sys.executable, "-s", "-m", "dobar_quant.service", "--backtest-worker", str(request)],
                                       cwd=job_dir, env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                while True:
                    if self._backtest_cancel.is_set() or self._closing.is_set():
                        process.kill()
                        status = "CANCELED"
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        process.kill()
                        status, error = "TIMED_OUT", "BACKTEST_DEADLINE"
                        break
                    try:
                        code = process.wait(timeout=min(0.1, remaining))
                        response_path = job_dir / "response.json"
                        if code == 0 and response_path.is_file() and response_path.stat().st_size < 4 * 1024 * 1024:
                            report = json.loads(response_path.read_text())
                            status = "SUCCEEDED" if report.get("done") else "FAILED"
                            error = None if status == "SUCCEEDED" else "BACKTEST_INCOMPLETE"
                        else:
                            error = "BACKTEST_WORKER_FAILED"
                        break
                    except subprocess.TimeoutExpired:
                        pass
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=3)
        except Exception:
            error = "BACKTEST_WORKER_FAILED"
        with self._lock:
            self._jobs[job_id].update(status="CANCELED" if self._backtest_cancel.is_set() else status,
                                      error=error, result=None if self._backtest_cancel.is_set() else report,
                                      finished_at=utc_now())
            self._save_job(self._jobs[job_id])

    @classmethod
    def build(cls, workdir: Path, *, count: int | None = None, seed: int | None = None,
              replay_interval: float = 0.05) -> "LocalService":
        from .data import synthetic_bars
        from .engine import Engine

        workdir = Path(workdir)
        config = {"execution_mode": "SIMULATED", "data_mode": "SYNTHETIC",
                  "symbols": list(DEFAULT_SYMBOLS),
                  "active_strategy_ids": list(DEFAULT_STRATEGIES),
                  "now": "2026-11-23T14:30:00Z"}
        engine = Engine(workdir, config=None if (workdir / "engine.sqlite").exists() else config)
        try:
            source = (engine.snapshot().get("replay") or {}).get("source") or {}
            count = source.get("bars_per_symbol", 180) if count is None else count
            seed = source.get("seed", 7) if seed is None else seed
            if isinstance(count, bool) or not isinstance(count, int) or not 101 <= count <= 5000:
                raise ValueError("BAR_COUNT_MUST_BE_BETWEEN_101_AND_5000")
            if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= 2**31 - 1:
                raise ValueError("INVALID_SYNTHETIC_SEED")
            bars: list[dict[str, Any]] = []
            for symbol in DEFAULT_SYMBOLS:
                bars.extend(synthetic_bars(symbol=symbol, count=count, seed=seed))
            result = cls(engine, bars, replay_interval=replay_interval)
            result._checkpoint(source={"generator": "synthetic_bars", "version": 1,
                                       "bars_per_symbol": count, "seed": seed,
                                       "symbols": list(DEFAULT_SYMBOLS)})
            return result
        except BaseException:
            engine.close()
            raise

    def _checkpoint(self, **changes: Any) -> dict[str, Any]:
        payload = {"command_id": "checkpoint:" + str(uuid4()),
                   "dataset_id": self.runner.dataset_id,
                   "cursor": self.runner.cursor, "total": self.runner.total,
                   **changes}
        receipt = self.engine.command("replay_checkpoint", payload)
        if not receipt.get("accepted"):
            raise ValueError(receipt.get("code", "REPLAY_CHECKPOINT_FAILED"))
        return receipt

    def start(self) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("SERVICE_CLOSED")
            if self._thread and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._run, name="dobar-replay", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        while not self._closing.is_set():
            try:
                progressed = self.tick()
                with self._lock:
                    replay = self.engine.snapshot().get("replay", {})
                    interval = min(max(float(replay.get("speed_seconds", self._replay_interval)), 0.01), 5.0)
            except Exception as exc:
                with self._lock:
                    self._error = type(exc).__name__ + ": " + str(exc)[:240]
                    try:
                        self._checkpoint(running=False, steps_remaining=0)
                    except Exception:
                        pass
                progressed, interval = False, 0.25
            self._wake.wait(interval if progressed else 0.2)
            self._wake.clear()

    def _check_resume(self) -> None:
        monotonic, wall = time.monotonic(), time.time()
        monotonic_gap, wall_gap = monotonic - self._last_monotonic, wall - self._last_wall
        self._last_monotonic, self._last_wall = monotonic, wall
        if monotonic_gap > 30 or abs(wall_gap - monotonic_gap) > 10:
            self.engine.deliver({"kind": "system_resume", "event_id": "watchdog:" + str(uuid4()),
                                 "slept_seconds": max(0, wall_gap), "at": self.engine.snapshot()["now"]})
            self._checkpoint(running=False, steps_remaining=0)

    def tick(self) -> bool:
        """Process at most one timeline event so controls can interleave."""
        with self._lock:
            if self._closed or self._closing.is_set():
                return False
            self._check_resume()
            state = self.engine.snapshot()
            replay = state.get("replay") or {}
            remaining = int(replay.get("steps_remaining", 0))
            if not replay.get("running", False) and remaining <= 0:
                return False
            if self.runner.cursor >= self.runner.total:
                self._checkpoint(running=False, steps_remaining=0)
                return False
            self.runner.step(1)
            done = self.runner.cursor >= self.runner.total
            self._checkpoint(running=bool(replay.get("running")) and not done,
                             steps_remaining=max(0, remaining - 1) if not done else 0)
            self._error = None
            return True

    def command(self, name: str, payload: dict[str, Any]) -> dict[str, Any]:
        if name not in PUBLIC_COMMANDS:
            raise ValueError("COMMAND_NOT_EXPOSED")
        with self._lock:
            if self._closed:
                raise RuntimeError("SERVICE_CLOSED")
            if name in REPLAY_COMMANDS:
                if name != "replay_pause" and self.runner.cursor >= self.runner.total:
                    return {"accepted": False, "code": "REPLAY_COMPLETE",
                            "message": "This dataset has ended. Use a separate state directory for a new run."}
                request = {**payload, "action": REPLAY_COMMANDS[name]}
                result = self.engine.command("replay_control", request)
            else:
                result = self.engine.command(name, payload)
                if name in {"cancel_order", "cancel_open_orders"} and result.get("accepted"):
                    # Cancellation doesn't need a future price observation. In
                    # this simulation-only service it must also work after the
                    # finite dataset ends or while replay is paused. Avoid an
                    # empty dispatch turn on a repeated command receipt.
                    if any(op["operation"] == "CANCEL" and op["state"] == "PREPARED"
                           for op in self.engine.snapshot()["outbox"]):
                        self.engine.dispatch()
            self._wake.set()
            return result

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            state = deepcopy(self.engine.snapshot())
            state.pop("database_path", None)
            state.pop("command_receipts", None)
            state.pop("config", None)
            orders = state.get("orders", [])
            state["orders"] = orders[-250:]
            journal = state.get("journal", [])
            state["journal"] = journal[-150:]
            state["service"] = {
                "id": self.process_id, "started_at": self.started_at, "observed_at": utc_now(),
                "uptime_seconds": round(time.monotonic() - self._started_monotonic, 1),
                "worker_running": bool(self._thread and self._thread.is_alive()),
                "error": self._error, "platform": platform.system(),
                "broker_connected": False, "external_models_enabled": False,
                "execution_scope": "LOCAL_SIMULATOR", "browser_required": False,
            }
            state["provenance"] = {"kind": "SYNTHETIC", "dataset_id": self.runner.dataset_id,
                                   "bar_count": len(self._bars), "interval_seconds": 300,
                                   "description": "Invented deterministic prices for software verification. Not market performance."}
            replay = state.setdefault("replay", {})
            replay.update(cursor=self.runner.cursor, total=self.runner.total,
                          complete=self.runner.cursor >= self.runner.total)
            return state

    def health(self) -> dict[str, Any]:
        state = self.snapshot()
        return {"status": "degraded" if self._error else "ok",
                "execution_mode": state["execution_mode"], "data_mode": state["data_mode"],
                "state_version": state.get("state_version"),
                "service": state["service"], "health": state.get("health", {}),
                "gate": state.get("gate", {})}

    def backup(self, destination: Path) -> dict[str, Any]:
        with self._lock:
            result = self.engine.backup(Path(destination))
            return result if isinstance(result, dict) else {"path": str(destination), "accepted": True}

    def close(self) -> None:
        if self._closed:
            return
        self._closing.set()
        self._backtest_cancel.set()
        self._wake.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=5)
            if self._thread.is_alive():
                raise RuntimeError("REPLAY_WORKER_DID_NOT_STOP")
        if self._research_queue is not None:
            self._research_queue.close()
        if self._backtest_thread and self._backtest_thread is not threading.current_thread():
            self._backtest_thread.join(timeout=5)
            if self._backtest_thread.is_alive():
                raise RuntimeError("BACKTEST_WORKER_DID_NOT_STOP")
        with self._lock:
            try:
                self._refresh_research()
                self._checkpoint(running=False, steps_remaining=0)
                self.engine.command("stop_new_orders", {"command_id": "shutdown:" + str(uuid4())})
            finally:
                self.engine.close()
                self._analysis_db.close()
                self._closed = True


def _backtest_worker(request_path: Path) -> None:
    """Internal trusted subprocess entry. Not an HTTP or generated-code API."""
    from .config import validate_config
    from .data import synthetic_bars, synthetic_calendar
    from .research import run_backtest
    from .research.snapshots import canonical_json, digest

    values = json.loads(request_path.read_text())
    source = values["source"]
    count, seed = source["bars_per_symbol"], source["seed"]
    if not isinstance(count, int) or not 101 <= count <= 180 or not isinstance(seed, int):
        raise ValueError("INVALID_FIXED_BACKTEST_SOURCE")
    bars = [bar for symbol in DEFAULT_SYMBOLS for bar in synthetic_bars(symbol=symbol, count=count, seed=seed)]
    config = validate_config({"execution_mode": "SIMULATED", "data_mode": "SYNTHETIC", "symbols": list(DEFAULT_SYMBOLS)})
    calendar = synthetic_calendar()
    package_root = Path(__file__).resolve().parent
    source_hash = hashlib.sha256(b"".join(path.read_bytes() for path in sorted(package_root.rglob("*.py")))).hexdigest()
    source_commit = "UNRECORDED"
    try:
        checked = subprocess.run(["git", "-C", str(package_root), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=3)
        if checked.returncode == 0:
            source_commit = checked.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    manifest = {"source_commit": source_commit, "source_content_hash": source_hash,
                "strategy_version": list(DEFAULT_STRATEGIES), "config_hash": digest(config),
                "dataset_hash": digest(bars), "calendar_version": calendar.version,
                "feed": "SYNTHETIC", "adjustment": "RAW", "fill_model_version": "next-eligible-open-v1",
                "fee_model_version": "exact-notional-bps-v1", "trial_count": values["trial_count"], "seed": seed,
                "split": {"kind": "FIXED_SYNTHETIC_VERIFICATION", "tuned": False, "market_evidence": False}}
    result = run_backtest(request_path.parent / "engine", bars, config=config,
                          experiment=manifest, calendar=calendar, timeout_seconds=115)
    # The full result and immutable manifest remain in the isolated engine folder.
    state = result["snapshot"]
    compact = {"done": result["done"], "experiment_id": result["experiment_id"], "manifest": manifest,
               "event_count": result["event_count"], "equity": state["equity"], "cash": state["cash"],
               "positions": state["positions"], "fill_count": state["fill_count"], "fees": state["fees"],
               "realized_pnl": state["realized_pnl"], "gate": state["gate"], "execution_scope": "LOCAL_SIMULATOR"}
    response = request_path.parent / "response.json"
    response.write_bytes(canonical_json(compact))
    response.chmod(0o600)


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "--backtest-worker":
        raise SystemExit("Internal worker requires a validated local request.")
    _backtest_worker(Path(sys.argv[2]).resolve())
