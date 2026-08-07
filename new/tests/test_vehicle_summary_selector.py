from __future__ import annotations

import pytest

from pipeline.delivery.track_hints import VehicleTrackHint
from pipeline.delivery.vehicle_summary_selector import (
    aggregate_track_scores,
    select_representative_hints,
)


def _hint(ts_ms: int, track_id: str, bbox: tuple[int, int, int, int]) -> VehicleTrackHint:
    return VehicleTrackHint(
        ts_ms=ts_ms,
        track_id=track_id,
        bbox_xyxy=bbox,
        vehicle_conf=0.9,
        vehicle_label="car",
    )


def test_representative_hints_balance_tracks_and_avoid_exit_clipping() -> None:
    hints = [
        _hint(1000, "a", (200, 100, 500, 400)),
        _hint(1200, "a", (180, 100, 520, 420)),
        _hint(1400, "a", (100, 80, 580, 460)),
        _hint(1600, "a", (0, 60, 620, 480)),
        _hint(5000, "b", (220, 120, 480, 380)),
        _hint(5200, "b", (190, 100, 520, 420)),
        _hint(5400, "b", (150, 90, 560, 450)),
    ]

    selected = select_representative_hints(
        hints,
        frame_width=640,
        frame_height=480,
        samples_per_track=2,
    )

    assert {hint.track_id for hint in selected} == {"a", "b"}
    assert len([hint for hint in selected if hint.track_id == "a"]) == 2
    assert all(hint.bbox_xyxy[0] > 0 for hint in selected)


def test_aggregate_track_scores_gives_each_scene_equal_weight() -> None:
    aggregate = aggregate_track_scores(
        {
            "long": [
                {"suv": 0.8, "sedan": 0.2},
                {"suv": 0.6, "sedan": 0.4},
            ],
            "short": [{"suv": 0.9, "sedan": 0.1}],
        }
    )

    assert aggregate["suv"] == pytest.approx(0.8)
    assert aggregate["sedan"] == pytest.approx(0.2)
