import json
from pathlib import Path

import pytest

from pipeline.delivery.teknofest_results import (
    build_teknofest_results,
    export_teknofest_results,
)


def _base_event(**overrides):
    event = {
        "event_id": "e1",
        "video_or_stream_id": "video_001.mp4",
        "ts_ms": 1000,
        "track_id": "1",
        "analysis_scope": "detailed",
        "vehicle_label": "car",
        "vehicle_conf": 0.90,
        "vehicle_type": "suv",
        "vehicle_type_conf": 0.82,
        "vehicle_color": "mavi",
        "vehicle_color_conf": 0.76,
        "plate_text": "34 abc 123",
        "ocr_conf": 0.88,
        "behavior_label": "normal",
        "behavior_conf": 0.0,
        "derived_labels": ["normal"],
    }
    event.update(overrides)
    return event


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )


def test_build_teknofest_results_maps_runtime_events_to_competition_schema():
    rows = [
        _base_event(),
        _base_event(
            event_id="phone",
            ts_ms=1200,
            behavior_label="phone_call",
            behavior_conf=0.91,
            derived_labels=["phone_call", "safety_risk"],
        ),
        _base_event(
            event_id="smoking",
            ts_ms=2100,
            behavior_label="smoking",
            behavior_conf=0.84,
            derived_labels=["smoking", "safety_risk"],
        ),
        _base_event(
            event_id="slalom",
            ts_ms=3200,
            behavior_label="normal",
            behavior_conf=0.0,
            derived_labels=["dangerous_driving"],
            derived_confidences={"dangerous_driving": 0.79},
        ),
        _base_event(
            event_id="attention",
            ts_ms=4300,
            behavior_label="normal",
            behavior_conf=0.0,
            derived_labels=["driver_attention_off_center"],
            derived_confidences={"driver_attention_off_center": 0.66},
        ),
        _base_event(
            event_id="computer",
            ts_ms=5400,
            behavior_label="normal",
            behavior_conf=0.0,
            derived_labels=["cabin:computer"],
            derived_confidences={"cabin:computer": 0.93},
        ),
        _base_event(
            event_id="teknocan",
            ts_ms=6400,
            behavior_label="normal",
            behavior_conf=0.0,
            derived_labels=["cabin:toy"],
            derived_confidences={"cabin:toy": 0.88},
        ),
        _base_event(
            event_id="tablet",
            ts_ms=7400,
            behavior_label="normal",
            behavior_conf=0.0,
            derived_labels=["cabin:tablet"],
            derived_confidences={"cabin:tablet": 0.86},
        ),
        _base_event(
            event_id="look-back",
            ts_ms=8400,
            behavior_label="normal",
            behavior_conf=0.0,
            derived_labels=["looking_back"],
            derived_confidences={"looking_back": 0.95},
        ),
        _base_event(
            event_id="drink",
            ts_ms=9400,
            behavior_label="normal",
            behavior_conf=0.0,
            derived_labels=["driver_drinking"],
            derived_confidences={"driver_drinking": 0.94},
        ),
        _base_event(
            event_id="yawn",
            ts_ms=10400,
            behavior_label="normal",
            behavior_conf=0.0,
            derived_labels=["driver_yawning"],
            derived_confidences={"driver_yawning": 0.90},
        ),
    ]

    result = build_teknofest_results(rows, video_id="video_001.mp4")

    assert result["video_id"] == "video_001.mp4"
    assert result["arac_bilgisi"] == {
        "tip": "suv",
        "plaka": "34ABC123",
        "renk": "mavi",
        "confidence_score": pytest.approx(0.82),
    }
    assert result["tespitler"] == [
        {
            "zaman_saniye": 1.2,
            "kategori": "sofor_eylemi",
            "etiket": "telefonla_konusma",
            "confidence_score": 0.91,
        },
        {
            "zaman_saniye": 2.1,
            "kategori": "sofor_eylemi",
            "etiket": "sigara_icme",
            "confidence_score": 0.84,
        },
        {
            "zaman_saniye": 3.2,
            "kategori": "sofor_eylemi",
            "etiket": "slalom",
            "confidence_score": 0.79,
        },
        {
            "zaman_saniye": 4.3,
            "kategori": "sofor_eylemi",
            "etiket": "etrafa_bakinma",
            "confidence_score": 0.66,
        },
        {
            "zaman_saniye": 5.4,
            "kategori": "nesneler",
            "etiket": "bilgisayar",
            "confidence_score": 0.93,
        },
        {
            "zaman_saniye": 6.4,
            "kategori": "nesneler",
            "etiket": "teknocan",
            "confidence_score": 0.88,
        },
        {
            "zaman_saniye": 8.4,
            "kategori": "sofor_eylemi",
            "etiket": "arkaya_bakma",
            "confidence_score": 0.95,
        },
        {
            "zaman_saniye": 9.4,
            "kategori": "sofor_eylemi",
            "etiket": "su_icme",
            "confidence_score": 0.94,
        },
        {
            "zaman_saniye": 10.4,
            "kategori": "sofor_eylemi",
            "etiket": "esneme",
            "confidence_score": 0.90,
        },
    ]


