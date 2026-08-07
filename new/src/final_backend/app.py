"""FastAPI application for the TEKNOFEST final live-demo backend."""

from __future__ import annotations

import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse

from final_backend.gateway import OpenGatewayClient, OpenGatewayError
from final_backend.inference import RunManager, RunRecord
from final_backend.schemas import (
    AuthStartRequest,
    AuthStartResponse,
    MobileAuthExchangeRequest,
    MobileSessionResponse,
    QodCreateRequest,
    RunResponse,
    SessionResponse,
)
from final_backend.sessions import SessionStore, UserSession
from final_backend.settings import BackendSettings


def create_app(
    settings: BackendSettings | None = None,
    *,
    gateway: OpenGatewayClient | None = None,
    run_manager: RunManager | None = None,
) -> FastAPI:
    settings = settings or BackendSettings.from_env()
    settings.data_root.mkdir(parents=True, exist_ok=True)
    session_store = SessionStore(
        auth_state_ttl_s=settings.auth_state_ttl_s,
        session_ttl_s=settings.session_ttl_s,
    )
    gateway = gateway or OpenGatewayClient(settings)
    run_manager = run_manager or RunManager(settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        await run_manager.close()
        await gateway.close()

    app = FastAPI(
        title="TEKNOFEST Final Backend",
        version="1.1.0",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.sessions = session_store
    app.state.gateway = gateway
    app.state.runs = run_manager

    if settings.allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.allowed_origins),
            allow_credentials=True,
            allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "x-correlator"],
        )

    @app.exception_handler(OpenGatewayError)
    async def gateway_error_handler(_request: Request, exc: OpenGatewayError) -> JSONResponse:
        status = _gateway_http_status(exc)
        return JSONResponse(
            status_code=status,
            content={
                "error": exc.code or "open_gateway_error",
                "message": str(exc),
                "upstreamStatus": exc.status_code,
            },
        )

    @app.get("/")
    async def index() -> dict[str, Any]:
        return {
            "service": "TEKNOFEST Final Backend",
            "status": "ready",
            "gatewayConfigured": not bool(settings.gateway_missing_fields()),
            "hlsMasterUrl": settings.hls_master_url,
        }

    @app.get("/health")
    async def health() -> dict[str, Any]:
        gateway_health = await gateway.readiness()
        return {
            "status": "ready" if gateway_health["ready"] else "degraded",
            "ready": bool(gateway_health["ready"]),
            "backendReachable": True,
            "gatewayConfigured": bool(gateway_health["configured"]),
            "gatewayReachable": bool(gateway_health["reachable"]),
            "gatewayReady": bool(gateway_health["ready"]),
            "gatewayHttpStatus": gateway_health["httpStatus"],
            "gatewayMissingConfiguration": gateway_health["missingConfiguration"],
            "gatewayError": gateway_health["error"],
            "aiImage": settings.ai_image,
        }

    @app.post("/api/v1/auth/start", response_model=AuthStartResponse)
    async def start_auth(payload: AuthStartRequest) -> AuthStartResponse:
        flow = session_store.begin_auth(payload.phoneNumber, client_mode=payload.clientMode)
        return AuthStartResponse(
            authorizationUrl=gateway.authorization_url(state=flow.state),
            flowId=flow.flow_id,
            correlationId=flow.correlation_id,
        )

    @app.get("/api/v1/auth/callback")
    async def auth_callback(code: str, state: str) -> Response:
        flow = session_store.consume_auth(state)
        if flow is None:
            return RedirectResponse(_with_query(settings.frontend_url, auth="failed", reason="invalid_state"))
        try:
            token = await gateway.exchange_code(code)
            verified = await gateway.verify_number(
                token=token,
                phone_number=flow.phone_number,
                correlation_id=flow.correlation_id,
            )
        except OpenGatewayError:
            return RedirectResponse(
                _with_query(_flow_callback_url(flow.client_mode, settings), auth="failed", reason="gateway")
            )
        if not verified:
            return RedirectResponse(
                _with_query(
                    _flow_callback_url(flow.client_mode, settings),
                    auth="failed",
                    reason="not_verified",
                )
            )
        session = session_store.create_session(flow, token)
        redirect_values = {"auth": "verified"}
        if flow.client_mode == "mobile":
            redirect_values["ticket"] = session_store.issue_mobile_ticket(session.session_id)
        response = RedirectResponse(
            _with_query(_flow_callback_url(flow.client_mode, settings), **redirect_values)
        )
        response.set_cookie(
            settings.cookie_name,
            session.session_id,
            max_age=settings.session_ttl_s,
            httponly=True,
            secure=settings.cookie_secure,
            samesite="lax",
            path="/",
        )
        return response

    @app.post("/api/v1/auth/mobile/exchange", response_model=MobileSessionResponse)
    async def exchange_mobile_ticket(payload: MobileAuthExchangeRequest) -> MobileSessionResponse:
        session = session_store.consume_mobile_ticket(payload.ticket)
        if session is None:
            raise HTTPException(status_code=401, detail="invalid or expired mobile auth ticket")
        return MobileSessionResponse(
            **_session_response(session).model_dump(),
            sessionToken=session.session_id,
        )

    @app.get("/api/v1/session", response_model=SessionResponse)
    async def get_session(request: Request) -> SessionResponse:
        session = _require_session(request, session_store, settings)
        return _session_response(session)

    @app.delete("/api/v1/session", status_code=204)
    async def logout(request: Request, response: Response) -> Response:
        session_id = _request_session_id(request, settings)
        session_store.delete_session(session_id)
        response.delete_cookie(settings.cookie_name, path="/")
        response.status_code = 204
        return response

    @app.post("/api/v1/qod/sessions", status_code=201)
    async def create_qod(payload: QodCreateRequest, request: Request) -> dict[str, Any]:
        session = _require_session(request, session_store, settings)
        qod = await gateway.create_qod_session(
            token=session.token,
            duration=payload.duration,
            correlation_id=session.correlation_id,
        )
        session_store.set_qod(session.session_id, qod)
        return qod

    @app.get("/api/v1/stream")
    async def stream_info(request: Request) -> dict[str, Any]:
        session = _require_session(request, session_store, settings)
        qos_status = str((session.qod or {}).get("qosStatus") or "")
        return {
            "masterUrl": settings.hls_master_url,
            "qodActive": qos_status in {"REQUESTED", "AVAILABLE"},
            "qosStatus": qos_status or None,
            "flowId": session.flow_id,
            "correlationId": session.correlation_id,
        }

    @app.post("/api/v1/videos", response_model=RunResponse, status_code=202)
    async def upload_video(
        request: Request,
        file: UploadFile = File(...),
    ) -> RunResponse:
        session = _require_session(request, session_store, settings)
        if file.content_type not in {"video/mp4", "application/octet-stream"}:
            raise HTTPException(status_code=415, detail="only MP4 uploads are accepted")
        record = run_manager.create_run()
        try:
            size = await _save_upload(file, record.input_path, max_bytes=settings.max_upload_bytes)
            _validate_mp4_file(record.input_path)
        except Exception:
            run_manager.store.delete(record.run_id)
            raise
        if size == 0:
            run_manager.store.delete(record.run_id)
            raise HTTPException(status_code=400, detail="uploaded MP4 is empty")
        session_store.add_trace(
            session.session_id,
            "video_uploaded",
            runId=record.run_id,
            bytes=size,
        )
        run_manager.start(record)
        return _run_response(record)

    @app.get("/api/v1/runs/{run_id}", response_model=RunResponse)
    async def run_status(run_id: str, request: Request) -> RunResponse:
        _require_session(request, session_store, settings)
        record = _require_run(run_manager, run_id)
        return _run_response(record)

    @app.get("/api/v1/runs/{run_id}/results")
    async def run_results(run_id: str, request: Request) -> dict[str, Any]:
        _require_session(request, session_store, settings)
        record = _require_run(run_manager, run_id)
        if record.status == "FAILED":
            raise HTTPException(status_code=409, detail=record.error or "inference failed")
        if record.status != "DONE" or record.result is None:
            raise HTTPException(status_code=202, detail="inference is still processing")
        return record.result

    @app.get("/api/v1/trace")
    async def trace(request: Request) -> dict[str, Any]:
        session = _require_session(request, session_store, settings)
        return {
            "flowId": session.flow_id,
            "correlationId": session.correlation_id,
            "items": list(session.trace),
        }

    return app


