from __future__ import annotations

import inspect
from pathlib import Path
from types import SimpleNamespace

from pipeline.schemas import BoundingBox

from pipeline.delivery.passenger_selector import (
    FaceObservation,
    PassengerSeatDecision,
    _FaceTrack,
    _face_search_roi,
    _face_to_observation,
    _best_visibility_timestamps_by_track,
    _apply_rear_occupancy_prior,
    _frame_index_for_timestamp,
    _is_scrfd_low_light_candidate_observation,
    _needs_low_light_face_fallback,
    _select_main_vehicle_bbox,
    _select_main_vehicle,
    confirm_passenger_faces,
    _passenger_events,
    _sample_track_hint_timestamps,
    run_passenger_selector,
)
from pipeline.delivery.track_hints import VehicleTrackHint


def test_low_light_face_fallback_runs_only_without_visible_driver_anchor() -> None:
    passenger_only = [
        FaceObservation(
            ts_ms=1000,
            x_rel=0.35,
            y_rel=0.24,
            width_rel=0.06,
            confidence=0.80,
            source="yolo_face",
        )
    ]
    visible_driver = [
        FaceObservation(
            ts_ms=1000,
            x_rel=0.70,
            y_rel=0.25,
            width_rel=0.08,
            confidence=0.80,
            source="yolo_face",
        )
    ]

    assert _needs_low_light_face_fallback(passenger_only)
    assert not _needs_low_light_face_fallback(visible_driver)


def test_single_driver_face_does_not_emit_passenger_labels() -> None:
    observations = [
        FaceObservation(ts_ms=0, x_rel=0.72, y_rel=0.32, width_rel=0.10, confidence=0.92),
        FaceObservation(ts_ms=500, x_rel=0.73, y_rel=0.31, width_rel=0.10, confidence=0.91),
        FaceObservation(ts_ms=1000, x_rel=0.71, y_rel=0.33, width_rel=0.10, confidence=0.90),
    ]

    assert confirm_passenger_faces(observations) == []


def test_main_vehicle_selector_rejects_low_confidence_exit_artifact() -> None:
    low_confidence_exit_artifact = SimpleNamespace(
        label="car",
        confidence=0.12,
        bbox=BoundingBox(x_min=1900, y_min=580, x_max=2370, y_max=880),
    )

    assert _select_main_vehicle([low_confidence_exit_artifact], (2160, 3840, 3)) is None


def test_passenger_vehicle_selection_prefers_pipeline_track_hint_over_largest_detection() -> None:
    parked_large_vehicle = SimpleNamespace(
        label="car",
        confidence=0.98,
        bbox=BoundingBox(x_min=0, y_min=100, x_max=900, y_max=700),
    )
    moving_track_hint = VehicleTrackHint(
        ts_ms=1200,
        track_id="moving",
        bbox_xyxy=(200, 150, 520, 430),
        vehicle_conf=0.84,
        vehicle_label="car",
    )

    bbox = _select_main_vehicle_bbox(
        [parked_large_vehicle],
        (720, 1280, 3),
        BoundingBox,
        track_hint=moving_track_hint,
    )

    assert bbox == BoundingBox(x_min=200, y_min=150, x_max=520, y_max=430)


def test_passenger_vehicle_selection_refines_primary_track_with_overlapping_detection() -> None:
    parked_large_vehicle = SimpleNamespace(
        label="car",
        confidence=0.98,
        bbox=BoundingBox(x_min=0, y_min=0, x_max=900, y_max=500),
    )
    aligned_vehicle = SimpleNamespace(
        label="car",
        confidence=0.91,
        bbox=BoundingBox(x_min=90, y_min=90, x_max=330, y_max=320),
    )
    moving_track_hint = VehicleTrackHint(
        ts_ms=1200,
        track_id="moving",
        bbox_xyxy=(100, 100, 300, 300),
        vehicle_conf=0.84,
        vehicle_label="car",
    )

    bbox = _select_main_vehicle_bbox(
        [parked_large_vehicle, aligned_vehicle],
        (720, 1280, 3),
        BoundingBox,
        track_hint=moving_track_hint,
    )

    assert bbox == aligned_vehicle.bbox


def test_passenger_vehicle_selection_does_not_refine_primary_track_with_unrelated_vehicle() -> None:
    unrelated_vehicle = SimpleNamespace(
        label="car",
        confidence=0.98,
        bbox=BoundingBox(x_min=0, y_min=0, x_max=900, y_max=500),
    )
    moving_track_hint = VehicleTrackHint(
        ts_ms=1200,
        track_id="moving",
        bbox_xyxy=(1000, 100, 1200, 300),
        vehicle_conf=0.84,
        vehicle_label="car",
    )

    bbox = _select_main_vehicle_bbox(
        [unrelated_vehicle],
        (720, 1280, 3),
        BoundingBox,
        track_hint=moving_track_hint,
    )

    assert bbox == BoundingBox(x_min=1000, y_min=100, x_max=1200, y_max=300)


def test_rear_passengers_require_stable_non_driver_face_evidence() -> None:
    observations = [
        FaceObservation(ts_ms=0, x_rel=0.74, y_rel=0.32, width_rel=0.10, confidence=0.93),
        FaceObservation(ts_ms=0, x_rel=0.30, y_rel=0.36, width_rel=0.08, confidence=0.88),
        FaceObservation(ts_ms=0, x_rel=0.52, y_rel=0.37, width_rel=0.08, confidence=0.86),
        FaceObservation(ts_ms=500, x_rel=0.73, y_rel=0.32, width_rel=0.10, confidence=0.92),
        FaceObservation(ts_ms=500, x_rel=0.31, y_rel=0.35, width_rel=0.08, confidence=0.87),
        FaceObservation(ts_ms=500, x_rel=0.51, y_rel=0.38, width_rel=0.08, confidence=0.85),
    ]

    decisions = confirm_passenger_faces(observations)

    assert [decision.label for decision in decisions] == [
        "passenger:rear_left",
        "passenger:rear_right",
    ]
    assert all(decision.hits == 2 for decision in decisions)


def test_front_passenger_requires_concurrent_same_depth_face_track() -> None:
    observations = []
    for ts_ms in (0, 250, 500, 750, 1000, 1250):
        observations.extend(
            [
                FaceObservation(
                    ts_ms=ts_ms,
                    x_rel=0.68,
                    y_rel=0.22,
                    width_rel=0.052,
                    confidence=0.88,
                    source="yolo_face",
                ),
                FaceObservation(
                    ts_ms=ts_ms,
                    x_rel=0.45,
                    y_rel=0.21,
                    width_rel=0.050,
                    confidence=0.84,
                    source="yolo_face",
                ),
            ]
        )

    decisions = confirm_passenger_faces(observations)

    assert [decision.label for decision in decisions] == ["passenger:front"]
    assert decisions[0].event_ts_ms == 0


def test_front_passenger_accepts_stable_low_light_face_beside_visible_driver() -> None:
    observations = []
    for ts_ms, confidence in ((1000, 0.12), (1320, 0.14), (1640, 0.27)):
        observations.extend(
            [
                FaceObservation(
                    ts_ms=ts_ms,
                    x_rel=0.72,
                    y_rel=0.19,
                    width_rel=0.045,
                    confidence=0.54,
                    source="yolo_face",
                ),
                FaceObservation(
                    ts_ms=ts_ms,
                    x_rel=0.49,
                    y_rel=0.17,
                    width_rel=0.043,
                    confidence=confidence,
                    source="scrfd_low_light",
                ),
            ]
        )

    decisions = confirm_passenger_faces(observations)

    assert [decision.label for decision in decisions] == ["passenger:front"]
    assert decisions[0].hits == 3
    assert decisions[0].event_ts_ms == 1000


def test_low_light_front_passenger_requires_three_concurrent_pairs() -> None:
    observations = []
    for ts_ms in (0, 320):
        observations.extend(
            [
                FaceObservation(
                    ts_ms=ts_ms,
                    x_rel=0.72,
                    y_rel=0.19,
                    width_rel=0.045,
                    confidence=0.55,
                    source="yolo_face",
                ),
                FaceObservation(
                    ts_ms=ts_ms,
                    x_rel=0.49,
                    y_rel=0.17,
                    width_rel=0.043,
                    confidence=0.20,
                    source="scrfd_low_light",
                ),
            ]
        )

    assert confirm_passenger_faces(observations) == []


def test_one_off_extra_face_is_suppressed_by_stability_gate() -> None:
    observations = [
        FaceObservation(ts_ms=0, x_rel=0.75, y_rel=0.32, width_rel=0.10, confidence=0.93),
        FaceObservation(ts_ms=0, x_rel=0.30, y_rel=0.36, width_rel=0.08, confidence=0.88),
        FaceObservation(ts_ms=500, x_rel=0.74, y_rel=0.32, width_rel=0.10, confidence=0.92),
    ]

    assert confirm_passenger_faces(observations) == []


