from __future__ import annotations

import numpy as np
from pathlib import Path

from pipeline.delivery.seatbelt_selector import SEATBELT_CONSERVATIVE_MODEL_PATH
from pipeline.delivery.seatbelt_selector import SEATBELT_MODEL_PATH
from pipeline.delivery.seatbelt_selector import SEATBELT_PRIMARY_MODEL_PATH
from pipeline.delivery.seatbelt_selector import _crop_vehicle
from pipeline.delivery.seatbelt_selector import _select_dual_model_final
from pipeline.delivery.seatbelt_selector import _select_final_label
from pipeline.delivery.seatbelt_selector import _select_vehicle_for_seatbelt
from pipeline.delivery.seatbelt_selector import _seatbelt_events_from_records
from pipeline.delivery.track_hints import VehicleTrackHint


def test_seatbelt_selector_uses_combined_primary_and_public40_conservative_models() -> None:
    assert SEATBELT_MODEL_PATH == SEATBELT_PRIMARY_MODEL_PATH
    assert SEATBELT_PRIMARY_MODEL_PATH.as_posix() == (
        "artifacts/models/seatbelt_classifier/combined_yolov8n_cls/best.pt"
    )
    assert SEATBELT_CONSERVATIVE_MODEL_PATH.as_posix() == (
        "artifacts/models/seatbelt_selector/public40_selector_v1/models/"
        "seatbelt_classifier/public_yolov8n_cls_40/best.pt"
    )
    assert SEATBELT_MODEL_PATH.as_posix() == (
        "artifacts/models/seatbelt_classifier/combined_yolov8n_cls/best.pt"
    )


def test_seatbelt_vehicle_selection_prefers_pipeline_track_hint_over_largest_detection() -> None:
    parked_large_vehicle = {
        "label": "car",
        "conf": 0.99,
        "bbox": [0.0, 120.0, 1000.0, 720.0],
        "area": 600000.0,
        "cx": 500.0,
        "cy": 420.0,
    }
    moving_vehicle = {
        "label": "car",
        "conf": 0.81,
        "bbox": [230.0, 170.0, 530.0, 440.0],
        "area": 81000.0,
        "cx": 380.0,
        "cy": 305.0,
    }
    moving_track_hint = VehicleTrackHint(
        ts_ms=1800,
        track_id="moving",
        bbox_xyxy=(220, 160, 520, 430),
        vehicle_conf=0.86,
        vehicle_label="car",
    )

    selected = _select_vehicle_for_seatbelt(
        [parked_large_vehicle, moving_vehicle],
        (720, 1280, 3),
        mode="largest",
        track_hint=moving_track_hint,
    )

    assert selected is not None
    assert selected["bbox"] == [230.0, 170.0, 530.0, 440.0]
    assert selected["track_id"] == "moving"
    assert selected["track_refined"] is True


def test_seatbelt_vehicle_selection_does_not_fallback_to_stale_track_hint() -> None:
    stale_track_hint = VehicleTrackHint(
        ts_ms=1800,
        track_id="stale",
        bbox_xyxy=(900, 560, 1280, 718),
        vehicle_conf=0.86,
        vehicle_label="car",
    )
    visible_other_vehicle = {
        "label": "car",
        "conf": 0.91,
        "bbox": [80.0, 160.0, 260.0, 300.0],
        "area": 25200.0,
        "cx": 170.0,
        "cy": 230.0,
    }

    selected = _select_vehicle_for_seatbelt(
        [visible_other_vehicle],
        (720, 1280, 3),
        mode="largest",
        track_hint=stale_track_hint,
    )

    assert selected is None


def test_upper_right_crop_targets_driver_side_without_face_anchor() -> None:
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    detection = {
        "label": "car",
        "conf": 0.91,
        "bbox": [100.0, 100.0, 700.0, 600.0],
        "area": 300000.0,
        "cx": 400.0,
        "cy": 350.0,
    }
    crop = _crop_vehicle(frame, detection, crop_mode="upper_right")

    assert crop is not None
    assert crop.shape == (300, 348, 3)


def test_seatbelt_absent_is_emitted_from_public40_ensemble() -> None:
    records = _seatbelt_records(
        seatbelt_prob=0.20,
    )

    assert _select_final_label(records) == {
        "label": "seatbelt:absent",
        "raw_label": "no_seatbelt",
        "score": 0.8,
        "ts_ms": 1000,
        "source": "largest",
    }


def test_seatbelt_present_returns_present_decision() -> None:
    records = _seatbelt_records(
        seatbelt_prob=0.72,
    )

    assert _select_final_label(records) == {
        "label": "seatbelt:present",
        "raw_label": "seatbelt",
        "score": 0.72,
        "ts_ms": 1000,
        "source": "largest",
    }


