"""Unit tests for the plate-metric live speed estimator.

The depth->speed chain is exercised with exact synthetic plate boxes (so the
recovered speed has a known ground truth), and the sub-pixel width refinement is
exercised on a rendered synthetic plate. Fail-closed behaviour is checked for the
disabled (no focal), too-few-observations, and too-small-plate cases.
"""

from __future__ import annotations

import numpy as np
import pytest

from pipeline.runtime.plate_metric_speed import (
    PLATE_FULL_WIDTH_M,
    PlateMetricSpeedEstimator,
    quad_metrics,
    refine_quad_gradient,
)

FOCAL_PX = 2000.0
FRAME_W = 1280
FRAME_H = 720
PLATE_W_M = PLATE_FULL_WIDTH_M
PLATE_H_M = 0.110


def _centered_plate_bbox(z_m: float) -> tuple[float, float, float, float]:
    """Axis-aligned plate box for a plate centred on the optical axis at depth z."""
    width_px = FOCAL_PX * PLATE_W_M / z_m
    height_px = FOCAL_PX * PLATE_H_M / z_m
    cx, cy = FRAME_W / 2.0, FRAME_H / 2.0
    return (
        cx - width_px / 2.0,
        cy - height_px / 2.0,
        cx + width_px / 2.0,
        cy + height_px / 2.0,
    )


def _centered_square_plate_bbox(z_m: float) -> tuple[float, float, float, float]:
    """Bad detector box: width follows plate scale, but height is square-like."""
    width_px = FOCAL_PX * PLATE_W_M / z_m
    cx, cy = FRAME_W / 2.0, FRAME_H / 2.0
    return (
        cx - width_px / 2.0,
        cy - width_px / 2.0,
        cx + width_px / 2.0,
        cy + width_px / 2.0,
    )


def _black_frame() -> np.ndarray:
    return np.zeros((FRAME_H, FRAME_W, 3), dtype=np.uint8)


def test_estimator_recovers_constant_speed():
    # Plate approaching the camera at a constant 1.5 m/s (= 5.4 km/h).
    estimator = PlateMetricSpeedEstimator(
        focal_px=FOCAL_PX,
        plate_width_m=PLATE_W_M,
        require_gradient_refine=False,  # feed exact synthetic boxes
        min_observations=8,
        window_s=0.6,
        min_windows=3,
    )
    speed_mps = 1.5
    z0 = 18.0
    frame = _black_frame()
    result = None
    for step in range(25):
        t_ms = step * 50.0
        z = z0 - speed_mps * (t_ms / 1000.0)
        bbox = _centered_plate_bbox(z)
        result = estimator.update("trackA", t_ms, bbox, frame)
    assert result is not None
    assert result.status == "ok"
    assert result.observation_count >= 8
    assert result.window_count >= 3
    # exact linear synthetic data -> recovered speed should be very close to 5.4
    assert abs(result.speed_kmh - speed_mps * 3.6) < 0.5
    assert abs(result.speed_kmh_max - speed_mps * 3.6) < 0.8


def test_estimator_recovers_speed_at_four_frame_25fps_sampling_cadence():
    estimator = PlateMetricSpeedEstimator(
        focal_px=FOCAL_PX,
        plate_width_m=PLATE_W_M,
        require_gradient_refine=False,
        min_observations=8,
        window_s=0.8,
        min_windows=3,
    )
    speed_mps = 1.5
    frame = _black_frame()
    result = None
    for step in range(18):
        t_ms = step * 160.0
        z = 20.0 - speed_mps * (t_ms / 1000.0)
        result = estimator.update("sample-four", t_ms, _centered_plate_bbox(z), frame)

    assert result is not None
    assert result.window_count >= 3
    assert abs(result.speed_kmh - speed_mps * 3.6) < 0.5


def test_estimator_rejects_square_plate_boxes_for_metric_speed():
    estimator = PlateMetricSpeedEstimator(
        focal_px=FOCAL_PX,
        plate_width_m=PLATE_W_M,
        require_gradient_refine=False,
        min_observations=8,
        window_s=0.6,
        min_windows=3,
    )
    speed_mps = 3.0
    z0 = 20.0
    frame = _black_frame()
    result = None
    for step in range(25):
        t_ms = step * 50.0
        z = z0 - speed_mps * (t_ms / 1000.0)
        result = estimator.update("bad-aspect", t_ms, _centered_square_plate_bbox(z), frame)

    assert result is None


