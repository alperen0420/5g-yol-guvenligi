"""Track-balanced semantic vehicle-type summary for the delivery result."""

from __future__ import annotations

import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

from pipeline.delivery.track_hints import VehicleTrackHint, load_primary_vehicle_track_hints


CLIP_MODEL_PATH = Path.home() / ".cache" / "clip" / "ViT-B-32.pt"
MODEL_NAME = "clip-temporal-consensus"
VEHICLE_TYPE_PROMPTS = {
    "sedan": ["a four door sedan passenger car", "a saloon car"],
    "suv": ["a sport utility vehicle SUV", "a crossover SUV car"],
    "hatchback": ["a hatchback passenger car"],
    "pickup": ["a pickup truck"],
    "minibus": ["a minibus passenger van"],
    "panelvan": ["a panel van cargo van"],
    "kamyon": ["a cargo truck lorry"],
}


def run_vehicle_summary_selector(
    *,
    input_path: Path | str,
    app_root: Path | str,
    run_dir: Path | str | None = None,
    samples_per_track: int = 2,
) -> list[dict[str, Any]]:
    """Return one semantic body-type event from balanced primary-track views.

    Each scene fragment contributes equally, so a long close/side view cannot
    outvote several clean frontal views merely because it contains more frames.
    The canonical fine-grained classifier remains the fallback when semantic
    evidence is unavailable.
    """

    del app_root  # The CLIP artifact is materialized in the canonical cache.
    import cv2

    from pipeline.runtime.components import ClipSemanticActionVerifierModel
    from pipeline.schemas import BoundingBox

    input_path = Path(input_path)
    hints = load_primary_vehicle_track_hints(run_dir)
    if not hints or not CLIP_MODEL_PATH.exists():
        return []

    cap = cv2.VideoCapture(str(input_path))
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        frame_width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        frame_height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        if fps <= 0.0 or frame_width <= 0 or frame_height <= 0:
            return []
        representatives = select_representative_hints(
            hints,
            frame_width=frame_width,
            frame_height=frame_height,
            samples_per_track=samples_per_track,
        )
        if not representatives:
            return []

        classifier = ClipSemanticActionVerifierModel(
            CLIP_MODEL_PATH,
            prompts=VEHICLE_TYPE_PROMPTS,
            score_thresholds={label: 0.0 for label in VEHICLE_TYPE_PROMPTS},
            min_margin=0.0,
        )
        scores_by_track: dict[str, list[dict[str, float]]] = defaultdict(list)
        timestamps: list[int] = []
        for hint in representatives:
            cap.set(cv2.CAP_PROP_POS_FRAMES, _frame_index_for_timestamp(hint.ts_ms, fps))
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            x_min, y_min, x_max, y_max = hint.bbox_xyxy
            result = classifier.predict_roi(
                frame,
                BoundingBox(x_min=x_min, y_min=y_min, x_max=x_max, y_max=y_max),
            )
            if result is None:
                continue
            scores_by_track[hint.track_id].append(dict(result.scores))
            timestamps.append(hint.ts_ms)
    finally:
        cap.release()

    aggregate = aggregate_track_scores(scores_by_track)
    if not aggregate:
        return []
    vehicle_type, confidence = max(aggregate.items(), key=lambda item: item[1])
    if confidence < 0.35:
        return []
    return [
        {
            "video_or_stream_id": input_path.name,
            "track_id": "vehicle-summary",
            "ts_ms": int(statistics.median(timestamps)) if timestamps else 0,
            "analysis_scope": "vehicle_summary",
            "vehicle_type": vehicle_type,
            "vehicle_type_label": vehicle_type,
            "vehicle_type_conf": round(float(confidence), 4),
            "vehicle_type_model": MODEL_NAME,
            "vehicle_type_scores": {label: round(float(score), 4) for label, score in aggregate.items()},
        }
    ]


def select_representative_hints(
    hints: Iterable[VehicleTrackHint],
    *,
    frame_width: int,
    frame_height: int,
    samples_per_track: int = 2,
) -> list[VehicleTrackHint]:
    """Choose early/mid, fully visible views from every scene fragment."""

    grouped: dict[str, list[VehicleTrackHint]] = defaultdict(list)
    for hint in hints:
        grouped[hint.track_id].append(hint)

    selected: list[VehicleTrackHint] = []
    for track_hints in grouped.values():
        ordered = sorted(track_hints, key=lambda hint: hint.ts_ms)
        clean = [
            hint
            for hint in ordered
            if _is_clean_vehicle_view(hint, frame_width=frame_width, frame_height=frame_height)
        ]
        candidates = clean or ordered
        if not candidates:
            continue
        count = max(1, min(int(samples_per_track), len(candidates)))
        quantiles = (0.25,) if count == 1 else (0.25, 0.45)
        used: set[int] = set()
        for quantile in quantiles[:count]:
            index = min(len(candidates) - 1, max(0, round((len(candidates) - 1) * quantile)))
            if index in used:
                unused = [candidate_index for candidate_index in range(len(candidates)) if candidate_index not in used]
                if not unused:
                    continue
                index = min(unused, key=lambda candidate_index: abs(candidate_index - index))
            used.add(index)
            selected.append(candidates[index])
    return sorted(selected, key=lambda hint: (hint.ts_ms, hint.track_id))


def aggregate_track_scores(scores_by_track: dict[str, list[dict[str, float]]]) -> dict[str, float]:
    """Average frames inside a track, then average tracks with equal weight."""

    per_track: list[dict[str, float]] = []
    for frame_scores in scores_by_track.values():
        if not frame_scores:
            continue
        labels = set().union(*(scores.keys() for scores in frame_scores))
        per_track.append(
            {
                label: statistics.fmean(float(scores.get(label, 0.0)) for scores in frame_scores)
                for label in labels
            }
        )
    if not per_track:
        return {}
    labels = set().union(*(scores.keys() for scores in per_track))
    return {
        label: statistics.fmean(float(scores.get(label, 0.0)) for scores in per_track)
        for label in labels
    }


def _is_clean_vehicle_view(hint: VehicleTrackHint, *, frame_width: int, frame_height: int) -> bool:
    x_min, y_min, x_max, y_max = hint.bbox_xyxy
    margin_x = max(2, round(frame_width * 0.01))
    margin_y = max(2, round(frame_height * 0.01))
    if x_min <= margin_x or y_min <= margin_y or x_max >= frame_width - margin_x or y_max >= frame_height - margin_y:
        return False
    area_ratio = hint.area / max(1.0, float(frame_width * frame_height))
    width = max(1, x_max - x_min)
    height = max(1, y_max - y_min)
    aspect_ratio = width / height
    return 0.025 <= area_ratio <= 0.55 and 0.75 <= aspect_ratio <= 2.8


def _frame_index_for_timestamp(ts_ms: int, fps: float) -> int:
    return max(0, int(round(float(ts_ms) * float(fps) / 1000.0)))