def test_build_teknofest_results_maps_seatbelt_absent_only_to_official_violation():
    rows = [
        _base_event(
            event_id="seatbelt-present",
            ts_ms=1000,
            behavior_label="normal",
            behavior_conf=0.0,
            derived_labels=["seatbelt:present"],
            derived_confidences={"seatbelt:present": 0.91},
        ),
        _base_event(
            event_id="seatbelt-absent",
            ts_ms=2200,
            behavior_label="normal",
            behavior_conf=0.0,
            derived_labels=["seatbelt:absent"],
            derived_confidences={"seatbelt:absent": 0.87},
        ),
    ]

    result = build_teknofest_results(rows, video_id="video_001.mp4")

    assert result["tespitler"] == [
        {
            "zaman_saniye": 2.2,
            "kategori": "sofor_eylemi",
            "etiket": "emniyet_kemeri_ihlali",
            "confidence_score": 0.87,
        }
    ]


def test_build_teknofest_results_does_not_export_raw_speed_fields():
    rows = [
        _base_event(
            event_id="slalom-with-speed",
            ts_ms=3200,
            behavior_label="normal",
            behavior_conf=0.0,
            speed_kmh=42.7,
            speed_valid=True,
            derived_labels=["dangerous_driving", "speed_kmh:42.7", "safety_risk"],
            derived_confidences={"dangerous_driving": 0.79},
        )
    ]

    result = build_teknofest_results(rows, video_id="video_001.mp4")

    assert set(result) == {"video_id", "arac_bilgisi", "tespitler"}
    assert all("speed_kmh" not in item for item in result["tespitler"])
    assert result["tespitler"] == [
        {
            "zaman_saniye": 3.2,
            "kategori": "sofor_eylemi",
            "etiket": "slalom",
            "confidence_score": 0.79,
        }
    ]


def test_vehicle_type_aliases_collapse_to_official_delivery_types():
    cases = {
        "coupe": "sedan",
        "convertible": "sedan",
        "roadster": "sedan",
        "wagon": "hatchback",
        "minivan": "minibus",
        "van": "panelvan",
        "truck": "kamyon",
    }
    for source, expected in cases.items():
        result = build_teknofest_results([_base_event(vehicle_type=source)], video_id=f"{source}.mp4")
        assert result["arac_bilgisi"]["tip"] == expected


def test_vehicle_summary_prefers_visually_dominant_main_track_over_extra_background_event():
    rows = []
    for index in range(3):
        rows.append(
            _base_event(
                event_id=f"main-{index}",
                ts_ms=1000 + index * 100,
                track_id="1",
                vehicle_type="suv",
                vehicle_type_conf=0.74,
                vehicle_color="beyaz",
                vehicle_color_conf=0.91,
                plate_text="34ABC123",
                ocr_conf=0.88,
                vehicle_bbox={"x_min": 520, "y_min": 1060, "x_max": 1420, "y_max": 1880},
            )
        )
    for index in range(4):
        rows.append(
            _base_event(
                event_id=f"background-{index}",
                ts_ms=1000 + index * 100,
                track_id="5",
                vehicle_type="kamyon",
                vehicle_type_conf=0.84,
                vehicle_color="kirmizi",
                vehicle_color_conf=0.82,
                plate_text="06FTV761",
                ocr_conf=0.86,
                vehicle_bbox={"x_min": 980, "y_min": 930, "x_max": 1460, "y_max": 1320},
            )
        )

    result = build_teknofest_results(rows, video_id="video_001.mp4")

    assert result["arac_bilgisi"]["tip"] == "suv"
    assert result["arac_bilgisi"]["plaka"] == "34ABC123"
    assert result["arac_bilgisi"]["renk"] == "beyaz"


