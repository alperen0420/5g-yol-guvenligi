"""FastAPI application for the TEKNOFEST final live-demo backend."""

from __future__ import annotations

import asyncio
import hashlib
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import FastAPI, File, Form, Header, HTTPException, Request, Response, UploadFile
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
from final_backend.uploads import UploadIdempotencyStore, UploadReceipt


EXTERNAL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
SHA256_RE = re.compile(r"^[a-fA-F0-9]{64}$")
IDEMPOTENCY_KEY_RE = re.compile(r"^[A-Za-z0-9:._/-]{16,240}$")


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
    upload_receipts = UploadIdempotencyStore(settings.data_root)
    upload_lock = asyncio.Lock()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        await run_manager.close()
        await gateway.close()

    app = FastAPI(
        title="TEKNOFEST Final Backend",
        version="2.0.0",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.sessions = session_store
    app.state.gateway = gateway
    app.state.runs = run_manager
    app.state.upload_receipts = upload_receipts

    if settings.allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.allowed_origins),
            allow_credentials=True,
            allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
            allow_headers=[
                "Authorization",
                "Content-Type",
                "Idempotency-Key",
                "X-Correlation-ID",
                "X-Flow-ID",
                "X-Request-ID",
                "x-correlator",
            ],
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
        image = await run_manager.image_identity()
        return {
            "status": "ok",
            "gatewayConfigured": not bool(settings.gateway_missing_fields()),
            "aiImage": settings.ai_image,
            "imageDigest": image["imageDigest"],
            "digestPinned": image["digestPinned"],
            "digestVerified": image["digestVerified"],
        }

    @app.get("/api/build-info")
    @app.get("/api/v1/build-info")
    async def build_info(request: Request) -> dict[str, Any]:
        _require_session(request, session_store, settings)
        return await run_manager.image_identity()

    @app.post("/api/v1/auth/start", response_model=AuthStartResponse)
    async def start_auth(payload: AuthStartRequest) -> AuthStartResponse:
        flow = session_store.begin_auth(payload.phoneNumber, client_mode=payload.clientMode)
        return AuthStartResponse(
            authorizationUrl=gateway.authorization_url(state=flow.state),
            flowId=flow.flow_id,
            correlationId=flow.correlation_id,
        )

    @app.post("/api/auth/number-verification")
    async def compatibility_auth_start(
        phoneNumber: str = Form(...),
        flowId: str | None = Form(None),
        correlationId: str | None = Form(None),
        returnUrl: str | None = Form(None),
        prompt: str | None = Form(None),
    ) -> Response:
        try:
            payload = AuthStartRequest(phoneNumber=phoneNumber, clientMode="mobile")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="phoneNumber must be in E.164 format") from exc
        if flowId and EXTERNAL_ID_RE.fullmatch(flowId) is None:
            raise HTTPException(status_code=422, detail="invalid flowId")
        if correlationId and EXTERNAL_ID_RE.fullmatch(correlationId) is None:
            raise HTTPException(status_code=422, detail="invalid correlationId")
        if returnUrl and returnUrl.rstrip("/") != settings.mobile_callback_url.rstrip("/"):
            raise HTTPException(status_code=400, detail="mobile callback URL does not match backend configuration")
        normalized_prompt = (prompt or "").strip().lower()
        if normalized_prompt not in {"", "none"}:
            raise HTTPException(status_code=422, detail="prompt must be omitted or none")
        flow = session_store.begin_auth(
            payload.phoneNumber,
            client_mode="mobile",
            flow_id=flowId,
            correlation_id=correlationId,
        )
        return RedirectResponse(
            gateway.authorization_url(state=flow.state, prompt=normalized_prompt or None),
            status_code=302,
        )

    @app.get("/api/auth/callback")
    @app.get("/api/v1/auth/callback")
    async def auth_callback(code: str, state: str) -> Response:
        flow = session_store.consume_auth(state)
        if flow is None:
            return RedirectResponse(
                _with_query(settings.frontend_url, auth="failed", reason="invalid_state"),
                status_code=302,
            )
        try:
            token = await gateway.exchange_code(code)
            verified = await gateway.verify_number(
                token=token,
                phone_number=flow.phone_number,
                correlation_id=flow.correlation_id,
            )
        except OpenGatewayError:
            return RedirectResponse(
                _with_query(_flow_callback_url(flow.client_mode, settings), auth="failed", reason="gateway"),
                status_code=302,
            )
        if not verified:
            return RedirectResponse(
                _with_query(
                    _flow_callback_url(flow.client_mode, settings),
                    auth="failed",
                    reason="not_verified",
                ),
                status_code=302,
            )
        session = session_store.create_session(flow, token)
        redirect_values = {"auth": "verified"}
        if flow.client_mode == "mobile":
            redirect_values["ticket"] = session_store.issue_mobile_ticket(session.session_id)
        response = RedirectResponse(
            _with_query(_flow_callback_url(flow.client_mode, settings), **redirect_values),
            status_code=302,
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

    @app.get("/api/session", response_model=SessionResponse)
    @app.get("/api/v1/session", response_model=SessionResponse)
    async def get_session(request: Request) -> SessionResponse:
        session = _require_session(request, session_store, settings)
        return _session_response(session)

    @app.delete("/api/session", status_code=204)
    @app.delete("/api/v1/session", status_code=204)
    async def logout(request: Request, response: Response) -> Response:
        session_id = _request_session_id(request, settings)
        session_store.delete_session(session_id)
        response.delete_cookie(settings.cookie_name, path="/")
        response.status_code = 204
        return response

    @app.post("/api/session/logout")
    @app.post("/api/v1/session/logout")
    async def compatibility_logout(request: Request, response: Response) -> dict[str, bool]:
        session_store.delete_session(_request_session_id(request, settings))
        response.delete_cookie(settings.cookie_name, path="/")
        return {"loggedOut": True}

    @app.post("/api/qod/sessions")
    @app.post("/api/v1/qod/sessions")
    async def create_qod(payload: QodCreateRequest, request: Request) -> dict[str, Any]:
        session = _require_session(request, session_store, settings)
        provider_qod = await gateway.create_qod_session(
            token=session.token,
            duration=payload.duration,
            correlation_id=session.correlation_id,
        )
        qod = {
            **provider_qod,
            "providerHttpStatus": 201,
            "duration": payload.duration,
            "qosProfile": "teknofest2026",
        }
        session_store.set_qod(session.session_id, qod)
        return qod

    @app.delete("/api/qod/sessions/{qod_session_id}")
    @app.delete("/api/v1/qod/sessions/{qod_session_id}")
    async def delete_qod(qod_session_id: str, request: Request) -> dict[str, Any]:
        session = _require_session(request, session_store, settings)
        deleted = session_store.clear_qod(session.session_id, qod_session_id)
        return {
            "deleted": deleted,
            "sessionId": qod_session_id,
            "providerCleanup": "not-supported-by-competition-openapi",
        }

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
        await _require_verified_image(run_manager)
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

    @app.post("/api/uploads", status_code=202)
    @app.post("/api/v1/uploads", status_code=202)
    async def compatibility_upload(
        request: Request,
        video: UploadFile = File(...),
        sha256: str = Form(...),
        durationSeconds: float = Form(...),
        flowId: str = Form(...),
        correlationId: str = Form(...),
        idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
    ) -> dict[str, Any]:
        session = _require_session(request, session_store, settings)
        await _require_verified_image(run_manager)
        expected_sha256 = sha256.strip().lower()
        if SHA256_RE.fullmatch(expected_sha256) is None:
            raise HTTPException(status_code=422, detail="sha256 must contain 64 hexadecimal characters")
        if not (0 < durationSeconds <= 300):
            raise HTTPException(status_code=422, detail="durationSeconds must be between 0 and 300")
        if flowId != session.flow_id or correlationId != session.correlation_id:
            raise HTTPException(status_code=409, detail="upload flow/correlation identifiers do not match session")
        if not idempotency_key or IDEMPOTENCY_KEY_RE.fullmatch(idempotency_key) is None:
            raise HTTPException(status_code=422, detail="valid Idempotency-Key header is required")
        if video.content_type not in {"video/mp4", "application/octet-stream"}:
            raise HTTPException(status_code=415, detail="only MP4 uploads are accepted")

        fingerprint = hashlib.sha256(
            f"{session.session_id}:{expected_sha256}:{durationSeconds:.3f}:{flowId}:{correlationId}".encode()
        ).hexdigest()
        async with upload_lock:
            try:
                existing = upload_receipts.get(idempotency_key, fingerprint)
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            if existing is not None:
                _require_run(run_manager, existing.run_id)
                await video.close()
                return existing.response()

            record = run_manager.create_run()
            try:
                size, actual_sha256 = await _save_upload_with_sha(
                    video,
                    record.input_path,
                    max_bytes=settings.max_upload_bytes,
                )
                _validate_mp4_file(record.input_path)
                if size == 0:
                    raise HTTPException(status_code=400, detail="uploaded MP4 is empty")
                if actual_sha256 != expected_sha256:
                    raise HTTPException(status_code=422, detail="uploaded MP4 SHA-256 does not match sha256 field")
            except Exception:
                run_manager.store.delete(record.run_id)
                raise

            receipt = UploadReceipt(
                key=idempotency_key,
                fingerprint=fingerprint,
                run_id=record.run_id,
                upload_id=f"upload_{record.run_id}",
            )
            session_store.add_trace(
                session.session_id,
                "video_uploaded",
                runId=record.run_id,
                bytes=size,
                sha256=actual_sha256,
                durationSeconds=durationSeconds,
                idempotencyKey=idempotency_key,
            )
            run_manager.start(record)
            upload_receipts.put(receipt)
            return receipt.response()

    @app.get("/api/v1/runs/latest", response_model=RunResponse)
    async def latest_run(request: Request) -> RunResponse:
        _require_session(request, session_store, settings)
        record = run_manager.store.latest()
        if record is None:
            raise HTTPException(status_code=404, detail="no inference run exists")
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

    @app.get("/api/ai/jobs/{run_id}")
    @app.get("/api/v1/ai/jobs/{run_id}")
    async def compatibility_run_status(run_id: str, request: Request) -> dict[str, Any]:
        _require_session(request, session_store, settings)
        return _compatibility_run_response(_require_run(run_manager, run_id))

    @app.get("/api/ai/jobs/{run_id}/results")
    @app.get("/api/v1/ai/jobs/{run_id}/results")
    async def compatibility_run_results(run_id: str, request: Request) -> dict[str, Any]:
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
        devicePhoneNumberVerified=session.verified,
        phoneNumber=session.phone_number,
        flowId=session.flow_id,
        correlationId=session.correlation_id,
        tokenExpired=session.token.is_expired(),
        sessionAccessToken=session.session_id,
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


def _compatibility_run_response(record: RunRecord) -> dict[str, Any]:
    progress = {
        "QUEUED": 0,
        "PROCESSING": 50,
        "DONE": 100,
        "FAILED": 100,
    }.get(record.status, 0)
    return {
        "jobId": record.run_id,
        "runId": record.run_id,
        "status": record.status,
        "progress": progress,
        "createdAt": record.created_at,
        "startedAt": record.started_at,
        "completedAt": record.completed_at,
        "error": record.error,
        "resultsUrl": f"/api/v1/ai/jobs/{record.run_id}/results" if record.status == "DONE" else None,
    }


async def _require_verified_image(manager: RunManager) -> dict[str, Any]:
    identity = await manager.image_identity()
    if identity.get("digestPinned") is not True:
        raise HTTPException(status_code=503, detail="FINAL_AI_IMAGE must be pinned by sha256 digest")
    if identity.get("digestVerified") is not True:
        raise HTTPException(status_code=503, detail="pinned AI image digest is not available or verified on this VM")
    return identity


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


async def _save_upload_with_sha(
    file: UploadFile,
    destination: Path,
    *,
    max_bytes: int,
) -> tuple[int, str]:
    total = 0
    digest = hashlib.sha256()
    with destination.open("wb") as handle:
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise HTTPException(status_code=413, detail="uploaded MP4 exceeds size limit")
            digest.update(chunk)
            handle.write(chunk)
    await file.close()
    return total, digest.hexdigest()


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
