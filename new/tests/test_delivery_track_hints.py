from __future__ import annotations

import json
from pathlib import Path

from pipeline.delivery.track_hints import (
    load_primary_vehicle_track_hints,
    load_vehicle_track_hints,
    select_primary_vehicle_track,
    select_primary_vehicle_tracks,
    select_vehicle_track_hint,
)


def _write_jsonl(path: Path, rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")


def test_load_vehicle_track_hints_uses_only_detailed_vehicle_bboxes(tmp_path: Path) -> None:
    run_dir = tmp_path / "runtime"
    _write_jsonl(
        run_dir / "events.jsonl",
        [
            {
                "ts_ms": 1000,
                "track_id": "parked",
                "analysis_scope": "vehicle_only",
                "vehicle_bbox": {"x_min": 0, "y_min": 0, "x_max": 1000, "y_max": 900},
                "vehicle_conf": 0.99,
                "vehicle_label": "car",
            },
            {
                "ts_ms": 1200,
                "track_id": "moving",
                "analysis_scope": "detailed",
                "vehicle_bbox": {"x_min": 200, "y_min": 100, "x_max": 500, "y_max": 420},
                "vehicle_conf": 0.87,
                "vehicle_label": "suv",
            },
        ],
    )

    hints = load_vehicle_track_hints(run_dir)

    assert len(hints) == 1
    assert hints[0].track_id == "moving"
    assert hints[0].bbox_xyxy == (200, 100, 500, 420)
    assert hints[0].vehicle_label == "suv"


def test_select_vehicle_track_hint_uses_nearest_timestamp_within_gap(tmp_path: Path) -> None:
    run_dir = tmp_path / "runtime"
    _write_jsonl(
        run_dir / "events.jsonl",
        [
            {
                "ts_ms": 1000,
                "track_id": "1",
                "analysis_scope": "detailed",
                "vehicle_bbox": [10, 20, 110, 220],
            },
            {
                "ts_ms": 1800,
                "track_id": "1",
                "analysis_scope": "detailed",
                "vehicle_bbox": [30, 40, 130, 240],
            },
        ],
    )
    hints = load_vehicle_track_hints(run_dir)

    assert select_vehicle_track_hint(hints, 1700, max_gap_ms=250).bbox_xyxy == (30, 40, 130, 240)
    assert select_vehicle_track_hint(hints, 2300, max_gap_ms=250) is None


def test_primary_track_hints_ignore_parked_vehicle_only_tracks(tmp_path: Path) -> None:
    run_dir = tmp_path / "runtime"
    _write_jsonl(
        run_dir / "events.jsonl",
        [
            {
                "ts_ms": 0,
                "track_id": "parked",
                "analysis_scope": "vehicle_only",
                "vehicle_bbox": [0, 20, 1100, 700],
                "vehicle_conf": 0.99,
                "vehicle_label": "car",
            },
            {
                "ts_ms": 1000,
                "track_id": "moving",
                "analysis_scope": "detailed",
                "vehicle_bbox": [220, 140, 620, 500],
                "vehicle_conf": 0.82,
                "vehicle_label": "suv",
                "plate_text": "34ABC123",
            },
        ],
    )

    hints = load_primary_vehicle_track_hints(run_dir)

    assert [hint.track_id for hint in hints] == ["moving"]


def test_primary_track_prefers_plate_supported_main_track_over_late_secondary() -> None:
    rows = [
        {
            "ts_ms": 1000,
            "track_id": "main",
            "analysis_scope": "detailed",
            "vehicle_bbox": [100, 100, 500, 500],
            "vehicle_conf": 0.80,
            "vehicle_label": "car",
            "plate_text": "34ABC123",
        },
        {
            "ts_ms": 1500,
            "track_id": "main",
            "analysis_scope": "detailed",
            "vehicle_bbox": [150, 100, 550, 500],
            "vehicle_conf": 0.81,
            "vehicle_label": "car",
            "plate_text": "34ABC123",
        },
        {
            "ts_ms": 4500,
            "track_id": "secondary",
            "analysis_scope": "detailed",
            "vehicle_bbox": [0, 80, 900, 650],
            "vehicle_conf": 0.95,
            "vehicle_label": "car",
        },
        {
            "ts_ms": 5000,
            "track_id": "secondary",
            "analysis_scope": "detailed",
            "vehicle_bbox": [20, 80, 920, 650],
            "vehicle_conf": 0.95,
            "vehicle_label": "car",
        },
    ]

    primary = select_primary_vehicle_track(rows)

    assert primary is not None
    assert primary.track_id == "main"


def test_primary_track_hint_does_not_switch_after_selected_track_exits(tmp_path: Path) -> None:
    run_dir = tmp_path / "runtime"
    _write_jsonl(
        run_dir / "events.jsonl",
        [
            {
                "ts_ms": 1000,
                "track_id": "main",
                "analysis_scope": "detailed",
                "vehicle_bbox": [100, 100, 500, 500],
                "vehicle_conf": 0.80,
                "plate_text": "34ABC123",
            },
            {
                "ts_ms": 1500,
                "track_id": "main",
                "analysis_scope": "detailed",
                "vehicle_bbox": [160, 100, 560, 500],
                "vehicle_conf": 0.80,
                "plate_text": "34ABC123",
            },
            {
                "ts_ms": 5000,
                "track_id": "secondary",
                "analysis_scope": "detailed",
                "vehicle_bbox": [0, 100, 900, 650],
                "vehicle_conf": 0.95,
            },
        ],
    )

    hints = load_primary_vehicle_track_hints(run_dir)

    assert {hint.track_id for hint in hints} == {"main"}
    assert select_vehicle_track_hint(hints, 5200, max_gap_ms=800) is None


def test_primary_track_hints_link_scene_cut_fragments_by_plate_and_appearance(tmp_path: Path) -> None:
    rows: list[dict[str, object]] = []
    for track_id, start_ms, plate in (("scene-a", 1000, "34TC8532"), ("scene-b", 9000, "34IC8532")):
        for index in range(8):
            rows.append(
                {
                    "ts_ms": start_ms + index * 100,
                    "track_id": track_id,
                    "analysis_scope": "detailed",
                    "vehicle_bbox": [200 + index, 100, 700 + index, 600],
                    "vehicle_conf": 0.90,
                    "vehicle_label": "car",
                    "vehicle_type": "suv",
                    "vehicle_color": "siyah",
                    "plate_text": plate,
                }
            )
    _write_jsonl(tmp_path / "runtime" / "events.jsonl", rows)

    hints = load_primary_vehicle_track_hints(tmp_path / "runtime")

    assert {hint.track_id for hint in hints} == {"scene-a", "scene-b"}


def test_primary_track_hints_tolerate_viewpoint_type_disagreement_for_fuzzy_plate() -> None:
    rows: list[dict[str, object]] = []
    for track_id, start_ms, plate, vehicle_type in (
        ("front", 1000, "34TC8532", "suv"),
        ("side", 9000, "34IC8532", "sedan"),
    ):
        for index in range(8):
            rows.append(
                {
                    "ts_ms": start_ms + index * 100,
                    "track_id": track_id,
                    "analysis_scope": "detailed",
                    "vehicle_bbox": [200 + index, 100, 700 + index, 600],
                    "vehicle_conf": 0.90,
                    "vehicle_label": "car",
                    "vehicle_type": vehicle_type,
                    "vehicle_color": "siyah",
                    "plate_text": plate,
                }
            )

    tracks = select_primary_vehicle_tracks(rows)

    assert {track.track_id for track in tracks} == {"front", "side"}


def test_primary_track_set_recovers_long_plate_missing_scene_with_matching_appearance() -> None:
    rows: list[dict[str, object]] = []
    for track_id, start_ms, plate in (("anchor", 1000, "34TC8532"), ("later", 9000, None)):
        for index in range(8):
            rows.append(
                {
                    "ts_ms": start_ms + index * 100,
                    "track_id": track_id,
                    "analysis_scope": "detailed",
                    "vehicle_bbox": [200 + index, 100, 700 + index, 600],
                    "vehicle_conf": 0.90,
                    "vehicle_label": "car",
                    "vehicle_type": "suv",
                    "vehicle_color": "siyah",
                    "plate_text": plate,
                }
            )

    tracks = select_primary_vehicle_tracks(rows)

    assert [track.track_id for track in tracks] == ["anchor", "later"]
