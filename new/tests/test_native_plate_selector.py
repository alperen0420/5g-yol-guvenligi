from __future__ import annotations

import pytest

from pipeline.delivery.native_plate_selector import (
    NativePlateObservation,
    choose_plate_consensus,
    normalize_plate,
    scale_vehicle_bbox,
    select_balanced_plate_hints,
)
from pipeline.delivery.track_hints import VehicleTrackHint


def _hint(ts_ms: int, track_id: str, bbox: tuple[int, int, int, int]) -> VehicleTrackHint:
    return VehicleTrackHint(
        ts_ms=ts_ms,
        track_id=track_id,
        bbox_xyxy=bbox,
        vehicle_conf=0.9,
        vehicle_label="car",
    )


def test_plate_hint_sampling_balances_scene_fragments_and_avoids_clipped_views() -> None:
    hints = [
        *[_hint(index * 200, "long", (100, 80, 700, 620)) for index in range(20)],
        _hint(5000, "long", (0, 80, 700, 620)),
        *[_hint(8000 + index * 200, "short", (120, 90, 650, 600)) for index in range(5)],
    ]

    selected = select_balanced_plate_hints(
        hints,
        frame_width=1280,
        frame_height=720,
        samples_per_track=4,
    )

    assert len([hint for hint in selected if hint.track_id == "long"]) == 4
    assert len([hint for hint in selected if hint.track_id == "short"]) == 4
    assert all(hint.bbox_xyxy[0] > 0 for hint in selected)


def test_plate_consensus_consolidates_near_ocr_variants_without_changing_winner() -> None:
    observations = [
        NativePlateObservation("34TC8532", 0.91, "1", 1000),
        NativePlateObservation("34TC8532", 0.88, "2", 2000),
        NativePlateObservation("34TC8532", 0.86, "3", 3000),
        NativePlateObservation("34IC8532", 0.93, "4", 4000),
        NativePlateObservation("06ABC123", 0.99, "5", 5000),
    ]

    result = choose_plate_consensus(observations)

    assert result is not None
    text, confidence, support, track_support, timestamp_ms = result
    assert text == "34TC8532"
    assert confidence == pytest.approx((0.91 + 0.88 + 0.86) / 3)
    assert support == 4
    assert track_support == 4
    assert timestamp_ms == 2000


def test_plate_normalization_is_fail_closed_for_invalid_text() -> None:
    assert normalize_plate("34 tc-8532") == "34TC8532"
    assert normalize_plate("unknown") is None
    assert normalize_plate("1234") is None


def test_vehicle_bbox_is_scaled_from_analysis_to_native_resolution() -> None:
    bbox = scale_vehicle_bbox(
        (300, 150, 1200, 690),
        source_width=426,
        source_height=240,
        analysis_width=1278,
        analysis_height=720,
    )

    assert bbox is not None
    assert bbox.model_dump() == {"x_min": 100, "y_min": 50, "x_max": 400, "y_max": 230}