def test_vehicle_summary_prefers_plate_bearing_track_over_plateless_visual_distractor():
    rows = []
    for index in range(5):
        rows.append(
            _base_event(
                event_id=f"main-{index}",
                ts_ms=1000 + index * 100,
                track_id="1",
                vehicle_type="sedan",
                vehicle_type_conf=0.78,
                vehicle_color="beyaz",
                vehicle_color_conf=0.84,
                plate_text="06BUY539",
                ocr_conf=0.86,
                vehicle_bbox={"x_min": 700, "y_min": 1450, "x_max": 1350, "y_max": 1980},
            )
        )
    for index in range(12):
        rows.append(
            _base_event(
                event_id=f"plateless-{index}",
                ts_ms=900 + index * 100,
                track_id="7",
                vehicle_type="pickup",
                vehicle_type_conf=0.83,
                vehicle_color="kahverengi",
                vehicle_color_conf=0.76,
                plate_text="",
                ocr_conf=0.0,
                vehicle_bbox={"x_min": 140, "y_min": 960, "x_max": 1760, "y_max": 2600},
            )
        )

    result = build_teknofest_results(rows, video_id="synthetic_vehicle.mp4")

    assert result["arac_bilgisi"]["tip"] == "sedan"
    assert result["arac_bilgisi"]["plaka"] == "06BUY539"
    assert result["arac_bilgisi"]["renk"] == "beyaz"


def test_vehicle_summary_uses_dominant_type_within_selected_track():
    rows = []
    for index in range(6):
        rows.append(
            _base_event(
                event_id=f"sedan-{index}",
                ts_ms=1000 + index * 100,
                track_id="1",
                vehicle_type="sedan",
                vehicle_type_conf=0.79,
                vehicle_color="beyaz",
                vehicle_color_conf=0.82,
                plate_text="06BUY539",
                vehicle_bbox={"x_min": 700, "y_min": 1450, "x_max": 1350, "y_max": 1980},
            )
        )
    rows.append(
        _base_event(
            event_id="large-suv",
            ts_ms=1800,
            track_id="1",
            vehicle_type="suv",
            vehicle_type_conf=0.86,
            vehicle_color="beyaz",
            vehicle_color_conf=0.82,
            plate_text="06BUY539",
            vehicle_bbox={"x_min": 500, "y_min": 1300, "x_max": 1700, "y_max": 2300},
        )
    )

    result = build_teknofest_results(rows, video_id="synthetic_vehicle.mp4")

    assert result["arac_bilgisi"]["tip"] == "sedan"
    assert result["arac_bilgisi"]["plaka"] == "06BUY539"


def test_vehicle_summary_prefers_track_balanced_semantic_consensus():
    rows = [
        _base_event(
            event_id=f"view-{index}",
            ts_ms=1000 + index * 100,
            vehicle_type="sedan",
            vehicle_type_conf=0.55,
            vehicle_type_model="Jordo23/vehicle-classifier",
        )
        for index in range(8)
    ]
    rows.append(
        {
            "event_id": "semantic-summary",
            "video_or_stream_id": "video_001.mp4",
            "ts_ms": 1500,
            "track_id": "vehicle-summary",
            "analysis_scope": "vehicle_summary",
            "vehicle_type": "suv",
            "vehicle_type_conf": 0.91,
            "vehicle_type_model": "clip-temporal-consensus",
        }
    )

    result = build_teknofest_results(rows, video_id="video_001.mp4")

    assert result["arac_bilgisi"]["tip"] == "suv"
    assert result["arac_bilgisi"]["plaka"] == "34ABC123"


def test_vehicle_summary_prefers_native_resolution_plate_consensus():
    rows = [
        _base_event(
            event_id=f"sr-{index}",
            ts_ms=1000 + index * 100,
            plate_text="36IC652",
            ocr_conf=0.94,
        )
        for index in range(8)
    ]
    rows.append(
        {
            "video_or_stream_id": "video_001.mp4",
            "track_id": "native-plate-summary",
            "ts_ms": 1800,
            "analysis_scope": "vehicle_identity",
            "plate_text": "34TC8532",
            "ocr_conf": 0.87,
            "plate_text_model": "native-resolution-temporal-consensus",
        }
    )

    result = build_teknofest_results(rows, video_id="video_001.mp4")

    assert result["arac_bilgisi"]["plaka"] == "34TC8532"


