from __future__ import annotations

from types import SimpleNamespace

from pipeline.runtime.motion_weaving import MotionWeavingConfig, MotionWeavingState
from pipeline.schemas import BoundingBox


def _bbox(center_x: float, *, width: int = 100) -> BoundingBox:
    half_width = width // 2
    return BoundingBox(
        x_min=int(center_x - half_width),
        y_min=100,
        x_max=int(center_x + half_width),
        y_max=240,
    )


def _speed_metric(image_x: float) -> SimpleNamespace:
    return SimpleNamespace(
        valid=True,
        speed_valid=True,
        speed_status="valid",
        calibration_confidence=0.80,
        image_point=(image_x, 200.0),
        image_trail=[],
        world_point_m=(0.0, 0.0),
        heading_deg=None,
        speed_kmh=18.0,
        trajectory_reason=None,
    )


def _heading_metric(heading_deg: float) -> SimpleNamespace:
    return SimpleNamespace(
        valid=True,
        speed_valid=True,
        speed_status="valid",
        calibration_confidence=0.80,
        image_point=(0.0, 0.0),
        image_trail=[],
        world_point_m=(0.0, 0.0),
        heading_deg=heading_deg,
        speed_kmh=14.0,
        trajectory_reason=None,
    )


def test_motion_weaving_detects_wide_lateral_oscillation() -> None:
    state = MotionWeavingState(
        MotionWeavingConfig(
            lateral_min_reversals=3,
            lateral_amplitude_car_widths=0.6,
            lateral_smooth_window=3,
            rapid_enabled=False,
        )
    )

    result = None
    for index, center_x in enumerate([250, 760, 240, 780, 250, 770, 245, 775, 250]):
        result = state.update(
            track_id="1",
            timestamp_ms=1000 + (index * 100),
            vehicle_bbox=_bbox(center_x),
            frame_width=1000,
            kinematic_metrics=None,
        )

    assert result is not None
    assert result.active is True
    assert "lateral_oscillation" in result.signals
    assert result.lateral_reversals >= 3


def test_lateral_reversals_do_not_count_edge_padding_turns() -> None:
    values = [
        2.5,
        2.45,
        2.35,
        2.2,
        2.0,
        1.8,
        1.55,
        1.4,
        1.1,
        0.8,
        0.4,
        0.1,
        -0.1,
        -0.25,
        -0.35,
        -0.45,
        -0.6,
        -0.8,
    ]

    reversals = MotionWeavingState._reversals(values, smooth_window=7, amplitude=0.6)

    assert reversals == 0


def test_motion_weaving_detects_short_rapid_right_left_breaks() -> None:
    state = MotionWeavingState(
        MotionWeavingConfig(
            lateral_enabled=False,
            rapid_enabled=True,
            rapid_window_ms=300,
            rapid_min_step_car_widths=0.10,
            rapid_min_window_amplitude_car_widths=0.25,
            rapid_min_flips=2,
            rapid_hold_ms=700,
        )
    )

    assert not state.update("1", 1000, _bbox(500.0, width=100), 1000, None).active
    assert not state.update("1", 1060, _bbox(524.0, width=100), 1000, None).active
    assert not state.update("1", 1120, _bbox(496.0, width=100), 1000, None).active
    detected = state.update("1", 1180, _bbox(528.0, width=100), 1000, None)
    assert detected.active is True
    assert "rapid_swerving" in detected.signals
    assert detected.rapid_flips >= 2

    assert state.update("1", 1700, _bbox(530.0, width=100), 1000, None).active is True
    assert state.update("1", 1900, _bbox(531.0, width=100), 1000, None).active is False


def test_motion_weaving_clears_rapid_signal_near_frame_edge() -> None:
    state = MotionWeavingState(
        MotionWeavingConfig(
            lateral_enabled=False,
            rapid_enabled=True,
            rapid_window_ms=300,
            rapid_min_step_car_widths=0.10,
            rapid_min_window_amplitude_car_widths=0.25,
            rapid_min_flips=2,
            rapid_hold_ms=700,
            rapid_edge_margin_ratio=0.05,
        )
    )

    for timestamp_ms, center_x in [(1000, 500.0), (1060, 540.0), (1120, 500.0)]:
        state.update("1", timestamp_ms, _bbox(center_x, width=100), 1000, None)
    detected = state.update("1", 1180, _bbox(540.0, width=100), 1000, None)
    assert detected.active is True

    edge_result = state.update("1", 1240, _bbox(60.0, width=100), 1000, None)

    assert edge_result.active is False


def test_motion_weaving_detects_rapid_breaks_from_vehicle_bbox_center() -> None:
    state = MotionWeavingState(
        MotionWeavingConfig(
            lateral_enabled=False,
            rapid_enabled=True,
            rapid_window_ms=1200,
            rapid_min_step_car_widths=0.008,
            rapid_min_window_amplitude_car_widths=0.06,
            rapid_min_flips=2,
            rapid_hold_ms=700,
        )
    )

    result = None
    for timestamp_ms, center_x in [
        (4240, 1413.0),
        (4300, 1320.0),
        (4360, 1287.0),
        (4420, 1237.5),
        (4480, 1257.0),
        (4540, 1216.5),
    ]:
        result = state.update(
            "1",
            timestamp_ms,
            _bbox(center_x, width=100),
            frame_width=3000,
            kinematic_metrics=None,
        )

    assert result is not None
    assert result.active is True
    assert "rapid_swerving" in result.signals
    assert result.rapid_flips >= 2


