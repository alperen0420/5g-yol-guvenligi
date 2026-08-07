"""Turkcell Open Gateway Authorization Code, NV and QoD client."""

from __future__ import annotations

import time
from typing import Any
from urllib.parse import urlencode

import httpx

from final_backend.sessions import TokenBundle
from final_backend.settings import BackendSettings


OPEN_GATEWAY_SCOPES = (
    "openid",
    "dpv:RequestedServiceProvision#quality-on-demand:sessions:create",
    "dpv:FraudPreventionAndDetection#number-verification:verify",
)


class OpenGatewayError(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None, code: str | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code


class OpenGatewayClient:
    def __init__(
        self,
        settings: BackendSettings,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings
        self._client = client or httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=10.0))
        self._owns_client = client is None

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    def authorization_url(self, *, state: str) -> str:
        self._require_config()
        query = urlencode(
            {
                "response_type": "code",
                "client_id": self.settings.open_gateway_client_id,
                "redirect_uri": self.settings.open_gateway_callback_url,
                "state": state,
                "scope": " ".join(OPEN_GATEWAY_SCOPES),
            }
        )
        return f"{self.settings.open_gateway_base_url}/oauth2/authorize?{query}"

    async def readiness(self) -> dict[str, Any]:
        missing = self.settings.gateway_missing_fields()
        if missing:
            return {
                "configured": False,
                "reachable": False,
                "ready": False,
                "httpStatus": None,
                "missingConfiguration": list(missing),
                "error": "Open Gateway configuration is incomplete",
            }
        try:
            response = await self._client.get(
                self.authorization_url(state="health-check"),
                headers={"Accept": "text/html,application/json"},
                follow_redirects=False,
            )
        except httpx.HTTPError as exc:
            return {
                "configured": True,
                "reachable": False,
                "ready": False,
                "httpStatus": None,
                "missingConfiguration": [],
                "error": type(exc).__name__,
            }
        reachable = response.status_code < 500
        ready = 200 <= response.status_code < 400
        return {
            "configured": True,
            "reachable": reachable,
            "ready": ready,
            "httpStatus": response.status_code,
            "missingConfiguration": [],
            "error": None if ready else f"HTTP {response.status_code}",
        }

    async def exchange_code(self, code: str) -> TokenBundle:
        self._require_config()
        response = await self._client.post(
            f"{self.settings.open_gateway_base_url}/oauth2/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.settings.open_gateway_callback_url,
            },
            auth=httpx.BasicAuth(
                self.settings.open_gateway_client_id,
                self.settings.open_gateway_client_secret,
            ),
            headers={"Accept": "application/json"},
        )
        payload = self._response_json(response, expected_status=200)
        access_token = str(payload.get("access_token") or "")
        if not access_token:
            raise OpenGatewayError("Open Gateway token response has no access_token")
        expires_in = int(payload.get("expires_in") or 300)
        return TokenBundle(
            access_token=access_token,
            id_token=str(payload.get("id_token") or ""),
            token_type=str(payload.get("token_type") or "Bearer"),
            expires_at=time.time() + max(1, expires_in),
        )

    async def verify_number(
        self,
        *,
        token: TokenBundle,
        phone_number: str,
        correlation_id: str,
    ) -> bool:
        self._require_config()
        response = await self._client.post(
            f"{self.settings.open_gateway_base_url}/number-verification/v1/verify",
            json={"phoneNumber": phone_number},
            headers=self._bearer_headers(token, correlation_id=correlation_id),
        )
        payload = self._response_json(response, expected_status=200)
        verified = payload.get("devicePhoneNumberVerified")
        if not isinstance(verified, bool):
            raise OpenGatewayError("Number Verification response has no boolean verification result")
        return verified

    async def create_qod_session(
        self,
        *,
        token: TokenBundle,
        duration: int,
        correlation_id: str,
    ) -> dict[str, Any]:
        self._require_config()
        response = await self._client.post(
            f"{self.settings.open_gateway_base_url}/quality-on-demand/v1/sessions",
            json={
                "duration": int(duration),
                "applicationServer": {"ipv4Address": "0.0.0.0/0"},
                "qosProfile": "teknofest2026",
            },
            headers=self._bearer_headers(token, correlation_id=correlation_id),
        )
        payload = self._response_json(response, expected_status=201)
        session_id = str(payload.get("sessionId") or "")
        qos_status = str(payload.get("qosStatus") or "").upper()
        if not session_id or qos_status not in {"REQUESTED", "AVAILABLE"}:
            raise OpenGatewayError("Open Gateway returned an invalid QoD session")
        return {
            **payload,
            "sessionId": session_id,
            "qosStatus": qos_status,
            "providerHttpStatus": 201,
            "duration": int(duration),
            "qosProfile": "teknofest2026",
        }

    def _require_config(self) -> None:
        missing = self.settings.gateway_missing_fields()
        if missing:
            raise OpenGatewayError(
                "Open Gateway configuration is incomplete: " + ", ".join(missing)
            )

    @staticmethod
    def _bearer_headers(token: TokenBundle, *, correlation_id: str) -> dict[str, str]:
        if token.is_expired():
            raise OpenGatewayError("Open Gateway access token expired", status_code=401, code="reauth_required")
        return {
            "Authorization": f"Bearer {token.access_token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
            "x-correlator": correlation_id,
        }

    @staticmethod
    def _response_json(response: httpx.Response, *, expected_status: int) -> dict[str, Any]:
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        if response.status_code != expected_status:
            code = str(payload.get("code") or "upstream_error")
            message = str(payload.get("message") or f"Open Gateway returned HTTP {response.status_code}")
            raise OpenGatewayError(message, status_code=response.status_code, code=code)
        if not isinstance(payload, dict):
            raise OpenGatewayError("Open Gateway returned a non-object JSON response")
        return payload