def test_vehicle_summary_merges_same_plate_tracks_and_prefers_refined_type_votes():
    rows = []
    for track_id, start_ms in (("1", 1000), ("8", 20_000)):
        for index in range(7):
            rows.append(
                _base_event(
                    event_id=f"fallback-{track_id}-{index}",
                    ts_ms=start_ms + index * 100,
                    track_id=track_id,
                    vehicle_type="car",
                    vehicle_type_conf=0.94,
                    vehicle_type_model="yolo-coco",
                    vehicle_color="siyah",
                    plate_text="34TC8532",
                    vehicle_bbox={"x_min": 500, "y_min": 400, "x_max": 1500, "y_max": 1600},
                )
            )

    rows.extend(
        [
            _base_event(
                event_id="refined-track-1",
                ts_ms=1800,
                track_id="1",
                vehicle_type="suv",
                vehicle_type_conf=0.61,
                vehicle_type_model="jordo23",
                vehicle_color="siyah",
                plate_text="34TC8532",
            ),
            _base_event(
                event_id="refined-track-8-a",
                ts_ms=20_800,
                track_id="8",
                vehicle_type="suv",
                vehicle_type_conf=0.67,
                vehicle_type_model="jordo23",
                vehicle_color="siyah",
                plate_text="34TC8532",
            ),
            _base_event(
                event_id="refined-track-8-b",
                ts_ms=20_900,
                track_id="8",
                vehicle_type="sedan",
                vehicle_type_conf=0.70,
                vehicle_type_model="jordo23",
                vehicle_color="siyah",
                plate_text="34TC8532",
            ),
            _base_event(
                event_id="other-vehicle",
                ts_ms=21_000,
                track_id="99",
                vehicle_type="kamyon",
                vehicle_type_conf=0.99,
                vehicle_type_model="jordo23",
                vehicle_color="kirmizi",
                plate_text="06FTV761",
            ),
        ]
    )

    result = build_teknofest_results(rows, video_id="faz2.mp4")

    assert result["arac_bilgisi"]["tip"] == "suv"
    assert result["arac_bilgisi"]["plaka"] == "34TC8532"
    assert result["arac_bilgisi"]["renk"] == "siyah"


def test_build_teknofest_results_collapses_near_duplicate_labels():
    rows = [
        _base_event(
            event_id="phone1",
            ts_ms=1000,
            behavior_label="phone_call",
            behavior_conf=0.80,
            derived_labels=["phone_call"],
        ),
        _base_event(
            event_id="phone2",
            ts_ms=1300,
            behavior_label="phone_call",
            behavior_conf=0.95,
            derived_labels=["phone_call"],
        ),
        _base_event(
            event_id="phone3",
            ts_ms=1900,
            behavior_label="phone_call",
            behavior_conf=0.83,
            derived_labels=["phone_call"],
        ),
    ]

    result = build_teknofest_results(
        rows,
        video_id="video_001.mp4",
        min_event_gap_s=0.5,
        event_episode_gap_s=0.5,
    )

    assert result["tespitler"] == [
        {
            "zaman_saniye": 1.0,
            "kategori": "sofor_eylemi",
            "etiket": "telefonla_konusma",
            "confidence_score": 0.95,
        },
    ]


def test_build_teknofest_results_maps_speed_independent_motion_to_slalom():
    result = build_teknofest_results(
        [
            _base_event(
                event_id="motion-slalom",
                ts_ms=4200,
                derived_labels=["slalom_motion"],
                derived_confidences={"slalom_motion": 0.86},
            )
        ],
        video_id="video_001.mp4",
    )

    assert result["tespitler"] == [
        {
            "zaman_saniye": 4.2,
            "kategori": "sofor_eylemi",
            "etiket": "slalom",
            "confidence_score": 0.86,
        }
    ]


def test_build_teknofest_results_collapses_sustained_signal_to_one_episode():
    rows = [
        _base_event(
            event_id=f"slalom-{index}",
            ts_ms=1000 + index * 600,
            behavior_label="normal",
            derived_labels=["dangerous_driving"],
            derived_confidences={"dangerous_driving": confidence},
        )
        for index, confidence in enumerate((0.71, 0.82, 0.96, 0.88))
    ]

    result = build_teknofest_results(rows, video_id="video_001.mp4")

    assert result["tespitler"] == [
        {
            "zaman_saniye": 1.0,
            "kategori": "sofor_eylemi",
            "etiket": "slalom",
            "confidence_score": 0.96,
        }
    ]