def test_lower_confidence_right_side_false_face_is_not_used_as_driver_anchor() -> None:
    observations = [
        FaceObservation(ts_ms=4200, x_rel=0.61, y_rel=0.22, width_rel=0.070, confidence=0.80),
        FaceObservation(ts_ms=4200, x_rel=0.81, y_rel=0.15, width_rel=0.045, confidence=0.45),
        FaceObservation(ts_ms=4400, x_rel=0.56, y_rel=0.24, width_rel=0.075, confidence=0.74),
        FaceObservation(ts_ms=4400, x_rel=0.79, y_rel=0.17, width_rel=0.048, confidence=0.60),
    ]

    assert confirm_passenger_faces(observations) == []


def test_single_rear_passenger_track_is_not_duplicated_into_two_seats() -> None:
    observations = [
        FaceObservation(ts_ms=4200, x_rel=0.61, y_rel=0.22, width_rel=0.044, confidence=0.80),
        FaceObservation(ts_ms=4400, x_rel=0.56, y_rel=0.24, width_rel=0.048, confidence=0.74),
        FaceObservation(ts_ms=4600, x_rel=0.50, y_rel=0.27, width_rel=0.054, confidence=0.79),
        FaceObservation(ts_ms=4800, x_rel=0.41, y_rel=0.30, width_rel=0.063, confidence=0.78),
        FaceObservation(ts_ms=4400, x_rel=0.79, y_rel=0.17, width_rel=0.042, confidence=0.60),
        FaceObservation(ts_ms=4600, x_rel=0.76, y_rel=0.18, width_rel=0.050, confidence=0.56),
        FaceObservation(ts_ms=4800, x_rel=0.72, y_rel=0.19, width_rel=0.057, confidence=0.49),
        FaceObservation(ts_ms=5200, x_rel=0.58, y_rel=0.23, width_rel=0.069, confidence=0.44),
    ]

    decisions = confirm_passenger_faces(observations)

    assert len(decisions) == 1
    assert decisions[0].label in {"passenger:rear_left", "passenger:rear_right"}
    assert decisions[0].hits >= 2


def test_two_independent_rear_passenger_zones_emit_both_rear_seats() -> None:
    observations = [
        FaceObservation(ts_ms=2000, x_rel=0.72, y_rel=0.20, width_rel=0.060, confidence=0.82),
        FaceObservation(ts_ms=2200, x_rel=0.72, y_rel=0.20, width_rel=0.060, confidence=0.82),
        FaceObservation(ts_ms=2400, x_rel=0.72, y_rel=0.20, width_rel=0.060, confidence=0.82),
        FaceObservation(ts_ms=2200, x_rel=0.38, y_rel=0.24, width_rel=0.055, confidence=0.55),
        FaceObservation(ts_ms=2400, x_rel=0.40, y_rel=0.23, width_rel=0.055, confidence=0.54),
        FaceObservation(ts_ms=2600, x_rel=0.39, y_rel=0.23, width_rel=0.055, confidence=0.53),
        FaceObservation(ts_ms=2600, x_rel=0.58, y_rel=0.22, width_rel=0.060, confidence=0.51),
        FaceObservation(ts_ms=2800, x_rel=0.59, y_rel=0.22, width_rel=0.060, confidence=0.50),
    ]

    decisions = confirm_passenger_faces(observations)

    assert [decision.label for decision in decisions] == [
        "passenger:rear_left",
        "passenger:rear_right",
    ]
    # The camera faces the vehicle: image-right is vehicle-left.
    assert [(decision.label, decision.first_ts_ms) for decision in decisions] == [
        ("passenger:rear_left", 2600),
        ("passenger:rear_right", 2200),
    ]


def test_visible_exit_rear_passenger_emits_without_promoting_low_light_support() -> None:
    observations = [
        FaceObservation(ts_ms=1200, x_rel=0.70, y_rel=0.22, width_rel=0.052, confidence=0.84),
        FaceObservation(ts_ms=1400, x_rel=0.70, y_rel=0.22, width_rel=0.052, confidence=0.86),
        FaceObservation(ts_ms=1600, x_rel=0.70, y_rel=0.22, width_rel=0.052, confidence=0.85),
        FaceObservation(ts_ms=1800, x_rel=0.70, y_rel=0.22, width_rel=0.052, confidence=0.84),
        FaceObservation(ts_ms=2000, x_rel=0.70, y_rel=0.22, width_rel=0.052, confidence=0.85),
        FaceObservation(ts_ms=1400, x_rel=0.58, y_rel=0.17, width_rel=0.032, confidence=0.12),
        FaceObservation(ts_ms=1600, x_rel=0.58, y_rel=0.17, width_rel=0.032, confidence=0.14),
        FaceObservation(ts_ms=1800, x_rel=0.57, y_rel=0.17, width_rel=0.031, confidence=0.16),
        FaceObservation(ts_ms=2000, x_rel=0.57, y_rel=0.17, width_rel=0.031, confidence=0.13),
        FaceObservation(ts_ms=2200, x_rel=0.57, y_rel=0.17, width_rel=0.031, confidence=0.11),
        FaceObservation(ts_ms=5000, x_rel=0.35, y_rel=0.38, width_rel=0.085, confidence=0.58),
        FaceObservation(ts_ms=5200, x_rel=0.34, y_rel=0.39, width_rel=0.090, confidence=0.62),
    ]

    decisions = confirm_passenger_faces(observations)

    assert [decision.label for decision in decisions] == ["passenger:rear_right"]
    assert decisions[0].first_ts_ms == 5000


def test_ambiguous_late_face_with_low_light_support_fails_closed() -> None:
    observations = [
        FaceObservation(ts_ms=0, x_rel=0.71, y_rel=0.20, width_rel=0.044, confidence=0.82),
        FaceObservation(ts_ms=200, x_rel=0.71, y_rel=0.20, width_rel=0.044, confidence=0.82),
        FaceObservation(ts_ms=400, x_rel=0.71, y_rel=0.20, width_rel=0.044, confidence=0.82),
        FaceObservation(ts_ms=0, x_rel=0.59, y_rel=0.22, width_rel=0.060, confidence=0.09),
        FaceObservation(ts_ms=200, x_rel=0.59, y_rel=0.22, width_rel=0.060, confidence=0.09),
        FaceObservation(ts_ms=400, x_rel=0.59, y_rel=0.22, width_rel=0.060, confidence=0.09),
        FaceObservation(ts_ms=600, x_rel=0.59, y_rel=0.22, width_rel=0.060, confidence=0.09),
        FaceObservation(ts_ms=800, x_rel=0.59, y_rel=0.22, width_rel=0.060, confidence=0.09),
        FaceObservation(ts_ms=4800, x_rel=0.49, y_rel=0.34, width_rel=0.063, confidence=0.68),
        FaceObservation(ts_ms=5000, x_rel=0.49, y_rel=0.34, width_rel=0.063, confidence=0.67),
        FaceObservation(ts_ms=5200, x_rel=0.49, y_rel=0.34, width_rel=0.063, confidence=0.69),
    ]

    decisions = confirm_passenger_faces(observations)

    assert decisions == []


def test_low_light_upper_candidate_far_from_driver_is_rejected() -> None:
    observations = [
        FaceObservation(ts_ms=1200, x_rel=0.70, y_rel=0.22, width_rel=0.052, confidence=0.84),
        FaceObservation(ts_ms=1400, x_rel=0.70, y_rel=0.22, width_rel=0.052, confidence=0.86),
        FaceObservation(ts_ms=1600, x_rel=0.70, y_rel=0.22, width_rel=0.052, confidence=0.85),
        FaceObservation(ts_ms=1800, x_rel=0.70, y_rel=0.22, width_rel=0.052, confidence=0.84),
        FaceObservation(ts_ms=2000, x_rel=0.70, y_rel=0.22, width_rel=0.052, confidence=0.85),
        FaceObservation(ts_ms=1400, x_rel=0.32, y_rel=0.17, width_rel=0.035, confidence=0.13),
        FaceObservation(ts_ms=1600, x_rel=0.31, y_rel=0.17, width_rel=0.035, confidence=0.14),
        FaceObservation(ts_ms=1800, x_rel=0.30, y_rel=0.17, width_rel=0.035, confidence=0.15),
        FaceObservation(ts_ms=2000, x_rel=0.30, y_rel=0.17, width_rel=0.035, confidence=0.16),
        FaceObservation(ts_ms=2200, x_rel=0.29, y_rel=0.17, width_rel=0.035, confidence=0.13),
    ]

    assert confirm_passenger_faces(observations) == []