def test_estimator_accepts_per_observation_plate_width():
    motorcycle_plate_width_m = 0.240
    estimator = PlateMetricSpeedEstimator(
        focal_px=FOCAL_PX,
        plate_width_m=PLATE_W_M,
        require_gradient_refine=False,
        min_observations=8,
        window_s=0.6,
        min_windows=3,
    )
    speed_mps = 1.5
    z0 = 12.0
    frame = _black_frame()
    result = None
    for step in range(25):
        t_ms = step * 50.0
        z = z0 - speed_mps * (t_ms / 1000.0)
        width_px = FOCAL_PX * motorcycle_plate_width_m / z
        height_px = FOCAL_PX * PLATE_H_M / z
        cx, cy = FRAME_W / 2.0, FRAME_H / 2.0
        bbox = (
            cx - width_px / 2.0,
            cy - height_px / 2.0,
            cx + width_px / 2.0,
            cy + height_px / 2.0,
        )
        result = estimator.update(
            "motorcycle-track",
            t_ms,
            bbox,
            frame,
            plate_width_m=motorcycle_plate_width_m,
        )
    assert result is not None
    assert abs(result.speed_kmh - speed_mps * 3.6) < 0.5


def test_short_window_recovers_speed_from_four_clean_observations():
    estimator = PlateMetricSpeedEstimator(
        focal_px=FOCAL_PX,
        require_gradient_refine=False,
        min_observations=8,
        min_windows=3,
        short_window_enabled=True,
        short_min_observations=4,
        short_min_duration_s=0.20,
    )
    speed_mps = 3.0
    z0 = 20.0
    frame = _black_frame()
    result = None
    for step in range(4):
        t_ms = step * 100.0
        z = z0 - speed_mps * (t_ms / 1000.0)
        result = estimator.update("short", t_ms, _centered_plate_bbox(z), frame)

    assert result is not None
    assert result.status == "short_window"
    assert result.observation_count == 4
    assert abs(result.speed_kmh - speed_mps * 3.6) < 1.0


def test_short_window_rejects_two_observations():
    estimator = PlateMetricSpeedEstimator(
        focal_px=FOCAL_PX,
        require_gradient_refine=False,
        min_observations=8,
        min_windows=3,
        short_window_enabled=True,
        short_min_observations=2,
        short_min_duration_s=0.03,
    )
    speed_mps = 8.0
    z0 = 24.0
    frame = _black_frame()
    result = None
    for step in range(2):
        t_ms = step * 100.0
        z = z0 - speed_mps * (t_ms / 1000.0)
        result = estimator.update("two-frame", t_ms, _centered_plate_bbox(z), frame)

    assert result is None


def test_box_width_fallback_measures_when_gradient_refine_fails():
    estimator = PlateMetricSpeedEstimator(
        focal_px=FOCAL_PX,
        require_gradient_refine=False,
        min_observations=8,
        min_windows=3,
        short_window_enabled=True,
        short_min_observations=4,
        short_min_duration_s=0.20,
    )
    speed_mps = 8.0
    z0 = 24.0
    black_frame = _black_frame()
    result = None
    for step in range(4):
        t_ms = step * 100.0
        z = z0 - speed_mps * (t_ms / 1000.0)
        result = estimator.update("bbox-fallback", t_ms, _centered_plate_bbox(z), black_frame)

    assert result is not None
    assert result.observation_count == 4
    assert abs(result.speed_kmh - speed_mps * 3.6) < 1.0


def test_short_window_rejects_inconsistent_depth_jump():
    estimator = PlateMetricSpeedEstimator(
        focal_px=FOCAL_PX,
        require_gradient_refine=False,
        min_observations=8,
        min_windows=3,
        short_window_enabled=True,
        short_min_observations=4,
        short_min_duration_s=0.20,
        short_max_segment_ratio=2.0,
    )
    frame = _black_frame()
    result = None
    for step, z in enumerate([20.0, 19.8, 12.0, 19.6]):
        result = estimator.update("jump", step * 100.0, _centered_plate_bbox(z), frame)

    assert result is None


