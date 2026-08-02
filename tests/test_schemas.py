from __future__ import annotations

import pytest
from pydantic import ValidationError

from pipeline.schemas import BoundingBox, EventRecord, EvidenceRecord, ManifestRecord, SupportingObjectRecord


def test_bounding_box_area() -> None:
    bbox = BoundingBox(x_min=10, y_min=20, x_max=30, y_max=50)
    assert bbox.area == 600


def test_bounding_box_rejects_invalid_order() -> None:
    with pytest.raises(ValidationError):
        BoundingBox(x_min=10, y_min=20, x_max=5, y_max=10)


def test_manifest_record_validation() -> None:
    record = ManifestRecord(
        sample_id="sample-1",
        source_name="UFPR-ALPR",
        source_type="public",
        task="plate_ocr",
        split="train",
        file_path="C:/tmp/image.jpg",
        frame_ts_ms=0,
        plate_text="34ABC123",
        restricted=False,
        license_tag="MIT",
    )
    assert record.source_name == "UFPR-ALPR"


def test_event_record_validation() -> None:
    event = EventRecord(
        event_id="evt-1",
        video_or_stream_id="synthetic_sample.mp4",
        ts_ms=1,
        track_id="1",
        vehicle_bbox=BoundingBox(x_min=1, y_min=1, x_max=10, y_max=10),
        behavior_label="smoking",
        behavior_conf=0.9,
        qod_state="off",
        qod_trigger_reason="none",
        frame_hash="hash",
        model_version="v1.0.0",
    )
    assert event.behavior_label == "smoking"


def test_evidence_record_supporting_object_validation() -> None:
    evidence = EvidenceRecord(
        event_id="evt-1",
        track_id="1",
        timestamp_ms=1,
        frame_hash="hash",
        model_version="v1.1.0",
        driver_roi_bbox=BoundingBox(x_min=2, y_min=2, x_max=20, y_max=20),
        supporting_objects_pre_qod=[
            SupportingObjectRecord(
                label="cell phone",
                confidence=0.8,
                bbox=BoundingBox(x_min=3, y_min=3, x_max=10, y_max=12),
            )
        ],
        explanation_tags=["behavior:phone_call", "direct_cell_phone"],
        qod_trigger_reason="none",
    )
    assert evidence.supporting_objects_pre_qod[0].label == "cell phone"
