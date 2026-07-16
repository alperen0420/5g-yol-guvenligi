from __future__ import annotations

import numpy as np

from pipeline.runtime.scene_geometry import SceneCalibration, SceneGeometryBootstrap
from pipeline.runtime.tracker import Track
from pipeline.schemas import BoundingBox


def _make_track(track_id: str, x_min: int, y_min: int, x_max: int, y_max: int) -> Track:
    bbox = BoundingBox(x_min=x_min, y_min=y_min, x_max=x_max, y_max=y_max)
    return Track(
        track_id=track_id,
        bbox=bbox,
        center_x=(x_min + x_max) / 2.0,
        center_y=(y_min + y_max) / 2.0,
        vehicle_conf=0.9,
        area_ratio=0.1,
        total_displacement_px=40.0,
        motion_score=1.0,
        velocity_px=8.0,
        state="active_moving",
        updated_in_frame=True,
    )


def test_scene_geometry_bootstrap_builds_ready_calibration_from_synthetic_markings() -> None:
    bootstrap = SceneGeometryBootstrap(calibration_bootstrap_frames=6)
    stripe_rows = [235, 275, 325]
    for index in range(6):
        frame = np.zeros((400, 400, 3), dtype=np.uint8)
        frame[:] = 20
        for row in stripe_rows:
            frame[row:row + 10, 320:390] = 255
        track = _make_track("1", 180 - (index * 10), 120 + (index * 12), 250 - (index * 10), 180 + (index * 12))
        bootstrap.add_sample(frame, [track])
    calibration = bootstrap.finalize(min_calibration_confidence=0.20)
    assert calibration.ready
    assert calibration.confidence >= 0.20
    assert calibration.stripe_count >= 2
    projected = calibration.project_ground_point((200.0, 260.0))
    assert projected is not None


def test_scene_geometry_bootstrap_suppresses_without_track_points() -> None:
    bootstrap = SceneGeometryBootstrap(calibration_bootstrap_frames=2)
    frame = np.zeros((300, 300, 3), dtype=np.uint8)
    bootstrap.add_sample(frame, [])
    calibration = bootstrap.finalize(min_calibration_confidence=0.65)
    assert not calibration.ready
    assert calibration.reason in {"insufficient_track_points", "stripe_scale_not_found"}


def test_scene_calibration_to_dict_keeps_debug_fields_serializable() -> None:
    calibration = SceneCalibration(
        ready=False,
        confidence=0.12,
        reason="low_calibration_confidence",
        sampled_frames=12,
        track_point_count=4,
        stripe_count=1,
        stripe_centers=[(10.5, 20.25)],
        frame_shape=(1080, 1920),
    )
    payload = calibration.to_dict()
    assert payload["ready"] is False
    assert payload["stripe_centers"] == [{"x": 10.5, "y": 20.25}]