def test_fail_closed_without_focal():
    estimator = PlateMetricSpeedEstimator(focal_px=None, require_gradient_refine=False)
    assert estimator.enabled is False
    frame = _black_frame()
    for step in range(25):
        out = estimator.update("t", step * 50.0, _centered_plate_bbox(18.0 - 0.05 * step), frame)
        assert out is None


def test_default_horizontal_fov_enables_estimator_without_calibrated_focal():
    estimator = PlateMetricSpeedEstimator(
        focal_px=None,
        default_horizontal_fov_deg=45.0,
        require_gradient_refine=False,
    )

    assert estimator.enabled is True
    expected = (FRAME_W * 0.5) / np.tan(np.deg2rad(45.0) * 0.5)
    assert estimator._effective_focal(FRAME_W) == pytest.approx(expected)


def test_set_focal_overrides_default_horizontal_fov():
    estimator = PlateMetricSpeedEstimator(
        focal_px=None,
        default_horizontal_fov_deg=45.0,
        require_gradient_refine=False,
    )

    estimator.set_focal(FOCAL_PX, FRAME_W, source="auto_vp")

    assert estimator.focal_source == "auto_vp"
    assert estimator._effective_focal(FRAME_W) == pytest.approx(FOCAL_PX)


def test_fail_closed_too_few_observations():
    estimator = PlateMetricSpeedEstimator(
        focal_px=FOCAL_PX, require_gradient_refine=False, min_observations=8
    )
    frame = _black_frame()
    result = None
    for step in range(4):  # below min_observations
        result = estimator.update("t", step * 50.0, _centered_plate_bbox(18.0), frame)
    assert result is None


def test_fail_closed_small_plate():
    # A plate far enough that its pixel width is below the minimum is ignored.
    estimator = PlateMetricSpeedEstimator(
        focal_px=FOCAL_PX, require_gradient_refine=False, min_plate_width_px=80.0
    )
    frame = _black_frame()
    result = None
    for step in range(25):
        # width at z=40 is 2000*0.52/40 = 26 px, below the 80 px gate
        result = estimator.update("t", step * 50.0, _centered_plate_bbox(40.0), frame)
    assert result is None


def test_focal_rescales_with_frame_width():
    estimator = PlateMetricSpeedEstimator(
        focal_px=FOCAL_PX, focal_calibration_frame_width_px=1280.0
    )
    # same calibration width -> unchanged
    assert estimator._effective_focal(1280) == pytest.approx(FOCAL_PX)
    # half the width -> half the focal in pixels
    assert estimator._effective_focal(640) == pytest.approx(FOCAL_PX / 2.0)


def _render_plate(width_px: float, height_px: float) -> tuple[np.ndarray, np.ndarray]:
    """Render a dark frame with a centred white plate that has a blue TR band.

    Returns the BGR frame and the ground-truth quad (TL, TR, BR, BL).
    """
    frame = np.full((FRAME_H, FRAME_W, 3), 20, dtype=np.uint8)  # dark surround
    cx, cy = FRAME_W / 2.0, FRAME_H / 2.0
    x1 = int(round(cx - width_px / 2.0))
    x2 = int(round(cx + width_px / 2.0))
    y1 = int(round(cy - height_px / 2.0))
    y2 = int(round(cy + height_px / 2.0))
    frame[y1:y2, x1:x2] = (240, 240, 240)  # white plate face
    band_w = max(3, int(round(0.085 * width_px)))
    frame[y1:y2, x1 : x1 + band_w] = (230, 60, 10)  # saturated blue TR band (BGR)
    quad = np.array(
        [[x1, y1], [x2, y1], [x2, y2], [x1, y2]], dtype=np.float64
    )
    return frame, quad


def test_gradient_refine_recovers_plate_width():
    true_width = 90.0
    true_height = true_width * PLATE_H_M / PLATE_W_M  # keep real plate aspect
    frame, quad = _render_plate(true_width, true_height)
    refined = refine_quad_gradient(frame, quad)
    assert refined is not None
    width_px, _height_px = quad_metrics(refined)
    # sub-pixel snapping should land within ~2 px of the rendered plate width
    assert abs(width_px - true_width) <= 2.5
