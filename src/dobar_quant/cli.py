"""Offline CLI for the local Mac-targeted Dobar Quant service."""
from __future__ import annotations

import argparse
import importlib.metadata
import json
from pathlib import Path
import platform
import secrets
import shutil
import subprocess
import sys
from uuid import uuid4


def _project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _find_static() -> Path | None:
    candidates = (_project_root() / "apps" / "web" / "dist",
                  Path(__file__).resolve().parent / "web")
    return next((p for p in candidates if (p / "index.html").is_file()), None)


def doctor(state_dir: Path) -> dict:
    """Read local runtime facts without loading an engine or reading credentials."""
    nearest = state_dir.resolve()
    while not nearest.exists() and nearest != nearest.parent:
        nearest = nearest.parent
    disk = shutil.disk_usage(nearest)
    versions = {}
    for package in ("fastapi", "uvicorn", "pydantic"):
        try:
            versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            versions[package] = None
    result = {"python": platform.python_version(), "executable": sys.executable,
              "os": platform.system(), "os_release": platform.release(),
              "architecture": platform.machine(), "dependencies": versions,
              "state_directory": str(state_dir.resolve()), "disk_free_bytes": disk.free,
              "frontend_built": _find_static() is not None,
              "mode": "SIMULATED", "external_models": "DISABLED", "broker_credentials_required": False,
              "target": "Mac mini M4 / macOS arm64", "target_validation": "NOT_RUN"}
    if platform.system() == "Darwin":
        for key, argument in (("memory_bytes", "hw.memsize"), ("cpu", "machdep.cpu.brand_string")):
            try:
                read = subprocess.run(["sysctl", "-n", argument], capture_output=True,
                                      text=True, check=False, timeout=3)
                result[key] = read.stdout.strip() if read.returncode == 0 else "unavailable"
            except (OSError, subprocess.TimeoutExpired):
                result[key] = "unavailable"
        result["target_validation"] = "PREFLIGHT_ONLY_NOT_LIFECYCLE_TESTED"
    result["status"] = "OK" if all(versions.values()) else "MISSING_DEPENDENCIES"
    return result


def _serve(args: argparse.Namespace, *, demo: bool = False) -> None:
    import uvicorn
    from .api import create_app
    from .service import LocalService

    service = LocalService.build(args.state_dir, count=args.bars, seed=args.seed,
                                 replay_interval=args.speed)
    token = secrets.token_urlsafe(32)
    app = create_app(service, port=args.port, token=token, dev_origin=args.dev_origin,
                     static_dir=args.static_dir or _find_static())
    url = f"http://127.0.0.1:{args.port}/#token={token}"
    print("Dobar Quant | SIMULATED / SYNTHETIC", flush=True)
    print("Open this private local session URL:", flush=True)
    print(url, flush=True)
    print("The fragment token stays in browser memory and is not sent in URL requests.", flush=True)
    print("Replay runs in this service when the browser closes. Keep this process running.", flush=True)
    if demo:
        print("Use Run replay or Advance events in the dashboard. No brokerage login is needed.", flush=True)
    try:
        uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning",
                    access_log=False, proxy_headers=False)
    finally:
        service.close()


def _replay(args: argparse.Namespace) -> dict:
    from .service import LocalService

    service = LocalService.build(args.state_dir, count=args.bars, seed=args.seed)
    try:
        state = service.snapshot()
        if state.get("gate", {}).get("operator_stop"):
            if not args.resume:
                raise ValueError("PERSISTENT_STOP_ACTIVE: review state and use --resume for an explicit safe simulation resume")
            receipt = service.command("resume_normal", {"command_id": "cli-resume:" + str(uuid4()),
                                      "expected_state_version": state["state_version"]})
            if not receipt.get("accepted"):
                raise ValueError(receipt.get("code", "RESUME_REJECTED"))
        state = service.snapshot()
        receipt = service.command("replay_start", {"command_id": "cli-replay:" + str(uuid4()),
                                   "expected_state_version": state["state_version"]})
        if not receipt.get("accepted"):
            raise ValueError(receipt.get("code", "REPLAY_REJECTED"))
        advanced = 0
        while (args.events is None or advanced < args.events) and service.tick():
            advanced += 1
        state = service.snapshot()
        return {"scope": "LOCAL_SIMULATOR", "data": "SYNTHETIC", "events_advanced": advanced,
                "replay": state["replay"], "cash": state.get("cash", {}),
                "positions": state.get("positions", {}), "orders": len(state.get("orders", [])),
                "fill_count": state.get("fill_count", 0), "gate": state.get("gate", {}),
                "provenance": state["provenance"]}
    finally:
        service.close()


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="dobar-quant", description="Offline Dobar Quant simulation and local dashboard")
    sub = root.add_subparsers(dest="action", required=True)
    for name in ("doctor", "demo", "serve", "replay", "backup"):
        item = sub.add_parser(name)
        item.add_argument("--state-dir", type=Path, default=Path("data/dobar_quant"),
                          help="Dedicated local state directory (default: data/dobar_quant)")
        if name in {"demo", "serve", "replay"}:
            item.add_argument("--bars", type=int, default=None, help="Synthetic bars per symbol; new runs default to 180")
            item.add_argument("--seed", type=int, default=None, help="Synthetic seed; new runs default to 7")
        if name in {"demo", "serve"}:
            item.add_argument("--port", type=int, default=8765)
            item.add_argument("--speed", type=float, default=0.05, help="Seconds per timeline event during automatic replay")
            item.add_argument("--dev-origin", default=None, help="Explicit loopback Vite origin, for local development only")
            item.add_argument("--static-dir", type=Path, default=None, help="Existing compiled dashboard directory")
        if name == "replay":
            item.add_argument("--events", type=int, default=None, help="Bounded number of timeline events, otherwise finish dataset")
            item.add_argument("--resume", action="store_true", help="Explicitly request safe simulation resume from a prior operator stop")
        if name == "backup":
            item.add_argument("destination", type=Path, help="New SQLite backup path; existing files are not overwritten")
    return root


def main(argv: list[str] | None = None) -> None:
    args = parser().parse_args(argv)
    try:
        if args.action == "doctor":
            result = doctor(args.state_dir)
        elif args.action in {"demo", "serve"}:
            _serve(args, demo=args.action == "demo")
            return
        elif args.action == "replay":
            if args.events is not None and args.events < 1:
                raise ValueError("EVENT_COUNT_MUST_BE_POSITIVE")
            result = _replay(args)
        else:
            from .service import backup_database
            result = backup_database(args.state_dir / "engine.sqlite", args.destination)
        print(json.dumps(result, indent=2, default=str))
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"Dobar Quant: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc


if __name__ == "__main__":
    main()
