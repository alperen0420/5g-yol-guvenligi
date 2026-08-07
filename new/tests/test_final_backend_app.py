from __future__ import annotations

import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from final_backend.app import create_app
from final_backend.inference import RunManager
from final_backend.sessions import TokenBundle
from final_backend.settings import BackendSettings


FAKE_MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2"


class FakeGateway:
    def __init__(self) -> None:
        self.closed = False

    def authorization_url(self, *, state: str) -> str:
        return f"https://gateway.example.test/oauth2/authorize?state={state}"

    async def readiness(self) -> dict[str, object]:
        return {
            "configured": True,
            "reachable": True,
            "ready": True,
            "httpStatus": 302,
            "missingConfiguration": [],
            "error": None,
        }

    async def exchange_code(self, code: str) -> TokenBundle:
        assert code == "valid-code"
        return TokenBundle(access_token="access-token", expires_at=time.time() + 300)

    async def verify_number(
        self,
        *,
        token: TokenBundle,
        phone_number: str,
        correlation_id: str,
    ) -> bool:
        assert token.access_token == "access-token"
        assert phone_number == "+905551112233"
        assert correlation_id
        return True

    async def create_qod_session(
        self,
        *,
        token: TokenBundle,
        duration: int,
        correlation_id: str,
    ) -> dict[str, object]:
        assert token.access_token == "access-token"
        assert duration == 300
        assert correlation_id
        return {
            "sessionId": "qod-1",
            "qosStatus": "REQUESTED",
            "providerHttpStatus": 201,
            "duration": duration,
            "qosProfile": "teknofest2026",
        }

    async def close(self) -> None:
        self.closed = True


def _settings(tmp_path: Path) -> BackendSettings:
    return BackendSettings(
        open_gateway_base_url="https://gateway.example.test",
        open_gateway_client_id="client-id",
        open_gateway_client_secret="client-secret",
        open_gateway_callback_url="http://vm.example.test/api/v1/auth/callback",
        frontend_url="http://vm.example.test/",
        data_root=tmp_path / "final-backend",
        max_upload_bytes=1024,
    )


