"""Environment-backed settings for the final-stage backend."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


DEFAULT_HLS_MASTER_URL = (
    "https://teknofest-arge-turkcell.ercdn.net/"
    "hls/4/pZ/faz2/faz2.smil/playlist.m3u8"
)


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().casefold() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    return int(value)


@dataclass(frozen=True, slots=True)
class BackendSettings:
    open_gateway_base_url: str = ""
    open_gateway_client_id: str = ""
    open_gateway_client_secret: str = field(default="", repr=False)
    open_gateway_callback_url: str = ""
    frontend_url: str = "/"
    mobile_callback_url: str = "teknofest5g://auth/callback"
    cookie_name: str = "teknofest_session"
    cookie_secure: bool = False
    allowed_origins: tuple[str, ...] = ()
    data_root: Path = Path("data/final-backend")
    ai_image: str = "teknofest-2026/5g-yol-guvenligi:latest"
    docker_binary: str = "docker"
    inference_timeout_s: int = 600
    max_upload_bytes: int = 2 * 1024 * 1024 * 1024
    auth_state_ttl_s: int = 600
    session_ttl_s: int = 3600
    hls_master_url: str = DEFAULT_HLS_MASTER_URL

    @classmethod
    def from_env(cls) -> "BackendSettings":
        origins = tuple(
            origin.strip()
            for origin in os.getenv("FINAL_ALLOWED_ORIGINS", "").split(",")
            if origin.strip()
        )
        return cls(
            open_gateway_base_url=os.getenv("OPEN_GATEWAY_BASE_URL", "").strip().rstrip("/"),
            open_gateway_client_id=os.getenv("OPEN_GATEWAY_CLIENT_ID", "").strip(),
            open_gateway_client_secret=os.getenv("OPEN_GATEWAY_CLIENT_SECRET", "").strip(),
            open_gateway_callback_url=os.getenv("OPEN_GATEWAY_CALLBACK_URL", "").strip(),
            frontend_url=os.getenv("FINAL_FRONTEND_URL", "/").strip() or "/",
            mobile_callback_url=os.getenv(
                "FINAL_MOBILE_CALLBACK_URL",
                "teknofest5g://auth/callback",
            ).strip()
            or "teknofest5g://auth/callback",
            cookie_name=os.getenv("FINAL_COOKIE_NAME", "teknofest_session").strip()
            or "teknofest_session",
            cookie_secure=_env_bool("FINAL_COOKIE_SECURE", False),
            allowed_origins=origins,
            data_root=Path(os.getenv("FINAL_DATA_ROOT", "data/final-backend")).expanduser(),
            ai_image=os.getenv(
                "FINAL_AI_IMAGE",
                "teknofest-2026/5g-yol-guvenligi:latest",
            ).strip(),
            docker_binary=os.getenv("FINAL_DOCKER_BINARY", "docker").strip() or "docker",
            inference_timeout_s=_env_int("FINAL_INFERENCE_TIMEOUT_S", 600),
            max_upload_bytes=_env_int("FINAL_MAX_UPLOAD_BYTES", 2 * 1024 * 1024 * 1024),
            auth_state_ttl_s=_env_int("FINAL_AUTH_STATE_TTL_S", 600),
            session_ttl_s=_env_int("FINAL_SESSION_TTL_S", 3600),
            hls_master_url=os.getenv("FINAL_HLS_MASTER_URL", DEFAULT_HLS_MASTER_URL).strip(),
        )

    def gateway_missing_fields(self) -> tuple[str, ...]:
        required = {
            "OPEN_GATEWAY_BASE_URL": self.open_gateway_base_url,
            "OPEN_GATEWAY_CLIENT_ID": self.open_gateway_client_id,
            "OPEN_GATEWAY_CLIENT_SECRET": self.open_gateway_client_secret,
            "OPEN_GATEWAY_CALLBACK_URL": self.open_gateway_callback_url,
        }
        return tuple(name for name, value in required.items() if not value)
