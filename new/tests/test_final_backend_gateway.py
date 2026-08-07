from __future__ import annotations

import asyncio
import base64
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from final_backend.gateway import OPEN_GATEWAY_SCOPES, OpenGatewayClient, OpenGatewayError
from final_backend.sessions import TokenBundle
from final_backend.settings import BackendSettings


def _settings(tmp_path) -> BackendSettings:
    return BackendSettings(
        open_gateway_base_url="https://gateway.example.test",
        open_gateway_client_id="client-id",
        open_gateway_client_secret="client-secret",
        open_gateway_callback_url="http://vm.example.test/api/v1/auth/callback",
        frontend_url="http://vm.example.test/",
        data_root=tmp_path,
    )


def test_authorization_url_contains_required_oauth_fields_and_scopes(tmp_path) -> None:
    client = OpenGatewayClient(_settings(tmp_path))

    url = client.authorization_url(state="csrf-state")
    query = parse_qs(urlsplit(url).query)

    assert urlsplit(url).path == "/oauth2/authorize"
    assert query == {
        "response_type": ["code"],
        "client_id": ["client-id"],
        "redirect_uri": ["http://vm.example.test/api/v1/auth/callback"],
        "state": ["csrf-state"],
        "scope": [" ".join(OPEN_GATEWAY_SCOPES)],
    }


@pytest.mark.parametrize(
    ("status_code", "expected_reachable", "expected_ready"),
    [
        (302, True, True),
        (404, True, False),
        (503, False, False),
    ],
)
def test_readiness_distinguishes_reachability_from_a_valid_authorization_endpoint(
    tmp_path,
    status_code: int,
    expected_reachable: bool,
    expected_ready: bool,
) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code)

    async def probe() -> dict[str, object]:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as http_client:
            gateway = OpenGatewayClient(_settings(tmp_path), client=http_client)
            return await gateway.readiness()

    readiness = asyncio.run(probe())

    assert readiness["configured"] is True
    assert readiness["reachable"] is expected_reachable
    assert readiness["ready"] is expected_ready
    assert readiness["httpStatus"] == status_code


def test_exchange_verify_and_qod_requests_match_open_gateway_contract(tmp_path) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/oauth2/token":
            return httpx.Response(
                200,
                json={
                    "access_token": "access-token",
                    "id_token": "id-token",
                    "token_type": "Bearer",
                    "expires_in": 300,
                },
            )
        if request.url.path == "/number-verification/v1/verify":
            return httpx.Response(200, json={"devicePhoneNumberVerified": True})
        if request.url.path == "/quality-on-demand/v1/sessions":
            return httpx.Response(
                201,
                json={"sessionId": "qod-1", "qosStatus": "REQUESTED"},
            )
        return httpx.Response(404)

    async def run_requests() -> tuple[bool, dict[str, object]]:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as http_client:
            gateway = OpenGatewayClient(_settings(tmp_path), client=http_client)
            token = await gateway.exchange_code("authorization-code")
            verified = await gateway.verify_number(
                token=token,
                phone_number="+905551112233",
                correlation_id="correlation-id",
            )
            qod = await gateway.create_qod_session(
                token=token,
                duration=300,
                correlation_id="correlation-id",
            )
        return verified, qod

    verified, qod = asyncio.run(run_requests())

    assert verified is True
    assert qod == {
        "sessionId": "qod-1",
        "qosStatus": "REQUESTED",
        "providerHttpStatus": 201,
        "duration": 300,
        "qosProfile": "teknofest2026",
    }

    token_request, verify_request, qod_request = requests
    expected_basic = base64.b64encode(b"client-id:client-secret").decode("ascii")
    assert token_request.headers["authorization"] == f"Basic {expected_basic}"
    assert parse_qs(token_request.content.decode("ascii")) == {
        "grant_type": ["authorization_code"],
        "code": ["authorization-code"],
        "redirect_uri": ["http://vm.example.test/api/v1/auth/callback"],
    }
    assert verify_request.headers["authorization"] == "Bearer access-token"
    assert verify_request.headers["x-correlator"] == "correlation-id"
    assert verify_request.read().decode("utf-8") == '{"phoneNumber":"+905551112233"}'
    assert qod_request.headers["authorization"] == "Bearer access-token"
    assert qod_request.headers["x-correlator"] == "correlation-id"
    assert qod_request.read().decode("utf-8") == (
        '{"duration":300,"applicationServer":{"ipv4Address":"0.0.0.0/0"},'
        '"qosProfile":"teknofest2026"}'
    )


def test_expired_token_fails_before_open_gateway_request(tmp_path) -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(500)

    async def attempt_request() -> None:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as http_client:
            gateway = OpenGatewayClient(_settings(tmp_path), client=http_client)
            token = TokenBundle(access_token="expired", expires_at=time.time() - 1)
            await gateway.verify_number(
                token=token,
                phone_number="+905551112233",
                correlation_id="correlation-id",
            )

    with pytest.raises(OpenGatewayError, match="expired") as caught:
        asyncio.run(attempt_request())

    assert caught.value.code == "reauth_required"
    assert calls == 0