def test_motion_weaving_detects_same_normalized_rapid_motion_at_small_pixel_scale() -> None:
    state = MotionWeavingState(
        MotionWeavingConfig(
            lateral_enabled=False,
            rapid_enabled=True,
            rapid_window_ms=500,
            rapid_min_step_car_widths=0.12,
            rapid_min_window_amplitude_car_widths=0.20,
            rapid_min_flips=2,
            rapid_hold_ms=500,
        )
    )

    result = None
    for timestamp_ms, center_x in [(1000, 200.0), (1060, 194.0), (1120, 202.0), (1180, 193.0)]:
        result = state.update(
            "1",
            timestamp_ms,
            _bbox(center_x, width=40),
            frame_width=1000,
            kinematic_metrics=None,
        )

    assert result is not None
    assert result.active is True
    assert "rapid_swerving" in result.signals


def test_motion_weaving_ignores_same_pixel_motion_when_vehicle_is_wide() -> None:
    state = MotionWeavingState(
        MotionWeavingConfig(
            lateral_enabled=False,
            rapid_enabled=True,
            rapid_window_ms=500,
            rapid_min_step_car_widths=0.08,
            rapid_min_window_amplitude_car_widths=0.10,
            rapid_min_flips=2,
            rapid_hold_ms=500,
        )
    )

    result = None
    for timestamp_ms, center_x in [(1000, 1000.0), (1060, 988.0), (1120, 1000.0), (1180, 988.0)]:
        result = state.update(
            "1",
            timestamp_ms,
            _bbox(center_x, width=400),
            frame_width=2000,
            kinematic_metrics=None,
        )

    assert result is not None
    assert result.active is False


def test_motion_weaving_fails_closed_without_vehicle_bbox_for_rapid_scale() -> None:
    state = MotionWeavingState(
        MotionWeavingConfig(
            lateral_enabled=False,
            rapid_enabled=True,
            rapid_window_ms=300,
            rapid_min_step_car_widths=0.10,
            rapid_min_window_amplitude_car_widths=0.25,
            rapid_min_flips=2,
            rapid_hold_ms=700,
        )
    )

    state.update("1", 1000, None, None, _speed_metric(100.0))
    state.update("1", 1060, None, None, _speed_metric(124.0))
    state.update("1", 1120, None, None, _speed_metric(96.0))
    assert state.update("1", 1180, None, None, _speed_metric(128.0)).active is False


def test_motion_weaving_ignores_single_curve_and_can_clear_track() -> None:
    state = MotionWeavingState(
        MotionWeavingConfig(
            lateral_enabled=False,
            rapid_enabled=True,
            rapid_window_ms=1200,
            rapid_min_step_car_widths=0.10,
            rapid_min_window_amplitude_car_widths=0.25,
            rapid_min_flips=2,
            rapid_hold_ms=700,
        )
    )

    result = None
    for timestamp_ms, center_x in [(1000, 500.0), (1060, 524.0), (1120, 548.0), (1180, 520.0)]:
        result = state.update("1", timestamp_ms, _bbox(center_x, width=100), 1000, None)
    assert result is not None
    assert result.active is False

    state.update("2", 1000, _bbox(500.0, width=100), 1000, None)
    state.update("2", 1060, _bbox(524.0, width=100), 1000, None)
    state.update("2", 1120, _bbox(496.0, width=100), 1000, None)
    assert state.update("2", 1180, _bbox(528.0, width=100), 1000, None).active is True
    state.clear("2")
    assert state.update("2", 1700, _bbox(530.0, width=100), 1000, None).active is False


def test_motion_weaving_detects_heading_swerve_when_bbox_center_is_monotonic() -> None:
    state = MotionWeavingState(
        MotionWeavingConfig(
            lateral_enabled=False,
            rapid_enabled=False,
            heading_enabled=True,
            heading_window_ms=900,
            heading_min_delta_deg=4.0,
            heading_min_amplitude_deg=12.0,
            heading_min_flips=2,
            heading_hold_ms=600,
        )
    )

    result = None
    for index, (center_x, heading_deg) in enumerate(
        [
            (2800.0, 2.0),
            (2700.0, -6.0),
            (2600.0, 7.5),
            (2500.0, -7.0),
            (2400.0, 6.5),
        ]
    ):
        result = state.update(
            "1",
            1000 + (index * 120),
            _bbox(center_x, width=700),
            frame_width=3840,
            kinematic_metrics=_heading_metric(heading_deg),
        )

    assert result is not None
    assert result.active is True
    assert "heading_swerving" in result.signals
    assert result.heading_flips >= 2
