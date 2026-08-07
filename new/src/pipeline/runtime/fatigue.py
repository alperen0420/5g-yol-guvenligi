"""Helpers for face-fatigue benchmark metrics."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass


GREEN = "green"
YELLOW = "yellow"
RED = "red"


@dataclass(slots=True)
class FatigueFrameMetrics:
    face_present: bool
    eye_closed_left: float
    eye_closed_right: float
    eye_closed_mean: float
    is_closed: bool
    perclos_5s: float
    long_eye_closure_ms: int
    severity: str
    mouth_open_score: float = 0.0
    is_yawning: bool = False


@dataclass(slots=True)
class FatigueTemporalState:
    closed_history: deque[bool]
    closed_streak_frames: int = 0


def build_fatigue_state(window_frames: int) -> FatigueTemporalState:
    return FatigueTemporalState(closed_history=deque(maxlen=max(1, window_frames)))


def fatigue_severity(
    *,
    perclos_5s: float,
    long_eye_closure_ms: int,
    yellow_perclos_threshold: float,
    red_perclos_threshold: float,
    yellow_closure_ms: int,
    red_closure_ms: int,
    perclos_sample_count: int = 1,
    min_perclos_samples: int = 1,
) -> str:
    perclos_ready = perclos_sample_count >= max(1, min_perclos_samples)
    if long_eye_closure_ms >= red_closure_ms:
        return RED
    if perclos_ready and perclos_5s >= red_perclos_threshold:
        return RED
    if long_eye_closure_ms >= yellow_closure_ms:
        return YELLOW
    if perclos_ready and perclos_5s >= yellow_perclos_threshold:
        return YELLOW
    return GREEN


def update_fatigue_metrics(
    state: FatigueTemporalState,
    *,
    face_present: bool,
    eye_closed_left: float,
    eye_closed_right: float,
    eye_closed_threshold: float,
    frame_step_ms: int,
    yellow_perclos_threshold: float,
    red_perclos_threshold: float,
    yellow_closure_ms: int,
    red_closure_ms: int,
    min_perclos_samples: int = 1,
    mouth_open_score: float = 0.0,
    yawning_mouth_open_threshold: float = 0.30,
) -> FatigueFrameMetrics:
    eye_closed_mean = (eye_closed_left + eye_closed_right) / 2.0 if face_present else 0.0
    is_closed = face_present and eye_closed_mean >= eye_closed_threshold
    mouth_open_score = max(0.0, float(mouth_open_score)) if face_present else 0.0
    is_yawning = face_present and mouth_open_score >= yawning_mouth_open_threshold
    if not face_present:
        state.closed_history.clear()
        state.closed_streak_frames = 0
        return FatigueFrameMetrics(
            face_present=False,
            eye_closed_left=0.0,
            eye_closed_right=0.0,
            eye_closed_mean=0.0,
            is_closed=False,
            perclos_5s=0.0,
            long_eye_closure_ms=0,
            severity=GREEN,
            mouth_open_score=0.0,
            is_yawning=False,
        )
    state.closed_history.append(is_closed)
    if is_closed:
        state.closed_streak_frames += 1
    else:
        state.closed_streak_frames = 0
    perclos_5s = sum(1 for item in state.closed_history if item) / max(1, len(state.closed_history))
    long_eye_closure_ms = state.closed_streak_frames * frame_step_ms
    severity = fatigue_severity(
        perclos_5s=perclos_5s,
        long_eye_closure_ms=long_eye_closure_ms,
        yellow_perclos_threshold=yellow_perclos_threshold,
        red_perclos_threshold=red_perclos_threshold,
        yellow_closure_ms=yellow_closure_ms,
        red_closure_ms=red_closure_ms,
        perclos_sample_count=len(state.closed_history),
        min_perclos_samples=min_perclos_samples,
    )
    return FatigueFrameMetrics(
        face_present=True,
        eye_closed_left=eye_closed_left,
        eye_closed_right=eye_closed_right,
        eye_closed_mean=eye_closed_mean,
        is_closed=is_closed,
        perclos_5s=perclos_5s,
        long_eye_closure_ms=long_eye_closure_ms,
        severity=severity,
        mouth_open_score=mouth_open_score,
        is_yawning=is_yawning,
    )