def test_two_low_light_upper_candidates_without_visible_passenger_fail_closed() -> None:
    observations = [
        FaceObservation(ts_ms=1200, x_rel=0.70, y_rel=0.22, width_rel=0.052, confidence=0.84),
        FaceObservation(ts_ms=1400, x_rel=0.70, y_rel=0.22, width_rel=0.052, confidence=0.86),
        FaceObservation(ts_ms=1600, x_rel=0.70, y_rel=0.22, width_rel=0.052, confidence=0.85),
        FaceObservation(ts_ms=1800, x_rel=0.70, y_rel=0.22, width_rel=0.052, confidence=0.84),
        FaceObservation(ts_ms=2000, x_rel=0.70, y_rel=0.22, width_rel=0.052, confidence=0.85),
        FaceObservation(ts_ms=1400, x_rel=0.57, y_rel=0.17, width_rel=0.032, confidence=0.12),
        FaceObservation(ts_ms=1600, x_rel=0.57, y_rel=0.17, width_rel=0.032, confidence=0.14),
        FaceObservation(ts_ms=1800, x_rel=0.56, y_rel=0.17, width_rel=0.031, confidence=0.16),
        FaceObservation(ts_ms=2000, x_rel=0.56, y_rel=0.17, width_rel=0.031, confidence=0.13),
        FaceObservation(ts_ms=2200, x_rel=0.56, y_rel=0.17, width_rel=0.031, confidence=0.11),
        FaceObservation(ts_ms=1400, x_rel=0.44, y_rel=0.19, width_rel=0.033, confidence=0.11),
        FaceObservation(ts_ms=1600, x_rel=0.43, y_rel=0.19, width_rel=0.033, confidence=0.13),
        FaceObservation(ts_ms=1800, x_rel=0.43, y_rel=0.19, width_rel=0.033, confidence=0.14),
        FaceObservation(ts_ms=2000, x_rel=0.42, y_rel=0.19, width_rel=0.033, confidence=0.12),
        FaceObservation(ts_ms=2200, x_rel=0.42, y_rel=0.19, width_rel=0.033, confidence=0.11),
    ]

    assert confirm_passenger_faces(observations) == []


def test_low_vehicle_false_face_does_not_make_low_light_candidate_visible() -> None:
    observations = [
        FaceObservation(ts_ms=0, x_rel=0.57, y_rel=0.19, width_rel=0.058, confidence=0.80),
        FaceObservation(ts_ms=200, x_rel=0.57, y_rel=0.19, width_rel=0.058, confidence=0.81),
        FaceObservation(ts_ms=400, x_rel=0.57, y_rel=0.19, width_rel=0.058, confidence=0.82),
        FaceObservation(ts_ms=600, x_rel=0.57, y_rel=0.19, width_rel=0.058, confidence=0.81),
        FaceObservation(ts_ms=800, x_rel=0.57, y_rel=0.19, width_rel=0.058, confidence=0.80),
        FaceObservation(ts_ms=0, x_rel=0.45, y_rel=0.20, width_rel=0.039, confidence=0.11),
        FaceObservation(ts_ms=200, x_rel=0.45, y_rel=0.21, width_rel=0.040, confidence=0.12),
        FaceObservation(ts_ms=400, x_rel=0.46, y_rel=0.21, width_rel=0.040, confidence=0.14),
        FaceObservation(ts_ms=600, x_rel=0.46, y_rel=0.20, width_rel=0.039, confidence=0.13),
        FaceObservation(ts_ms=800, x_rel=0.46, y_rel=0.20, width_rel=0.039, confidence=0.11),
        FaceObservation(ts_ms=1000, x_rel=0.12, y_rel=0.68, width_rel=0.040, confidence=0.30),
        FaceObservation(ts_ms=1200, x_rel=0.12, y_rel=0.67, width_rel=0.040, confidence=0.18),
    ]

    assert confirm_passenger_faces(observations) == []


def test_low_confidence_wide_rear_face_without_strong_visible_pair_fails_closed() -> None:
    observations = [
        FaceObservation(ts_ms=1400, x_rel=0.69, y_rel=0.20, width_rel=0.056, confidence=0.84),
        FaceObservation(ts_ms=1600, x_rel=0.69, y_rel=0.20, width_rel=0.056, confidence=0.85),
        FaceObservation(ts_ms=1800, x_rel=0.69, y_rel=0.20, width_rel=0.056, confidence=0.86),
        FaceObservation(ts_ms=2000, x_rel=0.69, y_rel=0.20, width_rel=0.056, confidence=0.85),
        FaceObservation(ts_ms=2200, x_rel=0.69, y_rel=0.20, width_rel=0.056, confidence=0.84),
        FaceObservation(ts_ms=1600, x_rel=0.56, y_rel=0.17, width_rel=0.041, confidence=0.10),
        FaceObservation(ts_ms=1800, x_rel=0.56, y_rel=0.17, width_rel=0.041, confidence=0.12),
        FaceObservation(ts_ms=2000, x_rel=0.56, y_rel=0.17, width_rel=0.041, confidence=0.21),
        FaceObservation(ts_ms=2200, x_rel=0.56, y_rel=0.17, width_rel=0.041, confidence=0.13),
        FaceObservation(ts_ms=2400, x_rel=0.56, y_rel=0.17, width_rel=0.041, confidence=0.11),
        FaceObservation(ts_ms=5000, x_rel=0.35, y_rel=0.45, width_rel=0.145, confidence=0.12),
        FaceObservation(ts_ms=5200, x_rel=0.35, y_rel=0.45, width_rel=0.145, confidence=0.25),
        FaceObservation(ts_ms=5400, x_rel=0.35, y_rel=0.45, width_rel=0.145, confidence=0.11),
    ]

    decisions = confirm_passenger_faces(observations)

    assert decisions == []


def test_single_low_confidence_rear_candidate_fails_closed() -> None:
    observations = [
        FaceObservation(ts_ms=0, x_rel=0.70, y_rel=0.20, width_rel=0.060, confidence=0.82),
        FaceObservation(ts_ms=200, x_rel=0.70, y_rel=0.20, width_rel=0.060, confidence=0.82),
        FaceObservation(ts_ms=400, x_rel=0.70, y_rel=0.20, width_rel=0.060, confidence=0.82),
        FaceObservation(ts_ms=200, x_rel=0.30, y_rel=0.23, width_rel=0.060, confidence=0.22),
        FaceObservation(ts_ms=400, x_rel=0.31, y_rel=0.23, width_rel=0.060, confidence=0.23),
        FaceObservation(ts_ms=600, x_rel=0.30, y_rel=0.22, width_rel=0.060, confidence=0.24),
    ]

    assert confirm_passenger_faces(observations) == []


def test_wide_rear_passenger_track_is_not_split_into_two_seat_zones() -> None:
    track = _FaceTrack(
        (
        FaceObservation(ts_ms=4400, x_rel=0.78, y_rel=0.19, width_rel=0.050, confidence=0.58),
        FaceObservation(ts_ms=4600, x_rel=0.72, y_rel=0.19, width_rel=0.050, confidence=0.57),
        FaceObservation(ts_ms=4800, x_rel=0.65, y_rel=0.20, width_rel=0.055, confidence=0.50),
        FaceObservation(ts_ms=5000, x_rel=0.57, y_rel=0.22, width_rel=0.065, confidence=0.45),
        FaceObservation(ts_ms=5200, x_rel=0.50, y_rel=0.24, width_rel=0.070, confidence=0.45),
        FaceObservation(ts_ms=5400, x_rel=0.42, y_rel=0.26, width_rel=0.080, confidence=0.50),
        )
    )

    observations = [
        FaceObservation(ts_ms=4000, x_rel=0.58, y_rel=0.20, width_rel=0.055, confidence=0.83),
        FaceObservation(ts_ms=4200, x_rel=0.58, y_rel=0.20, width_rel=0.055, confidence=0.84),
        FaceObservation(ts_ms=4400, x_rel=0.58, y_rel=0.20, width_rel=0.055, confidence=0.85),
        *track.observations,
    ]
    decisions = confirm_passenger_faces(observations)

    assert len(decisions) == 1


def test_scrfd_low_light_candidate_is_limited_to_rear_upper_band() -> None:
    assert _is_scrfd_low_light_candidate_observation(
        FaceObservation(ts_ms=1600, x_rel=0.57, y_rel=0.17, width_rel=0.032, confidence=0.12)
    )
    assert not _is_scrfd_low_light_candidate_observation(
        FaceObservation(ts_ms=1600, x_rel=0.57, y_rel=0.45, width_rel=0.032, confidence=0.30)
    )
    assert not _is_scrfd_low_light_candidate_observation(
        FaceObservation(ts_ms=1600, x_rel=0.93, y_rel=0.17, width_rel=0.032, confidence=0.30)
    )
    assert not _is_scrfd_low_light_candidate_observation(
        FaceObservation(ts_ms=1600, x_rel=0.57, y_rel=0.17, width_rel=0.032, confidence=0.04)
    )


