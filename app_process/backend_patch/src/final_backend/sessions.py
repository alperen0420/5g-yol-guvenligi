"""Short-lived OAuth flow and user-session state for the live demo."""

from __future__ import annotations

import secrets
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class AuthFlow:
    state: str
    phone_number: str
    flow_id: str
    correlation_id: str
    created_at: float
    client_mode: str = "browser"


@dataclass(frozen=True, slots=True)
class MobileTicket:
    ticket: str = field(repr=False)
    session_id: str = field(repr=False)
    created_at: float


@dataclass(frozen=True, slots=True)
class TokenBundle:
    access_token: str = field(repr=False)
    id_token: str = field(default="", repr=False)
    token_type: str = "Bearer"
    expires_at: float = 0.0

    def is_expired(self, *, now: float | None = None, leeway_s: int = 15) -> bool:
        current = time.time() if now is None else now
        return current + leeway_s >= self.expires_at


@dataclass(slots=True)
class UserSession:
    session_id: str
    phone_number: str
    flow_id: str
    correlation_id: str
    token: TokenBundle = field(repr=False)
    created_at: float
    verified: bool = True
    qod: dict[str, Any] | None = None
    trace: list[dict[str, Any]] = field(default_factory=list)


class SessionStore:
    def __init__(self, *, auth_state_ttl_s: int = 600, session_ttl_s: int = 3600) -> None:
        self.auth_state_ttl_s = max(60, int(auth_state_ttl_s))
        self.session_ttl_s = max(300, int(session_ttl_s))
        self._flows: dict[str, AuthFlow] = {}
        self._sessions: dict[str, UserSession] = {}
        self._mobile_tickets: dict[str, MobileTicket] = {}
        self._lock = threading.RLock()

    def begin_auth(
        self,
        phone_number: str,
        *,
        client_mode: str = "browser",
        flow_id: str | None = None,
        correlation_id: str | None = None,
    ) -> AuthFlow:
        now = time.time()
        flow = AuthFlow(
            state=secrets.token_urlsafe(32),
            phone_number=phone_number,
            flow_id=flow_id or str(uuid.uuid4()),
            correlation_id=correlation_id or str(uuid.uuid4()),
            created_at=now,
            client_mode=client_mode,
        )
        with self._lock:
            self._prune(now)
            self._flows[flow.state] = flow
        return flow

    def consume_auth(self, state: str) -> AuthFlow | None:
        now = time.time()
        with self._lock:
            self._prune(now)
            flow = self._flows.pop(state, None)
        if flow is None or now - flow.created_at > self.auth_state_ttl_s:
            return None
        return flow

    def create_session(self, flow: AuthFlow, token: TokenBundle) -> UserSession:
        session = UserSession(
            session_id=secrets.token_urlsafe(32),
            phone_number=flow.phone_number,
            flow_id=flow.flow_id,
            correlation_id=flow.correlation_id,
            token=token,
            created_at=time.time(),
            trace=[{"event": "number_verification_completed", "at": time.time()}],
        )
        with self._lock:
            self._prune(time.time())
            self._sessions[session.session_id] = session
        return session

    def issue_mobile_ticket(self, session_id: str) -> str:
        now = time.time()
        ticket = MobileTicket(
            ticket=secrets.token_urlsafe(32),
            session_id=session_id,
            created_at=now,
        )
        with self._lock:
            self._prune(now)
            if session_id not in self._sessions:
                raise KeyError("session does not exist")
            self._mobile_tickets[ticket.ticket] = ticket
        return ticket.ticket

    def consume_mobile_ticket(self, value: str) -> UserSession | None:
        now = time.time()
        with self._lock:
            self._prune(now)
            ticket = self._mobile_tickets.pop(value, None)
            if ticket is None or now - ticket.created_at > self.auth_state_ttl_s:
                return None
            return self._sessions.get(ticket.session_id)

    def get_session(self, session_id: str | None) -> UserSession | None:
        if not session_id:
            return None
        now = time.time()
        with self._lock:
            self._prune(now)
            return self._sessions.get(session_id)

    def delete_session(self, session_id: str | None) -> None:
        if not session_id:
            return
        with self._lock:
            self._sessions.pop(session_id, None)

    def set_qod(self, session_id: str, qod: dict[str, Any]) -> None:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                return
            session.qod = dict(qod)
            session.trace.append(
                {
                    "event": "qod_session_created",
                    "at": time.time(),
                    "qosStatus": qod.get("qosStatus"),
                    "sessionId": qod.get("sessionId"),
                }
            )

    def clear_qod(self, session_id: str, session_id_hint: str | None = None) -> bool:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None or session.qod is None:
                return False
            current_id = str(session.qod.get("sessionId") or "")
            if session_id_hint and current_id and session_id_hint != current_id:
                return False
            session.qod = None
            session.trace.append(
                {
                    "event": "qod_session_cleared",
                    "at": time.time(),
                    "sessionId": current_id or session_id_hint,
                }
            )
            return True

    def add_trace(self, session_id: str, event: str, **details: Any) -> None:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                return
            session.trace.append({"event": event, "at": time.time(), **details})

    def _prune(self, now: float) -> None:
        self._flows = {
            state: flow
            for state, flow in self._flows.items()
            if now - flow.created_at <= self.auth_state_ttl_s
        }
        self._sessions = {
            session_id: session
            for session_id, session in self._sessions.items()
            if now - session.created_at <= self.session_ttl_s
        }
        self._mobile_tickets = {
            value: ticket
            for value, ticket in self._mobile_tickets.items()
            if now - ticket.created_at <= self.auth_state_ttl_s
            and ticket.session_id in self._sessions
        }
