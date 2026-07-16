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
            "zaman_saniye": 7.4,
            "kategori": "nesneler",
            "etiket": "bilgisayar",
            "confidence_score": 0.86,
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

    result = build_teknofest_results(rows, video_id="IMG_0193.mp4")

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

    result = build_teknofest_results(rows, video_id="IMG_0193.mp4")

    assert result["arac_bilgisi"]["tip"] == "sedan"
    assert result["arac_bilgisi"]["plaka"] == "06BUY539"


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

    result = build_teknofest_results(rows, video_id="video_001.mp4", min_event_gap_s=0.5)

    assert result["tespitler"] == [
        {
            "zaman_saniye": 1.0,
            "kategori": "sofor_eylemi",
            "etiket": "telefonla_konusma",
            "confidence_score": 0.80,
        },
        {
            "zaman_saniye": 1.9,
            "kategori": "sofor_eylemi",
            "etiket": "telefonla_konusma",
            "confidence_score": 0.83,
        },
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