def test_single_terminal_face_after_driver_exit_fails_closed() -> None:
    observations = [
        FaceObservation(ts_ms=4200, x_rel=0.72, y_rel=0.19, width_rel=0.04, confidence=0.82),
        FaceObservation(ts_ms=4400, x_rel=0.69, y_rel=0.23, width_rel=0.05, confidence=0.84),
        FaceObservation(ts_ms=4600, x_rel=0.62, y_rel=0.30, width_rel=0.06, confidence=0.82),
        FaceObservation(ts_ms=4800, x_rel=0.45, y_rel=0.39, width_rel=0.07, confidence=0.70),
        FaceObservation(ts_ms=5200, x_rel=0.32, y_rel=0.42, width_rel=0.12, confidence=0.46),
    ]

    assert confirm_passenger_faces(observations) == []


def test_stable_top_window_false_face_track_is_rejected() -> None:
    observations = [
        FaceObservation(ts_ms=3400, x_rel=0.68, y_rel=0.19, width_rel=0.048, confidence=0.74),
        FaceObservation(ts_ms=3600, x_rel=0.68, y_rel=0.18, width_rel=0.046, confidence=0.83),
        FaceObservation(ts_ms=3800, x_rel=0.69, y_rel=0.18, width_rel=0.046, confidence=0.81),
        FaceObservation(ts_ms=4000, x_rel=0.70, y_rel=0.18, width_rel=0.047, confidence=0.77),
        FaceObservation(ts_ms=3400, x_rel=0.59, y_rel=0.14, width_rel=0.035, confidence=0.33, source="scrfd_low_light"),
        FaceObservation(ts_ms=3600, x_rel=0.60, y_rel=0.14, width_rel=0.039, confidence=0.82, source="scrfd_low_light"),
        FaceObservation(ts_ms=3800, x_rel=0.60, y_rel=0.13, width_rel=0.036, confidence=0.60, source="scrfd_low_light"),
        FaceObservation(ts_ms=4000, x_rel=0.62, y_rel=0.13, width_rel=0.032, confidence=0.28, source="scrfd_low_light"),
    ]

    assert confirm_passenger_faces(observations) == []


def test_yolo_upper_rear_track_without_standard_passenger_can_emit_single_label() -> None:
    observations = [
        FaceObservation(ts_ms=1600, x_rel=0.70, y_rel=0.20, width_rel=0.050, confidence=0.84, source="yolo_face"),
        FaceObservation(ts_ms=1800, x_rel=0.70, y_rel=0.20, width_rel=0.050, confidence=0.84, source="yolo_face"),
        FaceObservation(ts_ms=2000, x_rel=0.70, y_rel=0.20, width_rel=0.050, confidence=0.84, source="yolo_face"),
        FaceObservation(ts_ms=2200, x_rel=0.70, y_rel=0.20, width_rel=0.050, confidence=0.84, source="yolo_face"),
        FaceObservation(ts_ms=2400, x_rel=0.62, y_rel=0.13, width_rel=0.032, confidence=0.77, source="yolo_face"),
        FaceObservation(ts_ms=2600, x_rel=0.62, y_rel=0.13, width_rel=0.032, confidence=0.72, source="yolo_face"),
        FaceObservation(ts_ms=2800, x_rel=0.62, y_rel=0.13, width_rel=0.032, confidence=0.68, source="yolo_face"),
        FaceObservation(ts_ms=3000, x_rel=0.62, y_rel=0.13, width_rel=0.032, confidence=0.66, source="yolo_face"),
    ]

    decisions = confirm_passenger_faces(observations)

    assert [decision.label for decision in decisions] == ["passenger:rear_left"]
    assert decisions[0].first_ts_ms == 2600


def test_enhanced_only_face_track_does_not_count_as_visible_passenger_support() -> None:
    observations = [
        FaceObservation(ts_ms=0, x_rel=0.70, y_rel=0.22, width_rel=0.052, confidence=0.86, source="yolo_face"),
        FaceObservation(ts_ms=200, x_rel=0.70, y_rel=0.22, width_rel=0.052, confidence=0.86, source="yolo_face"),
        FaceObservation(ts_ms=400, x_rel=0.70, y_rel=0.22, width_rel=0.052, confidence=0.86, source="yolo_face"),
        FaceObservation(
            ts_ms=800,
            x_rel=0.42,
            y_rel=0.24,
            width_rel=0.045,
            confidence=0.34,
            source="yolo_face_enhanced",
        ),
        FaceObservation(
            ts_ms=1000,
            x_rel=0.43,
            y_rel=0.24,
            width_rel=0.045,
            confidence=0.33,
            source="yolo_face_enhanced",
        ),
    ]

    decisions = confirm_passenger_faces(observations)

    assert decisions == []


def test_single_enhanced_upper_rear_face_can_complete_second_passenger() -> None:
    observations = [
        FaceObservation(ts_ms=0, x_rel=0.72, y_rel=0.20, width_rel=0.050, confidence=0.88, source="yolo_face"),
        FaceObservation(ts_ms=1200, x_rel=0.72, y_rel=0.20, width_rel=0.050, confidence=0.88, source="yolo_face"),
        FaceObservation(ts_ms=2400, x_rel=0.72, y_rel=0.21, width_rel=0.049, confidence=0.87, source="yolo_face"),
        FaceObservation(ts_ms=3600, x_rel=0.74, y_rel=0.21, width_rel=0.044, confidence=0.89, source="yolo_face"),
        FaceObservation(
            ts_ms=3800,
            x_rel=0.647,
            y_rel=0.136,
            width_rel=0.031,
            confidence=0.446,
            source="yolo_face_enhanced",
        ),
        FaceObservation(ts_ms=5200, x_rel=0.35, y_rel=0.455, width_rel=0.095, confidence=0.48, source="yolo_face_enhanced"),
        FaceObservation(ts_ms=5800, x_rel=0.35, y_rel=0.455, width_rel=0.095, confidence=0.75, source="yolo_face"),
    ]

    decisions = confirm_passenger_faces(observations)

    assert [decision.label for decision in decisions] == [
        "passenger:rear_left",
        "passenger:rear_right",
    ]
    assert {decision.first_ts_ms for decision in decisions} == {3800, 5200}


def test_visible_exit_passenger_is_preferred_over_low_light_support_track() -> None:
    observations = [
        FaceObservation(ts_ms=0, x_rel=0.72, y_rel=0.20, width_rel=0.050, confidence=0.88, source="yolo_face"),
        FaceObservation(ts_ms=1200, x_rel=0.72, y_rel=0.20, width_rel=0.050, confidence=0.88, source="yolo_face"),
        FaceObservation(ts_ms=2400, x_rel=0.72, y_rel=0.21, width_rel=0.049, confidence=0.87, source="yolo_face"),
        FaceObservation(ts_ms=3600, x_rel=0.74, y_rel=0.21, width_rel=0.044, confidence=0.89, source="yolo_face"),
        FaceObservation(ts_ms=0, x_rel=0.42, y_rel=0.16, width_rel=0.049, confidence=0.09, source="scrfd_low_light"),
        FaceObservation(ts_ms=200, x_rel=0.42, y_rel=0.16, width_rel=0.049, confidence=0.09, source="scrfd_low_light"),
        FaceObservation(ts_ms=400, x_rel=0.42, y_rel=0.16, width_rel=0.049, confidence=0.09, source="scrfd_low_light"),
        FaceObservation(ts_ms=800, x_rel=0.42, y_rel=0.16, width_rel=0.049, confidence=0.09, source="scrfd_low_light"),
        FaceObservation(ts_ms=1200, x_rel=0.42, y_rel=0.16, width_rel=0.049, confidence=0.09, source="scrfd_low_light"),
        FaceObservation(
            ts_ms=3800,
            x_rel=0.647,
            y_rel=0.136,
            width_rel=0.031,
            confidence=0.446,
            source="yolo_face_enhanced",
        ),
        FaceObservation(ts_ms=5200, x_rel=0.35, y_rel=0.455, width_rel=0.095, confidence=0.48, source="yolo_face_enhanced"),
        FaceObservation(ts_ms=5800, x_rel=0.35, y_rel=0.455, width_rel=0.095, confidence=0.75, source="yolo_face"),
    ]

    decisions = confirm_passenger_faces(observations)

    assert [decision.label for decision in decisions] == [
        "passenger:rear_left",
        "passenger:rear_right",
    ]
    assert {decision.first_ts_ms for decision in decisions} == {3800, 5200}
    assert min(decision.confidence for decision in decisions) >= 0.44


