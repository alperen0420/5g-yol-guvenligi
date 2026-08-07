"""Native-resolution plate consensus for low-resolution delivery videos."""

from __future__ import annotations

import re
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from pipeline.config import load_yaml
from pipeline.delivery.track_hints import VehicleTrackHint, load_primary_vehicle_track_hints


MODEL_NAME = "native-resolution-temporal-consensus"
_PLATE_PATTERN = re.compile(r"^[0-9]{2}[A-Z]{1,3}[0-9]{2,4}$")


@dataclass(frozen=True, slots=True)
class NativePlateObservation:
    text: str
    confidence: float
    track_id: str
    ts_ms: int


def run_native_plate_selector(
    *,
    input_path: Path | str,
    analysis_input_path: Path | str,
    app_root: Path | str,
    config_path: Path | str,
    run_dir: Path | str | None = None,
    samples_per_track: int = 12,
) -> list[dict[str, Any]]:
    """Recover vehicle identity from native frames when analysis used upscaling.

    Super-resolution improves appearance-oriented tasks, but reconstructed
    characters can alter OCR. This selector reuses the primary-vehicle tracks
    produced by the canonical pipeline and reads the plate from the aligned
    native frames. High-resolution and unchanged inputs bypass the selector.
    """

    import cv2

    from pipeline.runtime.components import PaddleOCROnnxModel, PlateDetectorModel

    input_path = Path(input_path)
    analysis_input_path = Path(analysis_input_path)
    app_root = Path(app_root)
    source_meta = _video_metadata(input_path)
    analysis_meta = _video_metadata(analysis_input_path)
    if source_meta is None or analysis_meta is None:
        return []
    source_width, source_height, source_fps = source_meta
    analysis_width, analysis_height, _analysis_fps = analysis_meta
    if source_width >= analysis_width or source_height >= analysis_height:
        return []

    hints = load_primary_vehicle_track_hints(run_dir)
    representatives = select_balanced_plate_hints(
        hints,
        frame_width=analysis_width,
        frame_height=analysis_height,
        samples_per_track=samples_per_track,
    )
    if not representatives:
        return []

    config = load_yaml(config_path)
    plate_config = config["plate_detector"]
    ocr_config = config["ocr_consensus"]
    plate_detector = PlateDetectorModel(
        _resolve_path(app_root, plate_config["model_path"]),
        float(plate_config["score_threshold"]),
        image_size=int(plate_config.get("image_size", 960)),
    )
    ocr_model = PaddleOCROnnxModel(
        allowlist=ocr_config.get("allowlist"),
        min_text_length=int(ocr_config["min_text_length"]),
        max_text_length=int(ocr_config["max_text_length"]),
        min_confidence=float(ocr_config["min_confidence"]),
        bbox_expand_ratio=float(ocr_config["bbox_expand_ratio"]),
        clahe_clip_limit=float(ocr_config["clahe_clip_limit"]),
        bilateral_diameter=int(ocr_config["bilateral_diameter"]),
        upscale_factor=float(ocr_config["upscale_factor"]),
        det_model_path=_resolve_path(app_root, ocr_config["det_model_path"]),
        rec_model_path=_resolve_path(app_root, ocr_config["rec_model_path"]),
        rec_char_dict_path=_resolve_path(app_root, ocr_config["rec_char_dict_path"]),
    )

    observations: list[NativePlateObservation] = []
    cap = cv2.VideoCapture(str(input_path))
    try:
        for hint in representatives:
            cap.set(cv2.CAP_PROP_POS_FRAMES, _frame_index_for_timestamp(hint.ts_ms, source_fps))
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            vehicle_bbox = scale_vehicle_bbox(
                hint.bbox_xyxy,
                source_width=source_width,
                source_height=source_height,
                analysis_width=analysis_width,
                analysis_height=analysis_height,
            )
            if vehicle_bbox is None:
                continue
            plate_detection = plate_detector.predict_vehicle(frame, vehicle_bbox)
            if plate_detection is None:
                continue
            result = ocr_model.predict_plate(frame, plate_detection.bbox)
            text = normalize_plate(result.text)
            if text is None or result.confidence is None:
                continue
            observations.append(
                NativePlateObservation(
                    text=text,
                    confidence=float(result.confidence),
                    track_id=hint.track_id,
                    ts_ms=hint.ts_ms,
                )
            )
    finally:
        cap.release()

    consensus = choose_plate_consensus(observations)
    if consensus is None:
        return []
    plate_text, confidence, support, track_support, timestamp_ms = consensus
    return [
        {
            "video_or_stream_id": input_path.name,
            "track_id": "native-plate-summary",
            "ts_ms": timestamp_ms,
            "analysis_scope": "vehicle_identity",
            "plate_text": plate_text,
            "ocr_conf": round(confidence, 4),
            "plate_text_model": MODEL_NAME,
            "plate_observation_count": support,
            "plate_track_support": track_support,
        }
    ]


def select_balanced_plate_hints(
    hints: Iterable[VehicleTrackHint],
    *,
    frame_width: int,
    frame_height: int,
    samples_per_track: int = 12,
) -> list[VehicleTrackHint]:
    """Sample every primary scene fragment without over-weighting long tracks."""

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
        candidates = clean if len(clean) >= 2 else ordered
        if not candidates:
            continue
        count = min(max(1, int(samples_per_track)), len(candidates))
        indices = _interior_sample_indices(len(candidates), count)
        selected.extend(candidates[index] for index in indices)
    return sorted(selected, key=lambda hint: (hint.ts_ms, hint.track_id))