def _require_session(
    request: Request,
    store: SessionStore,
    settings: BackendSettings,
) -> UserSession:
    session = store.get_session(_request_session_id(request, settings))
    if session is None or not session.verified:
        raise HTTPException(status_code=401, detail="verified session required")
    return session


def _request_session_id(request: Request, settings: BackendSettings) -> str | None:
    authorization = request.headers.get("authorization", "").strip()
    scheme, _, value = authorization.partition(" ")
    if scheme.casefold() == "bearer" and value.strip():
        return value.strip()
    return request.cookies.get(settings.cookie_name)


def _require_run(manager: RunManager, run_id: str) -> RunRecord:
    record = manager.store.get(run_id)
    if record is None:
        raise HTTPException(status_code=404, detail="run not found")
    return record


def _session_response(session: UserSession) -> SessionResponse:
    return SessionResponse(
        authenticated=True,
        verified=session.verified,
        phoneNumber=session.phone_number,
        flowId=session.flow_id,
        correlationId=session.correlation_id,
        tokenExpired=session.token.is_expired(),
        qod=session.qod,
    )


def _run_response(record: RunRecord) -> RunResponse:
    return RunResponse(
        runId=record.run_id,
        status=record.status,  # type: ignore[arg-type]
        createdAt=record.created_at,
        startedAt=record.started_at,
        completedAt=record.completed_at,
        error=record.error,
        resultsUrl=(
            f"/api/v1/runs/{record.run_id}/results" if record.status == "DONE" else None
        ),
    )


async def _save_upload(file: UploadFile, destination: Path, *, max_bytes: int) -> int:
    total = 0
    with destination.open("wb") as handle:
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise HTTPException(status_code=413, detail="uploaded MP4 exceeds size limit")
            handle.write(chunk)
    await file.close()
    return total


def _with_query(url: str, **values: str) -> str:
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query.update(values)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def _flow_callback_url(client_mode: str, settings: BackendSettings) -> str:
    return settings.mobile_callback_url if client_mode == "mobile" else settings.frontend_url


def _validate_mp4_file(path: Path) -> None:
    try:
        with path.open("rb") as handle:
            header = handle.read(64)
    except OSError as exc:
        raise HTTPException(status_code=400, detail="uploaded MP4 cannot be read") from exc
    if len(header) < 12 or b"ftyp" not in header[4:32]:
        raise HTTPException(status_code=400, detail="uploaded file is not a valid MP4 container")


def _gateway_http_status(exc: OpenGatewayError) -> int:
    if exc.code == "reauth_required" or exc.status_code == 401:
        return 401
    if exc.status_code in {400, 403, 404, 409, 422, 429, 503, 504}:
        return int(exc.status_code)
    return 502