def test_single_raw_yolo_face_with_enhanced_support_fails_closed() -> None:
    observations = [
        FaceObservation(ts_ms=0, x_rel=0.70, y_rel=0.22, width_rel=0.052, confidence=0.86, source="yolo_face"),
        FaceObservation(ts_ms=200, x_rel=0.70, y_rel=0.22, width_rel=0.052, confidence=0.86, source="yolo_face"),
        FaceObservation(ts_ms=400, x_rel=0.70, y_rel=0.22, width_rel=0.052, confidence=0.86, source="yolo_face"),
        FaceObservation(ts_ms=800, x_rel=0.42, y_rel=0.24, width_rel=0.045, confidence=0.46, source="yolo_face"),
        FaceObservation(
            ts_ms=1000,
            x_rel=0.43,
            y_rel=0.24,
            width_rel=0.045,
            confidence=0.33,
            source="yolo_face_enhanced",
        ),
    ]

    assert confirm_passenger_faces(observations) == []


def test_yolo_upper_rear_track_is_kept_when_late_rear_passenger_exists() -> None:
    observations = [
        FaceObservation(ts_ms=1600, x_rel=0.70, y_rel=0.20, width_rel=0.050, confidence=0.84, source="yolo_face"),
        FaceObservation(ts_ms=1800, x_rel=0.70, y_rel=0.20, width_rel=0.050, confidence=0.84, source="yolo_face"),
        FaceObservation(ts_ms=2000, x_rel=0.70, y_rel=0.20, width_rel=0.050, confidence=0.84, source="yolo_face"),
        FaceObservation(ts_ms=2200, x_rel=0.70, y_rel=0.20, width_rel=0.050, confidence=0.84, source="yolo_face"),
        FaceObservation(ts_ms=2400, x_rel=0.62, y_rel=0.13, width_rel=0.032, confidence=0.77, source="yolo_face"),
        FaceObservation(ts_ms=2600, x_rel=0.62, y_rel=0.13, width_rel=0.032, confidence=0.72, source="yolo_face"),
        FaceObservation(ts_ms=2800, x_rel=0.62, y_rel=0.13, width_rel=0.032, confidence=0.68, source="yolo_face"),
        FaceObservation(ts_ms=3000, x_rel=0.62, y_rel=0.13, width_rel=0.032, confidence=0.66, source="yolo_face"),
        FaceObservation(ts_ms=4800, x_rel=0.30, y_rel=0.41, width_rel=0.120, confidence=0.78, source="yolo_face"),
        FaceObservation(ts_ms=5000, x_rel=0.30, y_rel=0.41, width_rel=0.120, confidence=0.79, source="yolo_face"),
    ]

    decisions = confirm_passenger_faces(observations)

    assert [decision.label for decision in decisions] == [
        "passenger:rear_left",
        "passenger:rear_right",
    ]
    assert {decision.first_ts_ms for decision in decisions} == {2600, 4800}


def test_weak_separated_upper_rear_track_is_not_promoted_to_second_passenger() -> None:
    observations = [
        FaceObservation(ts_ms=0, x_rel=0.68, y_rel=0.20, width_rel=0.053, confidence=0.88, source="yolo_face"),
        FaceObservation(ts_ms=3000, x_rel=0.70, y_rel=0.19, width_rel=0.046, confidence=0.88, source="yolo_face"),
        FaceObservation(ts_ms=3200, x_rel=0.70, y_rel=0.20, width_rel=0.046, confidence=0.88, source="yolo_face"),
        FaceObservation(ts_ms=3400, x_rel=0.69, y_rel=0.19, width_rel=0.045, confidence=0.89, source="yolo_face"),
        FaceObservation(ts_ms=4200, x_rel=0.61, y_rel=0.22, width_rel=0.044, confidence=0.87, source="yolo_face"),
        FaceObservation(ts_ms=4400, x_rel=0.56, y_rel=0.25, width_rel=0.049, confidence=0.87, source="yolo_face"),
        FaceObservation(ts_ms=4600, x_rel=0.49, y_rel=0.27, width_rel=0.055, confidence=0.86, source="yolo_face"),
        FaceObservation(ts_ms=4800, x_rel=0.41, y_rel=0.30, width_rel=0.059, confidence=0.88, source="yolo_face"),
        FaceObservation(ts_ms=5000, x_rel=0.31, y_rel=0.34, width_rel=0.065, confidence=0.87, source="yolo_face"),
        FaceObservation(ts_ms=3000, x_rel=0.61, y_rel=0.13, width_rel=0.029, confidence=0.15, source="scrfd_low_light"),
        FaceObservation(ts_ms=3200, x_rel=0.62, y_rel=0.13, width_rel=0.036, confidence=0.68, source="yolo_face"),
        FaceObservation(ts_ms=3400, x_rel=0.62, y_rel=0.13, width_rel=0.035, confidence=0.76, source="yolo_face"),
        FaceObservation(ts_ms=4200, x_rel=0.82, y_rel=0.15, width_rel=0.037, confidence=0.30, source="scrfd_low_light"),
        FaceObservation(ts_ms=4400, x_rel=0.79, y_rel=0.17, width_rel=0.045, confidence=0.39, source="scrfd_low_light"),
        FaceObservation(ts_ms=4600, x_rel=0.76, y_rel=0.18, width_rel=0.054, confidence=0.31, source="yolo_face"),
        FaceObservation(ts_ms=4800, x_rel=0.72, y_rel=0.19, width_rel=0.057, confidence=0.53, source="scrfd_low_light"),
        FaceObservation(ts_ms=5000, x_rel=0.67, y_rel=0.21, width_rel=0.050, confidence=0.32, source="scrfd_low_light"),
        FaceObservation(ts_ms=5400, x_rel=0.50, y_rel=0.24, width_rel=0.057, confidence=0.78, source="yolo_face"),
    ]

    decisions = confirm_passenger_faces(observations)

    assert [decision.label for decision in decisions] == ["passenger:rear_left"]


def test_weak_rear_window_passenger_track_fails_closed() -> None:
    observations = [
        FaceObservation(ts_ms=0, x_rel=0.63, y_rel=0.22, width_rel=0.050, confidence=0.86, source="yolo_face"),
        FaceObservation(ts_ms=200, x_rel=0.63, y_rel=0.22, width_rel=0.050, confidence=0.86, source="yolo_face"),
        FaceObservation(ts_ms=400, x_rel=0.63, y_rel=0.22, width_rel=0.050, confidence=0.86, source="yolo_face"),
        FaceObservation(ts_ms=600, x_rel=0.63, y_rel=0.22, width_rel=0.050, confidence=0.86, source="yolo_face"),
        FaceObservation(ts_ms=4200, x_rel=0.72, y_rel=0.19, width_rel=0.052, confidence=0.30, source="scrfd_low_light"),
        FaceObservation(ts_ms=4400, x_rel=0.72, y_rel=0.19, width_rel=0.052, confidence=0.46, source="yolo_face"),
        FaceObservation(ts_ms=4600, x_rel=0.72, y_rel=0.19, width_rel=0.052, confidence=0.36, source="yolo_face"),
        FaceObservation(ts_ms=4800, x_rel=0.72, y_rel=0.19, width_rel=0.052, confidence=0.29, source="scrfd_low_light"),
    ]

    assert confirm_passenger_faces(observations) == []


def test_low_light_rear_support_does_not_emit_without_visible_passenger_context() -> None:
    observations = [
        FaceObservation(ts_ms=0, x_rel=0.70, y_rel=0.21, width_rel=0.052, confidence=0.86, source="yolo_face"),
        FaceObservation(ts_ms=200, x_rel=0.70, y_rel=0.21, width_rel=0.052, confidence=0.86, source="yolo_face"),
        FaceObservation(ts_ms=400, x_rel=0.70, y_rel=0.21, width_rel=0.052, confidence=0.86, source="yolo_face"),
        FaceObservation(ts_ms=600, x_rel=0.70, y_rel=0.21, width_rel=0.052, confidence=0.86, source="yolo_face"),
        FaceObservation(ts_ms=0, x_rel=0.41, y_rel=0.20, width_rel=0.052, confidence=0.10, source="scrfd_low_light"),
        FaceObservation(ts_ms=200, x_rel=0.42, y_rel=0.20, width_rel=0.052, confidence=0.11, source="scrfd_low_light"),
        FaceObservation(ts_ms=400, x_rel=0.41, y_rel=0.20, width_rel=0.052, confidence=0.10, source="scrfd_low_light"),
        FaceObservation(ts_ms=600, x_rel=0.42, y_rel=0.20, width_rel=0.052, confidence=0.11, source="scrfd_low_light"),
        FaceObservation(ts_ms=800, x_rel=0.41, y_rel=0.20, width_rel=0.052, confidence=0.10, source="scrfd_low_light"),
    ]

    assert confirm_passenger_faces(observations) == []


