"""HTTP request and response models for the final backend."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


E164_RE = re.compile(r"^\+[1-9][0-9]{4,14}$")


class AuthStartRequest(BaseModel):
    phoneNumber: str
    clientMode: Literal["browser", "mobile"] = "browser"

    @field_validator("phoneNumber")
    @classmethod
    def validate_phone_number(cls, value: str) -> str:
        value = value.strip()
        if E164_RE.fullmatch(value) is None:
            raise ValueError("phoneNumber must be in E.164 format")
        return value


class AuthStartResponse(BaseModel):
    authorizationUrl: str
    flowId: str
    correlationId: str


class MobileAuthExchangeRequest(BaseModel):
    ticket: str = Field(min_length=20, max_length=256)


class QodCreateRequest(BaseModel):
    duration: int = Field(ge=1, le=300)


class SessionResponse(BaseModel):
    authenticated: bool
    verified: bool
    devicePhoneNumberVerified: bool
    phoneNumber: str
    flowId: str
    correlationId: str
    tokenExpired: bool
    sessionAccessToken: str
    qod: dict[str, Any] | None = None


class MobileSessionResponse(SessionResponse):
    sessionToken: str


class RunResponse(BaseModel):
    runId: str
    status: Literal["QUEUED", "PROCESSING", "DONE", "FAILED"]
    createdAt: float
    startedAt: float | None = None
    completedAt: float | None = None
    error: str | None = None
    resultsUrl: str | None = None