def test_verified_session_qod_upload_and_result_flow(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    gateway = FakeGateway()

    async def fake_executor(record):
        assert record.input_path.read_bytes() == FAKE_MP4
        return {
            "video_id": "video.mp4",
            "arac_bilgisi": {
                "tip": "suv",
                "plaka": "34TC8532",
                "renk": "siyah",
                "confidence_score": 0.9,
            },
            "tespitler": [],
        }

    manager = RunManager(settings, executor=fake_executor)
    app = create_app(settings, gateway=gateway, run_manager=manager)

    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["ready"] is True
        assert health.json()["backendReachable"] is True
        assert health.json()["gatewayReady"] is True

        unauthorized = client.get("/api/v1/session")
        assert unauthorized.status_code == 401

        start = client.post(
            "/api/v1/auth/start",
            json={"phoneNumber": "+905551112233"},
        )
        assert start.status_code == 200
        flow = start.json()
        state = flow["authorizationUrl"].split("state=", 1)[1]

        callback = client.get(
            "/api/v1/auth/callback",
            params={"code": "valid-code", "state": state},
            follow_redirects=False,
        )
        assert callback.status_code == 307
        assert callback.headers["location"] == "http://vm.example.test/?auth=verified"

        session = client.get("/api/v1/session")
        assert session.status_code == 200
        assert session.json()["verified"] is True
        assert session.json()["phoneNumber"] == "+905551112233"

        invalid_qod = client.post("/api/v1/qod/sessions", json={"duration": 180})
        assert invalid_qod.status_code == 422

        qod = client.post("/api/v1/qod/sessions", json={"duration": 300})
        assert qod.status_code == 201
        assert qod.json()["qosStatus"] == "REQUESTED"
        assert qod.json()["providerHttpStatus"] == 201
        assert qod.json()["duration"] == 300

        stream = client.get("/api/v1/stream")
        assert stream.status_code == 200
        assert stream.json()["qodActive"] is True

        upload = client.post(
            "/api/v1/videos",
            files={"file": ("recording.mp4", FAKE_MP4, "video/mp4")},
        )
        assert upload.status_code == 202
        run_id = upload.json()["runId"]

        final = None
        for _ in range(100):
            status = client.get(f"/api/v1/runs/{run_id}")
            assert status.status_code == 200
            if status.json()["status"] in {"DONE", "FAILED"}:
                final = status.json()
                break
            time.sleep(0.01)
        assert final is not None
        assert final["status"] == "DONE"

        results = client.get(f"/api/v1/runs/{run_id}/results")
        assert results.status_code == 200
        assert results.json()["arac_bilgisi"]["plaka"] == "34TC8532"

        trace = client.get("/api/v1/trace")
        assert [item["event"] for item in trace.json()["items"]] == [
            "number_verification_completed",
            "qod_session_created",
            "video_uploaded",
        ]

        logout = client.delete("/api/v1/session")
        assert logout.status_code == 204
        assert client.get("/api/v1/session").status_code == 401

    assert gateway.closed is True


def test_health_reports_live_gateway_degradation_and_no_global_latest_route(
    tmp_path: Path,
) -> None:
    class DegradedGateway(FakeGateway):
        async def readiness(self) -> dict[str, object]:
            return {
                "configured": True,
                "reachable": False,
                "ready": False,
                "httpStatus": None,
                "missingConfiguration": [],
                "error": "ConnectTimeout",
            }

    settings = _settings(tmp_path)
    manager = RunManager(settings, executor=lambda _record: None)  # type: ignore[arg-type]
    app = create_app(settings, gateway=DegradedGateway(), run_manager=manager)

    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json() == {
            "status": "degraded",
            "ready": False,
            "backendReachable": True,
            "gatewayConfigured": True,
            "gatewayReachable": False,
            "gatewayReady": False,
            "gatewayHttpStatus": None,
            "gatewayMissingConfiguration": [],
            "gatewayError": "ConnectTimeout",
            "aiImage": settings.ai_image,
        }
        assert "/api/v1/runs/latest" not in app.openapi()["paths"]


def test_upload_rejects_wrong_media_type_and_oversized_file(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    gateway = FakeGateway()
    manager = RunManager(settings, executor=lambda _record: None)  # type: ignore[arg-type]
    app = create_app(settings, gateway=gateway, run_manager=manager)

    with TestClient(app) as client:
        start = client.post(
            "/api/v1/auth/start",
            json={"phoneNumber": "+905551112233"},
        ).json()
        state = start["authorizationUrl"].split("state=", 1)[1]
        client.get(
            "/api/v1/auth/callback",
            params={"code": "valid-code", "state": state},
            follow_redirects=False,
        )

        wrong_type = client.post(
            "/api/v1/videos",
            files={"file": ("video.txt", b"data", "text/plain")},
        )
        assert wrong_type.status_code == 415

        oversized = client.post(
            "/api/v1/videos",
            files={"file": ("video.mp4", b"x" * 1025, "video/mp4")},
        )
        assert oversized.status_code == 413
        assert not list((settings.data_root / "runs").glob("*/input/video.mp4"))

        invalid_mp4 = client.post(
            "/api/v1/videos",
            files={"file": ("video.mp4", b"not-an-mp4", "video/mp4")},
        )
        assert invalid_mp4.status_code == 400
        assert not list((settings.data_root / "runs").glob("*/input/video.mp4"))


def test_mobile_auth_ticket_is_single_use_and_bearer_session_is_accepted(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    gateway = FakeGateway()
    manager = RunManager(settings, executor=lambda _record: None)  # type: ignore[arg-type]
    app = create_app(settings, gateway=gateway, run_manager=manager)

    with TestClient(app) as client:
        start = client.post(
            "/api/v1/auth/start",
            json={"phoneNumber": "+905551112233", "clientMode": "mobile"},
        )
        state = start.json()["authorizationUrl"].split("state=", 1)[1]
        callback = client.get(
            "/api/v1/auth/callback",
            params={"code": "valid-code", "state": state},
            follow_redirects=False,
        )

        location = urlsplit(callback.headers["location"])
        assert (location.scheme, location.netloc, location.path) == (
            "teknofest5g",
            "auth",
            "/callback",
        )
        ticket = parse_qs(location.query)["ticket"][0]
        exchange = client.post("/api/v1/auth/mobile/exchange", json={"ticket": ticket})
        assert exchange.status_code == 200
        token = exchange.json()["sessionToken"]

        repeated = client.post("/api/v1/auth/mobile/exchange", json={"ticket": ticket})
        assert repeated.status_code == 401
        bearer_session = client.get(
            "/api/v1/session",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert bearer_session.status_code == 200
        assert bearer_session.json()["phoneNumber"] == "+905551112233"