def test_low_light_rear_support_does_not_emit_second_rear_passenger_with_visible_context() -> None:
    observations = [
        FaceObservation(ts_ms=0, x_rel=0.72, y_rel=0.20, width_rel=0.054, confidence=0.88, source="yolo_face"),
        FaceObservation(ts_ms=200, x_rel=0.72, y_rel=0.20, width_rel=0.054, confidence=0.87, source="yolo_face"),
        FaceObservation(ts_ms=400, x_rel=0.72, y_rel=0.20, width_rel=0.054, confidence=0.87, source="yolo_face"),
        FaceObservation(ts_ms=600, x_rel=0.72, y_rel=0.20, width_rel=0.054, confidence=0.87, source="yolo_face"),
        FaceObservation(ts_ms=1200, x_rel=0.34, y_rel=0.40, width_rel=0.095, confidence=0.82, source="yolo_face"),
        FaceObservation(ts_ms=1400, x_rel=0.34, y_rel=0.40, width_rel=0.095, confidence=0.83, source="yolo_face"),
        FaceObservation(ts_ms=0, x_rel=0.58, y_rel=0.22, width_rel=0.060, confidence=0.09, source="scrfd_low_light"),
        FaceObservation(ts_ms=200, x_rel=0.59, y_rel=0.22, width_rel=0.060, confidence=0.10, source="scrfd_low_light"),
        FaceObservation(ts_ms=400, x_rel=0.59, y_rel=0.22, width_rel=0.060, confidence=0.09, source="scrfd_low_light"),
        FaceObservation(ts_ms=600, x_rel=0.58, y_rel=0.22, width_rel=0.060, confidence=0.10, source="scrfd_low_light"),
        FaceObservation(ts_ms=800, x_rel=0.59, y_rel=0.22, width_rel=0.060, confidence=0.09, source="scrfd_low_light"),
    ]

    decisions = confirm_passenger_faces(observations)

    assert [decision.label for decision in decisions] == ["passenger:rear_right"]


def test_drifting_low_light_support_only_keeps_front_exit_visible_passenger() -> None:
    observations = [
        FaceObservation(ts_ms=0, x_rel=0.72, y_rel=0.20, width_rel=0.050, confidence=0.88, source="yolo_face"),
        FaceObservation(ts_ms=1000, x_rel=0.72, y_rel=0.20, width_rel=0.050, confidence=0.88, source="yolo_face"),
        FaceObservation(ts_ms=2200, x_rel=0.71, y_rel=0.21, width_rel=0.050, confidence=0.87, source="yolo_face"),
        FaceObservation(ts_ms=3600, x_rel=0.69, y_rel=0.22, width_rel=0.050, confidence=0.87, source="yolo_face"),
        FaceObservation(ts_ms=4800, x_rel=0.64, y_rel=0.25, width_rel=0.048, confidence=0.86, source="yolo_face"),
        FaceObservation(ts_ms=0, x_rel=0.58, y_rel=0.18, width_rel=0.048, confidence=0.08, source="scrfd_low_light"),
        FaceObservation(ts_ms=200, x_rel=0.53, y_rel=0.17, width_rel=0.048, confidence=0.09, source="scrfd_low_light"),
        FaceObservation(ts_ms=400, x_rel=0.49, y_rel=0.17, width_rel=0.048, confidence=0.08, source="scrfd_low_light"),
        FaceObservation(ts_ms=800, x_rel=0.45, y_rel=0.16, width_rel=0.048, confidence=0.09, source="scrfd_low_light"),
        FaceObservation(ts_ms=1200, x_rel=0.42, y_rel=0.16, width_rel=0.048, confidence=0.09, source="scrfd_low_light"),
        FaceObservation(ts_ms=5200, x_rel=0.43, y_rel=0.47, width_rel=0.060, confidence=0.48, source="yolo_face_enhanced"),
        FaceObservation(ts_ms=5800, x_rel=0.27, y_rel=0.44, width_rel=0.130, confidence=0.75, source="yolo_face"),
    ]

    decisions = confirm_passenger_faces(observations)

    assert [decision.label for decision in decisions] == ["passenger:rear_right"]


def test_long_mixed_visible_rear_track_survives_low_average_confidence() -> None:
    observations = [
        FaceObservation(ts_ms=200, x_rel=0.68, y_rel=0.20, width_rel=0.058, confidence=0.88, source="yolo_face"),
        FaceObservation(ts_ms=800, x_rel=0.68, y_rel=0.20, width_rel=0.058, confidence=0.88, source="yolo_face"),
        FaceObservation(ts_ms=1400, x_rel=0.67, y_rel=0.20, width_rel=0.058, confidence=0.87, source="yolo_face"),
        FaceObservation(ts_ms=2200, x_rel=0.66, y_rel=0.20, width_rel=0.058, confidence=0.86, source="yolo_face"),
        FaceObservation(ts_ms=0, x_rel=0.45, y_rel=0.18, width_rel=0.052, confidence=0.08, source="scrfd_low_light"),
        FaceObservation(ts_ms=400, x_rel=0.46, y_rel=0.17, width_rel=0.052, confidence=0.09, source="scrfd_low_light"),
        FaceObservation(ts_ms=800, x_rel=0.46, y_rel=0.17, width_rel=0.052, confidence=0.08, source="scrfd_low_light"),
        FaceObservation(ts_ms=1200, x_rel=0.46, y_rel=0.17, width_rel=0.052, confidence=0.10, source="scrfd_low_light"),
        FaceObservation(ts_ms=1600, x_rel=0.46, y_rel=0.17, width_rel=0.052, confidence=0.12, source="scrfd_low_light"),
        FaceObservation(ts_ms=2000, x_rel=0.46, y_rel=0.17, width_rel=0.052, confidence=0.15, source="scrfd_low_light"),
        FaceObservation(ts_ms=2400, x_rel=0.46, y_rel=0.17, width_rel=0.052, confidence=0.70, source="yolo_face"),
        FaceObservation(ts_ms=2800, x_rel=0.46, y_rel=0.17, width_rel=0.052, confidence=0.68, source="yolo_face"),
    ]

    decisions = confirm_passenger_faces(observations)

    assert [decision.label for decision in decisions] == ["passenger:rear_right"]


def test_tiny_low_confidence_upper_rear_window_track_fails_closed() -> None:
    observations = [
        FaceObservation(ts_ms=0, x_rel=0.70, y_rel=0.22, width_rel=0.052, confidence=0.86, source="yolo_face"),
        FaceObservation(ts_ms=200, x_rel=0.70, y_rel=0.22, width_rel=0.052, confidence=0.86, source="yolo_face"),
        FaceObservation(ts_ms=400, x_rel=0.70, y_rel=0.22, width_rel=0.052, confidence=0.86, source="yolo_face"),
        FaceObservation(ts_ms=600, x_rel=0.70, y_rel=0.22, width_rel=0.052, confidence=0.86, source="yolo_face"),
        FaceObservation(ts_ms=3400, x_rel=0.586, y_rel=0.138, width_rel=0.038, confidence=0.360, source="yolo_face"),
        FaceObservation(ts_ms=3600, x_rel=0.598, y_rel=0.140, width_rel=0.039, confidence=0.769, source="yolo_face"),
        FaceObservation(ts_ms=3800, x_rel=0.600, y_rel=0.129, width_rel=0.038, confidence=0.476, source="yolo_face"),
        FaceObservation(ts_ms=4000, x_rel=0.617, y_rel=0.125, width_rel=0.036, confidence=0.383, source="scrfd_low_light"),
        FaceObservation(ts_ms=4200, x_rel=0.651, y_rel=0.137, width_rel=0.030, confidence=0.346, source="scrfd_low_light"),
    ]

    assert confirm_passenger_faces(observations) == []