def choose_plate_consensus(
    observations: Iterable[NativePlateObservation],
    *,
    min_support: int = 2,
) -> tuple[str, float, int, int, int] | None:
    """Choose the dominant valid plate while consolidating OCR-near variants."""

    values = list(observations)
    if len(values) < min_support:
        return None
    counts = Counter(item.text for item in values)
    ordered_tokens = sorted(
        counts,
        key=lambda token: (
            counts[token],
            statistics.fmean(item.confidence for item in values if item.text == token),
            len(token),
            token,
        ),
        reverse=True,
    )
    clusters: list[list[str]] = []
    for token in ordered_tokens:
        target = next(
            (cluster for cluster in clusters if min(_edit_distance(token, member) for member in cluster) <= 1),
            None,
        )
        if target is None:
            clusters.append([token])
        else:
            target.append(token)

    def cluster_score(cluster: list[str]) -> tuple[int, int, float]:
        rows = [item for item in values if item.text in cluster]
        return (
            len(rows),
            len({item.track_id for item in rows}),
            statistics.fmean(item.confidence for item in rows),
        )

    winning_cluster = max(clusters, key=cluster_score)
    winning_rows = [item for item in values if item.text in winning_cluster]
    if len(winning_rows) < min_support:
        return None
    representative = max(
        winning_cluster,
        key=lambda token: (
            counts[token],
            statistics.fmean(item.confidence for item in values if item.text == token),
            len(token),
            token,
        ),
    )
    representative_rows = [item for item in winning_rows if item.text == representative]
    confidence = statistics.fmean(item.confidence for item in representative_rows)
    track_support = len({item.track_id for item in winning_rows})
    timestamp_ms = int(statistics.median(item.ts_ms for item in representative_rows))
    return representative, float(confidence), len(winning_rows), track_support, timestamp_ms


def normalize_plate(value: Any) -> str | None:
    token = re.sub(r"[^A-Z0-9]", "", str(value or "").upper())
    return token if _PLATE_PATTERN.fullmatch(token) else None


def scale_vehicle_bbox(
    bbox_xyxy: tuple[int, int, int, int],
    *,
    source_width: int,
    source_height: int,
    analysis_width: int,
    analysis_height: int,
):  # noqa: ANN201 - imported lazily with the model stack
    from pipeline.schemas import BoundingBox

    if min(source_width, source_height, analysis_width, analysis_height) <= 0:
        return None
    x_min, y_min, x_max, y_max = bbox_xyxy
    scale_x = source_width / float(analysis_width)
    scale_y = source_height / float(analysis_height)
    mapped = (
        max(0, min(source_width - 1, int(round(x_min * scale_x)))),
        max(0, min(source_height - 1, int(round(y_min * scale_y)))),
        max(1, min(source_width, int(round(x_max * scale_x)))),
        max(1, min(source_height, int(round(y_max * scale_y)))),
    )
    if mapped[2] <= mapped[0] or mapped[3] <= mapped[1]:
        return None
    return BoundingBox(x_min=mapped[0], y_min=mapped[1], x_max=mapped[2], y_max=mapped[3])


def _video_metadata(path: Path) -> tuple[int, int, float] | None:
    import cv2

    cap = cv2.VideoCapture(str(path))
    try:
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
    finally:
        cap.release()
    if width <= 0 or height <= 0 or fps <= 0.0:
        return None
    return width, height, fps


def _is_clean_vehicle_view(hint: VehicleTrackHint, *, frame_width: int, frame_height: int) -> bool:
    x_min, y_min, x_max, y_max = hint.bbox_xyxy
    margin_x = max(2, round(frame_width * 0.005))
    margin_y = max(2, round(frame_height * 0.005))
    if x_min <= margin_x or y_min <= margin_y or x_max >= frame_width - margin_x or y_max >= frame_height - margin_y:
        return False
    width = max(1, x_max - x_min)
    height = max(1, y_max - y_min)
    area_ratio = (width * height) / max(1.0, float(frame_width * frame_height))
    return 0.012 <= area_ratio <= 0.65 and 0.60 <= width / height <= 3.5


def _interior_sample_indices(length: int, count: int) -> list[int]:
    if count >= length:
        return list(range(length))
    available = set(range(length))
    selected: list[int] = []
    for index in range(count):
        target = (index + 1) * (length - 1) / (count + 1)
        chosen = min(available, key=lambda candidate: (abs(candidate - target), candidate))
        available.remove(chosen)
        selected.append(chosen)
    return sorted(selected)


def _frame_index_for_timestamp(ts_ms: int, fps: float) -> int:
    return max(0, int(round(float(ts_ms) * float(fps) / 1000.0)))


def _resolve_path(root: Path, value: str | Path) -> Path:
    path = Path(value)
    return path if path.is_absolute() else root / path


def _edit_distance(first: str, second: str) -> int:
    previous = list(range(len(second) + 1))
    for first_index, first_char in enumerate(first, 1):
        current = [first_index]
        for second_index, second_char in enumerate(second, 1):
            current.append(
                min(
                    current[-1] + 1,
                    previous[second_index] + 1,
                    previous[second_index - 1] + (first_char != second_char),
                )
            )
        previous = current
    return previous[-1]
