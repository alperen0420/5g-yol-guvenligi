from __future__ import annotations

import cv2
import numpy as np

from pipeline.runtime.scene_geometry import SceneLine
from pipeline.runtime.scene_geometry_v2 import SceneCalibrationV2, SceneGeometryBootstrapV2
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
        total_displacement_px=30.0,
        motion_score=1.0,
        velocity_px=6.0,
        state="active_moving",
        updated_in_frame=True,
    )


def test_scene_geometry_v2_bootstrap_ready_with_stubbed_vp(monkeypatch) -> None:
    from pipeline.runtime import scene_geometry_v2 as module

    def _fake_vp(_gray_image):
        return True, [(210.0, 80.0), (50.0, 40.0), (320.0, 60.0)], "ok"

    monkeypatch.setattr(module, "_estimate_vanishing_points", _fake_vp)
    monkeypatch.setattr(module, "_estimate_projection_scale", lambda *_args, **_kwargs: (12000.0, 0.000083, -120.0))
    monkeypatch.setattr(module.SceneCalibrationV2, "project_ground_point", lambda self, point: (0.0, point[1] / 100.0))
    bootstrap = SceneGeometryBootstrapV2(calibration_bootstrap_frames=5)
    stripe_rows = [260, 300, 340]
    for index in range(5):
        frame = np.zeros((420, 420, 3), dtype=np.uint8)
        frame[:] = 20
        for row in stripe_rows:
            frame[row:row + 10, 320:395] = 255
        track = _make_track("1", 160 + (index * 6), 160 + (index * 16), 240 + (index * 6), 220 + (index * 16))
        bootstrap.add_sample(frame, [track])
    calibration = bootstrap.finalize(min_calibration_confidence=0.20)
    assert calibration.ready
    assert calibration.selected_vp is not None
    assert calibration.projection_scale is not None
    assert calibration.track_longitudinal_max_m is not None


def test_scene_calibration_v2_can_roundtrip_longitudinal_axis_point() -> None:
    calibration = SceneCalibrationV2(
        ready=True,
        confidence=0.9,
        reason="ok",
        sampled_frames=10,
        track_point_count=10,
        stripe_count=3,
        motion_axis=SceneLine(point=(100.0, 300.0), direction=(0.0, -1.0)),
        selected_vp=(100.0, 0.0),
        projection_scale=12000.0,
        reference_t=180.0,
        vanishing_t=-120.0,
    )
    point = calibration.point_on_axis_for_longitudinal(2.0)
    assert point is not None
    world_point = calibration.project_ground_point(point)
    assert world_point is not None
    assert abs(world_point[1] - 2.0) < 1e-3


def test_scene_calibration_v2_can_roundtrip_world_point_with_lateral_offset() -> None:
    calibration = SceneCalibrationV2(
        ready=True,
        confidence=0.9,
        reason="ok",
        sampled_frames=10,
        track_point_count=10,
        stripe_count=3,
        motion_axis=SceneLine(point=(100.0, 300.0), direction=(0.0, -1.0)),
        selected_vp=(100.0, 0.0),
        projection_scale=12000.0,
        reference_t=180.0,
        vanishing_t=-120.0,
    )
    point = calibration.project_world_point(1.5, 2.0)
    assert point is not None
    world_point = calibration.project_ground_point(point)
    assert world_point is not None
    assert abs(world_point[0] - 1.5) < 1e-3
    assert abs(world_point[1] - 2.0) < 1e-3


def test_detect_zebra_centers_v2_returns_direction() -> None:
    from pipeline.runtime.scene_geometry_v2 import _detect_zebra_centers_v2

    frame = np.zeros((420, 420), dtype=np.uint8)
    frame[:] = 20
    for row in (260, 300, 340):
        cv2.rectangle(frame, (320, row), (394, row + 8), 255, -1)
    centers, direction, threshold, residual = _detect_zebra_centers_v2(frame)
    assert len(centers) >= 2
    assert direction is not None
    assert threshold is not None
    assert residual is not None
    assert abs(direction[0]) > abs(direction[1])
