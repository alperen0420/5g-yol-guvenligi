"""Per-track trajectory and speed estimation on projected ground points."""

from __future__ import annotations

import math
import statistics
from collections import deque
from dataclasses import dataclass, field

from pipeline.runtime.scene_geometry import SceneCalibration


@dataclass(slots=True)
class KinematicMetrics:
    valid: bool
    calibration_confidence: float
    image_point: tuple[int, int]
    image_trail: list[tuple[int, int]]
    world_point_m: tuple[float, float] | None
    heading_deg: float | None
    speed_kmh: float | None
    suppressed_reason: str | None = None


@dataclass(slots=True)
class TrackKinematicsState:
    image_history: deque[tuple[int, tuple[float, float]]] = field(default_factory=deque)
    world_history: deque[tuple[int, tuple[float, float]]] = field(default_factory=deque)
    raw_speed_history_mps: deque[float] = field(default_factory=deque)
    ema_speed_mps: float | None = None
    heading_deg: float | None = None


def build_track_kinematics_state(*, trajectory_history_frames: int, speed_window_frames: int) -> TrackKinematicsState:
    return TrackKinematicsState(
        image_history=deque(maxlen=max(2, int(trajectory_history_frames))),
        world_history=deque(maxlen=max(2, int(trajectory_history_frames))),
        raw_speed_history_mps=deque(maxlen=max(1, int(speed_window_frames))),
    )


def clear_track_kinematics_state(state: TrackKinematicsState) -> None:
    state.image_history.clear()
    state.world_history.clear()
    state.raw_speed_history_mps.clear()
    state.ema_speed_mps = None
    state.heading_deg = None


def _wrap_heading_delta_deg(current: float, previous: float) -> float:
    delta = current - previous
    while delta > 180.0:
        delta -= 360.0
    while delta < -180.0:
        delta += 360.0
    return delta


def update_track_kinematics(
    state: TrackKinematicsState,
    *,
    calibration: SceneCalibration,
    image_point: tuple[float, float],
    timestamp_ms: int,
    speed_ema_alpha: float,
    max_longitudinal_accel_mps2: float,
    max_lateral_accel_mps2: float,
) -> KinematicMetrics:
    image_point_int = (int(round(image_point[0])), int(round(image_point[1])))
    if not calibration.ready:
        clear_track_kinematics_state(state)
        return KinematicMetrics(
            valid=False,
            calibration_confidence=float(calibration.confidence),
            image_point=image_point_int,
            image_trail=[],
            world_point_m=None,
            heading_deg=None,
            speed_kmh=None,
            suppressed_reason="low_calibration",
        )
    world_point = calibration.project_ground_point(image_point)
    if world_point is None:
        clear_track_kinematics_state(state)
        return KinematicMetrics(
            valid=False,
            calibration_confidence=float(calibration.confidence),
            image_point=image_point_int,
            image_trail=[],
            world_point_m=None,
            heading_deg=None,
            speed_kmh=None,
            suppressed_reason="projection_failed",
        )
    state.image_history.append((timestamp_ms, image_point))
    state.world_history.append((timestamp_ms, world_point))
    image_trail = [
        (int(round(point[0])), int(round(point[1])))
        for _, point in state.image_history
    ]
    heading_deg: float | None = state.heading_deg
    speed_mps: float | None = state.ema_speed_mps
    if len(state.world_history) >= 2:
        prev_timestamp_ms, prev_world_point = state.world_history[-2]
        delta_time_seconds = max(1e-3, (timestamp_ms - prev_timestamp_ms) / 1000.0)
        delta_x = float(world_point[0] - prev_world_point[0])
        delta_y = float(world_point[1] - prev_world_point[1])
        heading_candidate_deg = float(math.degrees(math.atan2(delta_x, delta_y))) if (abs(delta_x) + abs(delta_y)) > 1e-6 else (heading_deg or 0.0)
        distance_m = float(math.hypot(delta_x, delta_y))
        raw_speed_mps = max(0.0, distance_m / delta_time_seconds)
        state.raw_speed_history_mps.append(raw_speed_mps)
        median_speed_mps = float(statistics.median(state.raw_speed_history_mps))
        if state.ema_speed_mps is None:
            smoothed_speed_mps = median_speed_mps
        else:
            smoothed_speed_mps = (float(speed_ema_alpha) * median_speed_mps) + ((1.0 - float(speed_ema_alpha)) * state.ema_speed_mps)
        if state.ema_speed_mps is not None:
            max_delta_speed = float(max_longitudinal_accel_mps2) * delta_time_seconds
            smoothed_speed_mps = max(0.0, min(smoothed_speed_mps, state.ema_speed_mps + max_delta_speed))
        if state.heading_deg is not None:
            heading_delta_deg = _wrap_heading_delta_deg(heading_candidate_deg, state.heading_deg)
            angular_velocity = abs(math.radians(heading_delta_deg)) / delta_time_seconds
            if angular_velocity > 1e-6:
                max_speed_from_lateral = float(max_lateral_accel_mps2) / angular_velocity
                smoothed_speed_mps = min(smoothed_speed_mps, max_speed_from_lateral)
        state.ema_speed_mps = smoothed_speed_mps
        state.heading_deg = heading_candidate_deg
        heading_deg = heading_candidate_deg
        speed_mps = smoothed_speed_mps
    return KinematicMetrics(
        valid=True,
        calibration_confidence=float(calibration.confidence),
        image_point=image_point_int,
        image_trail=image_trail,
        world_point_m=(float(world_point[0]), float(world_point[1])),
        heading_deg=heading_deg,
        speed_kmh=None if speed_mps is None else float(speed_mps * 3.6),
        suppressed_reason=None,
    )