def test_dual_model_selector_keeps_agreeing_decision() -> None:
    primary = _final("seatbelt:absent", "no_seatbelt", 0.71)
    conservative = _final("seatbelt:absent", "no_seatbelt", 0.75)

    assert _select_dual_model_final(primary, conservative) == {
        "label": "seatbelt:absent",
        "raw_label": "no_seatbelt",
        "score": 0.71,
        "ts_ms": 1000,
        "source": "largest",
        "model_decision": "models_agree",
    }


def test_dual_model_selector_allows_conservative_present_rescue() -> None:
    primary = _final("seatbelt:absent", "no_seatbelt", 0.79)
    conservative = _final("seatbelt:present", "seatbelt", 0.53)

    assert _select_dual_model_final(primary, conservative)["label"] == "seatbelt:present"
    assert _select_dual_model_final(primary, conservative)["model_decision"] == "conservative_present"


def test_dual_model_selector_allows_strong_primary_present() -> None:
    primary = _final("seatbelt:present", "seatbelt", 0.84)
    conservative = _final("seatbelt:absent", "no_seatbelt", 0.92)

    assert _select_dual_model_final(primary, conservative)["label"] == "seatbelt:present"
    assert _select_dual_model_final(primary, conservative)["model_decision"] == "primary_strong_present"


def test_dual_model_selector_allows_primary_present_when_conservative_absent_is_weak() -> None:
    primary = _final("seatbelt:present", "seatbelt", 0.54)
    conservative = _final("seatbelt:absent", "no_seatbelt", 0.56)

    assert _select_dual_model_final(primary, conservative)["label"] == "seatbelt:present"
    assert (
        _select_dual_model_final(primary, conservative)["model_decision"]
        == "primary_present_conservative_absent_weak"
    )


def test_dual_model_selector_fails_closed_on_weak_primary_present_against_strong_absent() -> None:
    primary = _final("seatbelt:present", "seatbelt", 0.62)
    conservative = _final("seatbelt:absent", "no_seatbelt", 0.74)

    assert _select_dual_model_final(primary, conservative) == {
        "label": "seatbelt:absent",
        "raw_label": "no_seatbelt",
        "score": 0.74,
        "ts_ms": 1000,
        "source": "largest",
        "model_decision": "fail_closed_conservative_absent",
    }


def test_seatbelt_events_are_decided_per_scene_track() -> None:
    primary = {
        "largest": [
            _seatbelt_record(1000, 0.20, track_id="1"),
            _seatbelt_record(9000, 0.75, track_id="8"),
        ],
        "rightmost": [
            _seatbelt_record(1200, 0.20, track_id="1"),
            _seatbelt_record(9200, 0.75, track_id="8"),
        ],
        "lower": [
            _seatbelt_record(1400, 0.20, track_id="1"),
            _seatbelt_record(9400, 0.75, track_id="8"),
        ],
    }
    conservative = {
        source: [dict(record) for record in records]
        for source, records in primary.items()
    }

    events = _seatbelt_events_from_records(
        input_path=Path("video.mp4"),
        primary_records=primary,
        conservative_records=conservative,
    )

    assert len(events) == 1
    assert events[0]["track_id"] == "seatbelt:1"
    assert events[0]["derived_labels"] == ["seatbelt:absent"]


def _final(label: str, raw_label: str, score: float) -> dict[str, object]:
    return {
        "label": label,
        "raw_label": raw_label,
        "score": score,
        "ts_ms": 1000,
        "source": "largest",
    }


def _seatbelt_records(
    *,
    seatbelt_prob: float,
) -> dict[str, list[dict[str, object]]]:
    return {
        "largest": [_seatbelt_record(1000, seatbelt_prob)],
        "rightmost": [_seatbelt_record(1500, seatbelt_prob)],
        "lower": [_seatbelt_record(1000, seatbelt_prob)],
    }


def _seatbelt_record(
    ts_ms: int,
    seatbelt_prob: float,
    *,
    track_id: str | None = None,
) -> dict[str, object]:
    return {
        "ts_ms": ts_ms,
        "det": None if track_id is None else {"track_id": track_id, "area": float(ts_ms)},
        "prob": _probability(seatbelt_prob),
    }


def _probability(seatbelt_probability: float) -> dict[str, object]:
    no_seatbelt_probability = 1.0 - seatbelt_probability
    if seatbelt_probability >= no_seatbelt_probability:
        return {
            "label": "seatbelt",
            "seatbelt": seatbelt_probability,
            "no_seatbelt": no_seatbelt_probability,
            "conf": seatbelt_probability,
        }
    return {
        "label": "no_seatbelt",
        "seatbelt": seatbelt_probability,
        "no_seatbelt": no_seatbelt_probability,
        "conf": no_seatbelt_probability,
    }
