"""Loopback-only HTTP interface. No public broker or fixture-injection route."""
from __future__ import annotations

from contextlib import asynccontextmanager
import hmac
from pathlib import Path
import re
import secrets
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field

from .service import LocalService, PUBLIC_COMMANDS


MAX_BODY_BYTES = 16_384
ID_PATTERN = re.compile(r"^[A-Za-z0-9:_-]{1,128}$")
RELAXING_COMMANDS = {"resume_strategies", "resume_normal", "resume_reductions_only", "replay_start"}


class CommandEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(min_length=1, max_length=64)
    payload: dict[str, Any]


class AnalysisEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: str = Field(min_length=1, max_length=16)
    payload: dict[str, Any]


def validate_analysis(envelope: AnalysisEnvelope) -> tuple[str, dict[str, Any]]:
    action, payload = envelope.action, envelope.payload.copy()
    if action not in {"start", "cancel"}:
        raise HTTPException(403, "ANALYSIS_ACTION_NOT_EXPOSED")
    allowed = {"command_id", "job_id"} if action == "cancel" else {"command_id"}
    if set(payload) != allowed:
        raise HTTPException(422, "INVALID_ANALYSIS_FIELDS")
    if any(not isinstance(value, str) or not ID_PATTERN.fullmatch(value) for value in payload.values()):
        raise HTTPException(422, "VALID_ANALYSIS_ID_REQUIRED")
    return action, payload


def validate_command(envelope: CommandEnvelope) -> tuple[str, dict[str, Any]]:
    name, payload = envelope.name, envelope.payload.copy()
    if name not in PUBLIC_COMMANDS:
        raise HTTPException(403, "COMMAND_NOT_EXPOSED")
    allowed = {"command_id", "expected_state_version"}
    if name == "replay_start":
        allowed.add("speed_seconds")
    if name == "replay_step":
        allowed.add("count")
    if name == "cancel_order":
        allowed.add("intent_id")
    if set(payload) - allowed:
        raise HTTPException(422, "UNKNOWN_COMMAND_FIELD")
    command_id = payload.get("command_id")
    if not isinstance(command_id, str) or not ID_PATTERN.fullmatch(command_id):
        raise HTTPException(422, "VALID_COMMAND_ID_REQUIRED")
    version = payload.get("expected_state_version")
    if version is not None and (isinstance(version, bool) or not isinstance(version, int) or version < 0):
        raise HTTPException(422, "INVALID_EXPECTED_STATE_VERSION")
    if name in RELAXING_COMMANDS and version is None:
        raise HTTPException(428, "EXPECTED_STATE_VERSION_REQUIRED")
    if name == "replay_step":
        count = payload.get("count", 20)
        if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 200:
            raise HTTPException(422, "STEP_COUNT_MUST_BE_1_TO_200")
        payload["count"] = count
    if name == "replay_start" and "speed_seconds" in payload:
        speed = payload["speed_seconds"]
        if isinstance(speed, bool) or not isinstance(speed, (int, float)) or not 0.01 <= speed <= 5:
            raise HTTPException(422, "INVALID_REPLAY_SPEED")
    if name == "cancel_order":
        intent_id = payload.get("intent_id")
        if not isinstance(intent_id, str) or not ID_PATTERN.fullmatch(intent_id):
            raise HTTPException(422, "VALID_INTENT_ID_REQUIRED")
    return name, payload


def _validated_dev_origin(origin: str | None) -> str | None:
    if origin is None:
        return None
    parsed = urlsplit(origin)
    if (parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"}
            or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment
            or parsed.port is None):
        raise ValueError("DEV_ORIGIN_MUST_BE_AN_EXACT_HTTP_LOOPBACK_ORIGIN")
    return origin


