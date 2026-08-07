from __future__ import annotations

import hashlib
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from final_backend.app import create_app
from final_backend.inference import RunManager
from final_backend.sessions import TokenBundle
from final_backend.settings import BackendSettings


FAKE_MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2"
TEST_DIGEST = "sha256:" + "d" * 64


class FakeGateway:
    def __init__(self) -> None:
        self.closed = False

    def authorization_url(self, *, state: str, prompt: str | None = None) -> str:
        suffix = "&prompt=none" if prompt == "none" else ""
        return f"https://gateway.example.test/oauth2/authorize?state={state}{suffix}"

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
        return {"sessionId": "qod-1", "qosStatus": "REQUESTED"}

    async def close(self) -> None:
        self.closed = True


def _settings(tmp_path: Path) -> BackendSettings:
    return BackendSettings(
        open_gateway_base_url="https://gateway.example.test",
        open_gateway_client_id="client-id",
        open_gateway_client_secret="client-secret",
        open_gateway_callback_url="http://vm.example.test/api/v1/auth/callback",
        frontend_url="http://vm.example.test/",
        ai_image=f"teknofest-2026/5g-yol-guvenligi@{TEST_DIGEST}",
        data_root=tmp_path / "final-backend",
        max_upload_bytes=1024,
    )


def _verified_manager(settings: BackendSettings, executor) -> RunManager:
    manager = RunManager(settings, executor=executor)

    async def image_identity():
        return {
            "imageReference": settings.ai_image,
            "imageDigest": TEST_DIGEST,
            "digestPinned": True,
            "digestVerified": True,
            "runtimeDigests": [TEST_DIGEST],
        }

    manager.image_identity = image_identity  # type: ignore[method-assign]
    return manager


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

    manager = _verified_manager(settings, fake_executor)
    app = create_app(settings, gateway=gateway, run_manager=manager)

    with TestClient(app) as client:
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
        assert callback.status_code == 302
        assert callback.headers["location"] == "http://vm.example.test/?auth=verified"

        session = client.get("/api/v1/session")
        assert session.status_code == 200
        assert session.json()["verified"] is True
        assert session.json()["devicePhoneNumberVerified"] is True
        assert session.json()["sessionAccessToken"]
        assert session.json()["phoneNumber"] == "+905551112233"

        qod = client.post("/api/v1/qod/sessions", json={"duration": 300})
        assert qod.status_code == 200
        assert qod.json()["qosStatus"] == "REQUESTED"
        assert qod.json()["providerHttpStatus"] == 201
        assert qod.json()["duration"] == 300
        assert qod.json()["qosProfile"] == "teknofest2026"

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


def test_upload_rejects_wrong_media_type_and_oversized_file(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    gateway = FakeGateway()
    manager = _verified_manager(settings, executor=lambda _record: None)  # type: ignore[arg-type]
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
    manager = _verified_manager(settings, executor=lambda _record: None)  # type: ignore[arg-type]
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
            "trafikyz",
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


def test_feature_app_compatibility_contract_and_idempotent_upload(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    gateway = FakeGateway()

    async def fake_executor(_record):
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

    manager = _verified_manager(settings, fake_executor)
    app = create_app(settings, gateway=gateway, run_manager=manager)
    video_sha = hashlib.sha256(FAKE_MP4).hexdigest()

    with TestClient(app) as client:
        start = client.post(
            "/api/auth/number-verification",
            data={
                "phoneNumber": "+905551112233",
                "flowId": "flow_compat_test",
                "correlationId": "corr_compat_test",
                "returnUrl": "trafikyz://auth/callback",
                "prompt": "none",
            },
            follow_redirects=False,
        )
        assert start.status_code == 302
        assert "prompt=none" in start.headers["location"]
        state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
        callback = client.get(
            "/api/auth/callback",
            params={"code": "valid-code", "state": state},
            follow_redirects=False,
        )
        assert callback.status_code == 302
        assert callback.headers["location"].startswith("trafikyz://auth/callback?auth=verified")

        session = client.get("/api/session")
        token = session.json()["sessionAccessToken"]
        headers = {
            "Authorization": f"Bearer {token}",
            "Idempotency-Key": f"upload:flow_compat_test:{video_sha}",
        }
        qod = client.post("/api/qod/sessions", json={"duration": 300}, headers=headers)
        assert qod.status_code == 200
        assert qod.json() == {
            "sessionId": "qod-1",
            "qosStatus": "REQUESTED",
            "providerHttpStatus": 201,
            "duration": 300,
            "qosProfile": "teknofest2026",
        }

        build_info = client.get("/api/build-info", headers=headers)
        assert build_info.status_code == 200
        assert build_info.json()["digestVerified"] is True
        assert build_info.json()["imageDigest"] == TEST_DIGEST

        request = {
            "files": {"video": ("video.mp4", FAKE_MP4, "video/mp4")},
            "data": {
                "sha256": video_sha,
                "durationSeconds": "113.92",
                "flowId": "flow_compat_test",
                "correlationId": "corr_compat_test",
            },
            "headers": headers,
        }
        first = client.post("/api/uploads", **request)
        second = client.post("/api/v1/uploads", **request)
        assert first.status_code == second.status_code == 202
        assert first.json() == second.json()
        assert first.json()["accepted"] is True
        assert first.json()["status"] == "PROCESSING"
        job_id = first.json()["jobId"]
        assert len(list((settings.data_root / "runs").glob("*/run.json"))) == 1

        status = client.get(f"/api/ai/jobs/{job_id}", headers=headers)
        assert status.status_code == 200
        assert status.json()["jobId"] == job_id