def test_fragmented_driver_like_exit_phase_fails_closed() -> None:
    observations = [
        FaceObservation(ts_ms=0, x_rel=0.72, y_rel=0.20, width_rel=0.054, confidence=0.88, source="yolo_face"),
        FaceObservation(ts_ms=200, x_rel=0.72, y_rel=0.20, width_rel=0.054, confidence=0.87, source="yolo_face"),
        FaceObservation(ts_ms=400, x_rel=0.72, y_rel=0.20, width_rel=0.054, confidence=0.87, source="yolo_face"),
        FaceObservation(ts_ms=600, x_rel=0.72, y_rel=0.20, width_rel=0.054, confidence=0.87, source="yolo_face"),
        FaceObservation(ts_ms=4000, x_rel=0.72, y_rel=0.23, width_rel=0.042, confidence=0.89, source="yolo_face"),
        FaceObservation(ts_ms=4200, x_rel=0.64, y_rel=0.25, width_rel=0.045, confidence=0.89, source="yolo_face"),
        FaceObservation(ts_ms=4400, x_rel=0.63, y_rel=0.27, width_rel=0.042, confidence=0.88, source="yolo_face"),
        FaceObservation(ts_ms=4600, x_rel=0.57, y_rel=0.30, width_rel=0.042, confidence=0.87, source="yolo_face"),
        FaceObservation(ts_ms=4800, x_rel=0.50, y_rel=0.34, width_rel=0.036, confidence=0.62, source="yolo_face"),
        FaceObservation(ts_ms=0, x_rel=0.59, y_rel=0.22, width_rel=0.060, confidence=0.09, source="scrfd_low_light"),
        FaceObservation(ts_ms=200, x_rel=0.59, y_rel=0.22, width_rel=0.060, confidence=0.09, source="scrfd_low_light"),
        FaceObservation(ts_ms=400, x_rel=0.59, y_rel=0.22, width_rel=0.060, confidence=0.09, source="scrfd_low_light"),
        FaceObservation(ts_ms=600, x_rel=0.59, y_rel=0.22, width_rel=0.060, confidence=0.09, source="scrfd_low_light"),
        FaceObservation(ts_ms=800, x_rel=0.59, y_rel=0.22, width_rel=0.060, confidence=0.09, source="scrfd_low_light"),
        FaceObservation(ts_ms=5600, x_rel=0.43, y_rel=0.37, width_rel=0.096, confidence=0.89, source="yolo_face"),
        FaceObservation(ts_ms=5800, x_rel=0.27, y_rel=0.44, width_rel=0.130, confidence=0.68, source="yolo_face"),
    ]

    decisions = confirm_passenger_faces(observations)

    assert decisions == []


def test_front_seat_driver_exit_face_still_fails_closed() -> None:
    observations = [
        FaceObservation(ts_ms=0, x_rel=0.63, y_rel=0.22, width_rel=0.050, confidence=0.86, source="yolo_face"),
        FaceObservation(ts_ms=200, x_rel=0.63, y_rel=0.22, width_rel=0.050, confidence=0.86, source="yolo_face"),
        FaceObservation(ts_ms=400, x_rel=0.63, y_rel=0.22, width_rel=0.050, confidence=0.86, source="yolo_face"),
        FaceObservation(ts_ms=600, x_rel=0.63, y_rel=0.22, width_rel=0.050, confidence=0.86, source="yolo_face"),
        FaceObservation(ts_ms=4400, x_rel=0.63, y_rel=0.22, width_rel=0.050, confidence=0.86, source="yolo_face"),
        FaceObservation(ts_ms=4600, x_rel=0.63, y_rel=0.22, width_rel=0.050, confidence=0.86, source="yolo_face"),
        FaceObservation(ts_ms=4800, x_rel=0.63, y_rel=0.22, width_rel=0.050, confidence=0.86, source="yolo_face"),
        FaceObservation(ts_ms=5200, x_rel=0.18, y_rel=0.34, width_rel=0.110, confidence=0.83, source="yolo_face"),
        FaceObservation(ts_ms=5800, x_rel=0.18, y_rel=0.34, width_rel=0.110, confidence=0.83, source="yolo_face"),
    ]

    assert confirm_passenger_faces(observations) == []


def test_clipped_vehicle_driver_exit_face_fails_closed() -> None:
    observations = [
        FaceObservation(ts_ms=0, x_rel=0.70, y_rel=0.21, width_rel=0.048, confidence=0.88, source="yolo_face"),
        FaceObservation(ts_ms=200, x_rel=0.70, y_rel=0.21, width_rel=0.048, confidence=0.88, source="yolo_face"),
        FaceObservation(ts_ms=400, x_rel=0.70, y_rel=0.21, width_rel=0.048, confidence=0.88, source="yolo_face"),
        FaceObservation(ts_ms=600, x_rel=0.70, y_rel=0.21, width_rel=0.048, confidence=0.88, source="yolo_face"),
        FaceObservation(ts_ms=5200, x_rel=0.43, y_rel=0.48, width_rel=0.059, confidence=0.48, source="yolo_face_enhanced"),
        FaceObservation(ts_ms=5800, x_rel=0.27, y_rel=0.44, width_rel=0.132, confidence=0.75, source="yolo_face"),
    ]

    assert confirm_passenger_faces(observations) == []


def test_fragmented_driver_track_is_not_reclassified_as_passenger() -> None:
    observations = [
        FaceObservation(ts_ms=16800, x_rel=0.702, y_rel=0.207, width_rel=0.056, confidence=0.136, source="scrfd_low_light"),
        FaceObservation(ts_ms=17000, x_rel=0.687, y_rel=0.206, width_rel=0.050, confidence=0.620, source="scrfd_low_light"),
        FaceObservation(ts_ms=17400, x_rel=0.714, y_rel=0.226, width_rel=0.026, confidence=0.168, source="scrfd_low_light"),
        FaceObservation(ts_ms=17600, x_rel=0.696, y_rel=0.215, width_rel=0.041, confidence=0.737, source="yolo_face"),
        FaceObservation(ts_ms=17800, x_rel=0.708, y_rel=0.193, width_rel=0.036, confidence=0.227, source="scrfd_low_light"),
        FaceObservation(ts_ms=18400, x_rel=0.719, y_rel=0.180, width_rel=0.057, confidence=0.366, source="yolo_face"),
        FaceObservation(ts_ms=18600, x_rel=0.715, y_rel=0.170, width_rel=0.060, confidence=0.530, source="yolo_face"),
        FaceObservation(ts_ms=18800, x_rel=0.716, y_rel=0.256, width_rel=0.057, confidence=0.088, source="scrfd_low_light"),
        FaceObservation(ts_ms=17000, x_rel=0.482, y_rel=0.188, width_rel=0.052, confidence=0.077, source="scrfd_low_light"),
        FaceObservation(ts_ms=17200, x_rel=0.507, y_rel=0.236, width_rel=0.041, confidence=0.146, source="scrfd_low_light"),
        FaceObservation(ts_ms=17600, x_rel=0.491, y_rel=0.186, width_rel=0.036, confidence=0.176, source="scrfd_low_light"),
        FaceObservation(ts_ms=17800, x_rel=0.486, y_rel=0.178, width_rel=0.031, confidence=0.085, source="scrfd_low_light"),
        FaceObservation(ts_ms=18200, x_rel=0.491, y_rel=0.185, width_rel=0.028, confidence=0.069, source="scrfd_low_light"),
        FaceObservation(ts_ms=18400, x_rel=0.515, y_rel=0.247, width_rel=0.054, confidence=0.083, source="scrfd_low_light"),
        FaceObservation(ts_ms=18800, x_rel=0.425, y_rel=0.233, width_rel=0.056, confidence=0.053, source="scrfd_low_light"),
        FaceObservation(ts_ms=19200, x_rel=0.364, y_rel=0.209, width_rel=0.045, confidence=0.075, source="scrfd_low_light"),
        FaceObservation(ts_ms=19800, x_rel=0.200, y_rel=0.199, width_rel=0.112, confidence=0.854, source="yolo_face"),
        FaceObservation(ts_ms=19200, x_rel=0.632, y_rel=0.163, width_rel=0.069, confidence=0.841, source="yolo_face"),
        FaceObservation(ts_ms=19400, x_rel=0.586, y_rel=0.150, width_rel=0.085, confidence=0.888, source="yolo_face"),
        FaceObservation(ts_ms=19600, x_rel=0.490, y_rel=0.148, width_rel=0.112, confidence=0.888, source="yolo_face"),
    ]

    assert confirm_passenger_faces(observations) == []


def test_short_two_frame_false_face_track_is_rejected() -> None:
    observations = [
        FaceObservation(ts_ms=5000, x_rel=0.56, y_rel=0.18, width_rel=0.062, confidence=0.75),
        FaceObservation(ts_ms=5200, x_rel=0.56, y_rel=0.19, width_rel=0.060, confidence=0.82),
        FaceObservation(ts_ms=5000, x_rel=0.27, y_rel=0.22, width_rel=0.081, confidence=0.40),
        FaceObservation(ts_ms=5200, x_rel=0.27, y_rel=0.22, width_rel=0.077, confidence=0.50),
    ]

    assert confirm_passenger_faces(observations) == []