def create_app(service: LocalService, *, port: int = 8765, token: str | None = None,
               dev_origin: str | None = None, static_dir: Path | None = None,
               start_worker: bool = True) -> FastAPI:
    if isinstance(port, bool) or not 1 <= port <= 65535:
        raise ValueError("INVALID_LOOPBACK_PORT")
    token = token or secrets.token_urlsafe(32)
    if len(token) < 32:
        raise ValueError("CONTROL_TOKEN_TOO_SHORT")
    origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
    if dev := _validated_dev_origin(dev_origin):
        origins.add(dev)
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    if port == 80:
        hosts |= {"127.0.0.1", "localhost"}
    static_root = Path(static_dir).resolve() if static_dir else None

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if start_worker:
            service.start()
        try:
            yield
        finally:
            service.close()

    app = FastAPI(title="Dobar Quant Local", docs_url=None, redoc_url=None,
                  openapi_url=None, lifespan=lifespan)
    app.state.control_token = token
    app.state.service = service

    @app.middleware("http")
    async def protect_local_surface(request: Request, call_next):
        if request.headers.get("host", "").lower() not in hosts:
            return JSONResponse({"detail": "HOST_REJECTED"}, status_code=400)
        origin = request.headers.get("origin")
        if origin is not None and origin not in origins:
            return JSONResponse({"detail": "ORIGIN_REJECTED"}, status_code=403)
        if request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"detail": "CROSS_SITE_REJECTED"}, status_code=403)
        if request.method not in {"GET", "HEAD"}:
            if origin not in origins:
                return JSONResponse({"detail": "ORIGIN_REQUIRED"}, status_code=403)
            supplied = request.headers.get("x-dq-control-token", "")
            if not hmac.compare_digest(supplied.encode("utf-8"), token.encode("utf-8")):
                return JSONResponse({"detail": "CONTROL_TOKEN_REQUIRED"}, status_code=403)
            if request.headers.get("content-type", "").split(";", 1)[0].lower() != "application/json":
                return JSONResponse({"detail": "JSON_CONTENT_TYPE_REQUIRED"}, status_code=415)
            declared = request.headers.get("content-length")
            if declared is not None:
                try:
                    length = int(declared)
                except ValueError:
                    return JSONResponse({"detail": "INVALID_CONTENT_LENGTH"}, status_code=400)
                if length < 0:
                    return JSONResponse({"detail": "INVALID_CONTENT_LENGTH"}, status_code=400)
                if length > MAX_BODY_BYTES:
                    return JSONResponse({"detail": "REQUEST_TOO_LARGE"}, status_code=413)
            chunks, received = [], 0
            async for chunk in request.stream():
                received += len(chunk)
                if received > MAX_BODY_BYTES:
                    return JSONResponse({"detail": "REQUEST_TOO_LARGE"}, status_code=413)
                chunks.append(chunk)
            # Starlette's cached request hands these bounded bytes to the router.
            request._body = b"".join(chunks)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
            "base-uri 'none'; form-action 'self'; object-src 'none'"
        )
        return response

    @app.get("/api/health")
    def health():
        return service.health()

    @app.get("/api/snapshot")
    def snapshot():
        return service.snapshot()

    @app.post("/api/commands")
    def command(envelope: CommandEnvelope):
        name, payload = validate_command(envelope)
        try:
            receipt = service.command(name, payload)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from exc
        status = 409 if receipt.get("code") in {"STALE_STATE", "STATE_VERSION_CONFLICT", "IDEMPOTENCY_CONFLICT"} else 200
        return JSONResponse(receipt, status_code=status)

    @app.get("/api/research")
    def research():
        return service.analysis("research")

    @app.get("/api/backtests")
    def backtests():
        state = service.snapshot()
        return {**service.analysis("backtest"), "current_replay": state.get("replay", {}),
                "dataset": state.get("provenance", {})}

    def run_analysis(kind: str, envelope: AnalysisEnvelope):
        action, payload = validate_analysis(envelope)
        try:
            receipt = service.analysis_command(kind, action, payload)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from exc
        return JSONResponse(receipt, status_code=409 if receipt.get("code") == "IDEMPOTENCY_CONFLICT" else 200)

    @app.post("/api/research/commands")
    def research_command(envelope: AnalysisEnvelope):
        return run_analysis("research", envelope)

    @app.post("/api/backtests/commands")
    def backtest_command(envelope: AnalysisEnvelope):
        return run_analysis("backtest", envelope)

    @app.get("/{asset_path:path}")
    def frontend(asset_path: str):
        if asset_path.startswith("api/"):
            raise HTTPException(404, "NOT_FOUND")
        if not static_root or not (static_root / "index.html").is_file():
            return PlainTextResponse(
                "The local engine is available. Build the dashboard with `npm run build` "
                "in apps/web, then restart this service. API: /api/health. "
                "This response is not a simulated dashboard.", status_code=503)
        if asset_path:
            target = (static_root / asset_path).resolve()
            if not target.is_relative_to(static_root):
                raise HTTPException(404, "NOT_FOUND")
            if target.is_file():
                return FileResponse(target)
            if "." in Path(asset_path).name:
                raise HTTPException(404, "ASSET_NOT_FOUND")
        return FileResponse(static_root / "index.html", media_type="text/html")

    return app