def test_build_teknofest_results_groups_confirmed_onset_with_later_core_event():
    rows = [
        _base_event(
            event_id="semantic-water-onset",
            ts_ms=1000,
            episode_ts_ms=3000,
            derived_labels=["water_drinking"],
            derived_confidences={"water_drinking": 0.91},
        ),
        _base_event(
            event_id="core-water-confirmation",
            ts_ms=3400,
            derived_labels=["water_drinking"],
            derived_confidences={"water_drinking": 0.82},
        ),
    ]

    result = build_teknofest_results(rows, video_id="video_001.mp4")

    assert result["tespitler"] == [
        {
            "zaman_saniye": 1.0,
            "kategori": "sofor_eylemi",
            "etiket": "su_icme",
            "confidence_score": 0.91,
        }
    ]


def test_build_teknofest_results_applies_track_scoped_derived_label_suppression():
    rows = [
        _base_event(
            event_id="core-toy",
            track_id="7",
            ts_ms=41400,
            derived_labels=["cabin:toy"],
        ),
        _base_event(
            event_id="semantic-toy",
            track_id="7",
            ts_ms=39400,
            derived_labels=["semantic:cabin:toy"],
            derived_confidences={"semantic:cabin:toy": 0.84},
            suppress_derived_labels=["cabin:toy"],
            suppression_start_ms=41000,
            suppression_end_ms=42000,
        ),
        _base_event(
            event_id="same-track-later-toy",
            track_id="7",
            ts_ms=50000,
            derived_labels=["cabin:toy"],
        ),
    ]

    result = build_teknofest_results(rows, video_id="video_001.mp4")

    assert [(row["zaman_saniye"], row["etiket"]) for row in result["tespitler"]] == [
        (39.4, "teknocan"),
    ]


def test_build_teknofest_results_keeps_same_label_for_distinct_vehicle_tracks():
    rows = [
        _base_event(
            event_id="track-1-phone",
            track_id="1",
            ts_ms=1000,
            derived_labels=["phone_call"],
            derived_confidences={"phone_call": 0.81},
        ),
        _base_event(
            event_id="track-2-phone",
            track_id="2",
            ts_ms=5000,
            derived_labels=["phone_call"],
            derived_confidences={"phone_call": 0.88},
        ),
    ]

    result = build_teknofest_results(rows, video_id="video_001.mp4")

    assert [(row["zaman_saniye"], row["etiket"]) for row in result["tespitler"]] == [
        (1.0, "telefonla_konusma"),
        (5.0, "telefonla_konusma"),
    ]


def test_build_teknofest_results_normalizes_selector_track_prefixes():
    rows = [
        _base_event(
            event_id="core-seatbelt",
            track_id="7",
            ts_ms=1000,
            derived_labels=["seatbelt_violation"],
            derived_confidences={"seatbelt_violation": 0.70},
        ),
        _base_event(
            event_id="selector-seatbelt",
            track_id="seatbelt:7",
            ts_ms=1600,
            derived_labels=["seatbelt:absent"],
            derived_confidences={"seatbelt:absent": 0.88},
        ),
    ]

    result = build_teknofest_results(rows, video_id="video_001.mp4")

    assert result["tespitler"] == [
        {
            "zaman_saniye": 1.0,
            "kategori": "sofor_eylemi",
            "etiket": "emniyet_kemeri_ihlali",
            "confidence_score": 0.88,
        }
    ]


def test_build_teknofest_results_requires_vehicle_color():
    rows = [_base_event(vehicle_color=None, vehicle_color_conf=None)]

    with pytest.raises(ValueError, match="vehicle color"):
        build_teknofest_results(rows, video_id="video_001.mp4")


def test_export_teknofest_results_writes_results_json(tmp_path: Path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    _write_jsonl(run_dir / "events.jsonl", [_base_event()])
    output_path = tmp_path / "results.json"

    export_teknofest_results(run_dir=run_dir, output_path=output_path)

    written = json.loads(output_path.read_text(encoding="utf-8"))
    assert written["video_id"] == "video_001.mp4"
    assert written["arac_bilgisi"]["tip"] == "suv"
    assert written["arac_bilgisi"]["renk"] == "mavi"
    assert written["tespitler"] == []