def test_face_search_roi_uses_cabin_region_when_vehicle_is_clipped() -> None:
    roi = _face_search_roi(
        BoundingBox(x_min=0, y_min=100, x_max=500, y_max=600),
        (720, 1280, 3),
        BoundingBox,
    )

    assert roi == BoundingBox(x_min=0, y_min=100, x_max=530, y_max=460)


def test_face_observation_preserves_relative_bbox_corners() -> None:
    observation = _face_to_observation(
        BoundingBox(x_min=20, y_min=30, x_max=60, y_max=70),
        BoundingBox(x_min=10, y_min=20, x_max=110, y_max=120),
        0.9,
        ts_ms=123,
        source="yolo_face",
    )

    assert observation is not None
    assert observation.x_rel == 0.3
    assert observation.y_rel == 0.3
    assert observation.width_rel == 0.4
    assert observation.x_min_rel == 0.1
    assert observation.y_min_rel == 0.1
    assert observation.x_max_rel == 0.5
    assert observation.y_max_rel == 0.5


def test_passenger_selector_default_sampling_keeps_exit_phase_face_continuity() -> None:
    default_interval = inspect.signature(run_passenger_selector).parameters["sample_interval_s"].default

    assert default_interval == 0.2


def test_frame_index_conversion_avoids_msec_seek_dependency() -> None:
    assert _frame_index_for_timestamp(0, 50.0) == 0
    assert _frame_index_for_timestamp(3400, 50.0) == 170
    assert _frame_index_for_timestamp(5800, 50.0) == 290


def test_track_hint_sampling_preserves_each_scene_identity() -> None:
    hints = [
        VehicleTrackHint(ts_ms=ts_ms, track_id=track_id, bbox_xyxy=(0, 0, 100, 100))
        for track_id, base in (("1", 1000), ("8", 9000))
        for ts_ms in (base, base + 100, base + 200, base + 300)
    ]

    assert _sample_track_hint_timestamps(hints, sample_interval_s=0.2, max_samples=20) == [
        1000,
        1200,
        9000,
        9200,
    ]


def test_best_visibility_timestamp_uses_largest_unclipped_vehicle_view() -> None:
    hints = [
        VehicleTrackHint(ts_ms=1000, track_id="1", bbox_xyxy=(200, 100, 500, 400)),
        VehicleTrackHint(ts_ms=1600, track_id="1", bbox_xyxy=(160, 90, 550, 430)),
        VehicleTrackHint(ts_ms=1800, track_id="1", bbox_xyxy=(120, 80, 600, 460)),
        VehicleTrackHint(ts_ms=2200, track_id="1", bbox_xyxy=(0, 60, 640, 480)),
    ]

    selected = _best_visibility_timestamps_by_track(
        hints,
        frame_width=640,
        frame_height=480,
    )

    assert selected == {"1": 1800}


def test_rear_occupancy_prior_fills_missing_primary_track_fragments() -> None:
    decisions = {
        "1": [PassengerSeatDecision("passenger:rear_right", 4, 0.75, 1000)],
        "2": [PassengerSeatDecision("passenger:rear_right", 5, 0.81, 3000)],
    }

    propagated = _apply_rear_occupancy_prior(
        decisions,
        preferred_rear_timestamps={"1": 1600, "2": 3600, "3": 5600},
    )

    assert [decision.label for decision in propagated["3"]] == ["passenger:rear_right"]
    assert propagated["3"][0].event_ts_ms == 5600
    assert propagated["3"][0].confidence == 0.6396
    assert decisions.keys() == {"1", "2"}


def test_rear_occupancy_prior_normalizes_late_single_seat_perspective_flip() -> None:
    decisions = {
        "1": [PassengerSeatDecision("passenger:rear_right", 4, 0.75, 1000)],
        "2": [PassengerSeatDecision("passenger:rear_right", 5, 0.81, 3000)],
        "3": [PassengerSeatDecision("passenger:rear_left", 2, 0.45, 5000)],
    }

    propagated = _apply_rear_occupancy_prior(
        decisions,
        preferred_rear_timestamps={"1": 1600, "2": 3600, "3": 5600},
    )

    assert [decision.label for decision in propagated["3"]] == ["passenger:rear_right"]


def test_rear_occupancy_prior_uses_earliest_repeated_seat_as_reference() -> None:
    decisions = {
        "1": [PassengerSeatDecision("passenger:rear_right", 4, 0.75, 1000)],
        "2": [PassengerSeatDecision("passenger:rear_right", 5, 0.81, 3000)],
        "3": [PassengerSeatDecision("passenger:rear_left", 4, 0.90, 5000)],
        "4": [PassengerSeatDecision("passenger:rear_left", 5, 0.92, 7000)],
    }

    propagated = _apply_rear_occupancy_prior(
        decisions,
        preferred_rear_timestamps={"1": 1600, "2": 3600, "3": 5600, "4": 7600, "5": 9600},
    )

    assert all(
        [decision.label for decision in propagated[track_id]] == ["passenger:rear_right"]
        for track_id in ("1", "2", "3", "4", "5")
    )


def test_rear_occupancy_prior_accepts_cross_view_seat_flip_as_presence_support() -> None:
    decisions = {
        "1": [PassengerSeatDecision("passenger:rear_right", 4, 0.78, 1000)],
        "2": [PassengerSeatDecision("passenger:rear_left", 4, 0.82, 3000)],
    }

    propagated = _apply_rear_occupancy_prior(
        decisions,
        preferred_rear_timestamps={"1": 1600, "2": 3600, "3": 5600},
    )

    assert all(
        [decision.label for decision in propagated[track_id]] == ["passenger:rear_right"]
        for track_id in ("1", "2", "3")
    )


def test_rear_occupancy_prior_opens_second_seat_only_with_repeated_co_observation() -> None:
    decisions = {
        "1": [
            PassengerSeatDecision("passenger:rear_right", 4, 0.80, 1000),
            PassengerSeatDecision("passenger:rear_left", 4, 0.78, 1000),
        ],
        "2": [
            PassengerSeatDecision("passenger:rear_right", 5, 0.84, 3000),
            PassengerSeatDecision("passenger:rear_left", 5, 0.82, 3000),
        ],
    }

    propagated = _apply_rear_occupancy_prior(
        decisions,
        preferred_rear_timestamps={"1": 1600, "2": 3600, "3": 5600},
    )

    assert {decision.label for decision in propagated["3"]} == {
        "passenger:rear_left",
        "passenger:rear_right",
    }


def test_rear_occupancy_prior_requires_two_strong_independent_tracks() -> None:
    decisions = {
        "1": [PassengerSeatDecision("passenger:rear_right", 4, 0.91, 1000)],
        "2": [PassengerSeatDecision("passenger:rear_right", 3, 0.69, 3000)],
        "3": [PassengerSeatDecision("passenger:front", 3, 0.88, 5000)],
    }

    propagated = _apply_rear_occupancy_prior(
        decisions,
        preferred_rear_timestamps={"1": 1600, "2": 3600, "3": 5600, "4": 7600},
    )

    assert "4" not in propagated
    assert [decision.label for decision in propagated["3"]] == ["passenger:front"]


def test_passenger_event_prefers_track_visibility_time_for_rear_seat() -> None:
    events = _passenger_events(
        input_path=Path("video.mp4"),
        vehicle_track_id="8",
        preferred_rear_ts_ms=6200,
        decisions=[
            PassengerSeatDecision(
                label="passenger:rear_right",
                hits=4,
                confidence=0.88,
                first_ts_ms=3600,
                event_ts_ms=4200,
            )
        ],
    )

    assert events[0]["ts_ms"] == 6200

def test_passenger_events_keep_independent_seat_timestamps() -> None:
    events = _passenger_events(
        input_path=Path("video.mp4"),
        vehicle_track_id="8",
        decisions=[
            PassengerSeatDecision(label="passenger:rear_left", hits=3, confidence=0.81, first_ts_ms=1200),
            PassengerSeatDecision(label="passenger:rear_right", hits=4, confidence=0.88, first_ts_ms=3400),
        ],
    )

    assert [event["ts_ms"] for event in events] == [1200, 3400]
    assert [event["derived_labels"] for event in events] == [
        ["passenger:rear_left"],
        ["passenger:rear_right"],
    ]
    assert all(event["track_id"] == "passenger:8" for event in events)


def test_passenger_event_uses_representative_visibility_timestamp() -> None:
    events = _passenger_events(
        input_path=Path("video.mp4"),
        vehicle_track_id="8",
        decisions=[
            PassengerSeatDecision(
                label="passenger:rear_right",
                hits=4,
                confidence=0.88,
                first_ts_ms=3000,
                event_ts_ms=4200,
            )
        ],
    )

    assert events[0]["ts_ms"] == 4200
