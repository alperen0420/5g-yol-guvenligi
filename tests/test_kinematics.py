from __future__ import annotations

from pipeline.runtime.kinematics import build_track_kinematics_state, update_track_kinematics
from pipeline.runtime.scene_geometry import SceneCalibration, SceneLine


def _ready_calibration() -> SceneCalibration:
    return SceneCalibration(
        ready=True,
        confidence=0.92,
        reason="ok",
        sampled_frames=20,
        track_point_count=12,
        stripe_count=3,
        motion_axis=SceneLine(point=(100.0, 0.0), direction=(0.0, 1.0)),
        stripe_line=SceneLine(point=(240.0, 0.0), direction=(0.0, 1.0)),
        vanishing_point=(100.0, 0.0),
        stripe_centers=[(240.0, 120.0), (240.0, 170.0), (240.0, 255.0)],
        projection_scale=120.0,
        reference_t=120.0,
        vanishing_t=0.0,
        frame_shape=(1080, 1920),
    )


def test_update_track_kinematics_returns_suppressed_metrics_when_calibration_invalid() -> None:
    state = build_track_kinematics_state(trajectory_history_frames=8, speed_window_frames=4)
    calibration = SceneCalibration(
        ready=False,
        confidence=0.12,
        reason="low_calibration_confidence",
        sampled_frames=0,
        track_point_count=0,
        stripe_count=0,
    )
    metrics = update_track_kinematics(
        state,
        calibration=calibration,
        image_point=(100.0, 100.0),
        timestamp_ms=1000,
        speed_ema_alpha=0.35,
        max_longitudinal_accel_mps2=4.5,
        max_lateral_accel_mps2=2.5,
    )
    assert not metrics.valid
    assert metrics.suppressed_reason == "low_calibration"


def test_update_track_kinematics_produces_non_negative_speed_and_heading() -> None:
    state = build_track_kinematics_state(trajectory_history_frames=8, speed_window_frames=4)
    calibration = _ready_calibration()
    first = update_track_kinematics(
        state,
        calibration=calibration,
        image_point=(100.0, 180.0),
        timestamp_ms=1000,
        speed_ema_alpha=0.35,
        max_longitudinal_accel_mps2=4.5,
        max_lateral_accel_mps2=2.5,
    )
    second = update_track_kinematics(
        state,
        calibration=calibration,
        image_point=(104.0, 230.0),
        timestamp_ms=2000,
        speed_ema_alpha=0.35,
        max_longitudinal_accel_mps2=4.5,
        max_lateral_accel_mps2=2.5,
    )
    assert first.valid
    assert second.valid
    assert second.speed_kmh is not None
    assert second.speed_kmh >= 0.0
    assert second.heading_deg is not None
    assert len(second.image_trail) >= 2
