from __future__ import annotations

from pathlib import Path

from pipeline.evaluation import evaluate_pipeline
from pipeline.schemas import BoundingBox, EventRecord
from pipeline.utils.jsonl import write_jsonl


def test_evaluate_pipeline_returns_macro_f1(tmp_path: Path) -> None:
    event = EventRecord(
        event_id="evt-1",
        video_or_stream_id="video.mp4",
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
    events_path = tmp_path / "events.jsonl"
    gt_path = tmp_path / "ground_truth.jsonl"
    write_jsonl(events_path, [event])
    write_jsonl(gt_path, [event])
    report = evaluate_pipeline(events_path, gt_path)
    assert report["macro_f1"] == 1.0
