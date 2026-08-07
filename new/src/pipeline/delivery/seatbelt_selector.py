"""Seatbelt selector used by the official single-video delivery entrypoint."""

from __future__ import annotations

import statistics
from pathlib import Path
from typing import Any

import cv2

from pipeline.delivery.track_hints import VehicleTrackHint, load_primary_vehicle_track_hints, select_vehicle_track_hint


SEATBELT_PRIMARY_MODEL_PATH = Path("artifacts") / "models" / "seatbelt_classifier" / "combined_yolov8n_cls" / "best.pt"
SEATBELT_CONSERVATIVE_MODEL_PATH = (
    Path("artifacts")
    / "models"
    / "seatbelt_selector"
    / "public40_selector_v1"
    / "models"
    / "seatbelt_classifier"
    / "public_yolov8n_cls_40"
    / "best.pt"
)
SEATBELT_MODEL_PATH = SEATBELT_PRIMARY_MODEL_PATH
VEHICLE_MODEL_PATH = Path("yolov8s.pt")
VEHICLE_CLASS_NAMES = {"car", "truck", "bus"}
PRIMARY_PRESENT_STRONG_SCORE = 0.80
CONSERVATIVE_ABSENT_WEAK_SCORE = 0.60
SEATBELT_BATCH_SIZE = 24


def run_seatbelt_selector(
    *,
    input_path: Path | str,
    app_root: Path | str,
    run_dir: Path | str | None = None,
    sample_interval_s: float = 0.5,
) -> list[dict[str, Any]]:
    """Return runtime-style seatbelt events for the official exporter."""

    input_path = Path(input_path)
    app_root = Path(app_root)
    primary_classifier_path = app_root / SEATBELT_PRIMARY_MODEL_PATH
    conservative_classifier_path = app_root / SEATBELT_CONSERVATIVE_MODEL_PATH
    vehicle_model_path = app_root / VEHICLE_MODEL_PATH
    _require_file(primary_classifier_path)
    _require_file(conservative_classifier_path)

    from ultralytics import YOLO

    primary_classifier = YOLO(str(primary_classifier_path))
    conservative_classifier = YOLO(str(conservative_classifier_path))
    primary_class_names = {int(index): str(name) for index, name in primary_classifier.names.items()}
    conservative_class_names = {int(index): str(name) for index, name in conservative_classifier.names.items()}
    _require_classifier_classes(primary_class_names)
    _require_classifier_classes(conservative_class_names)

    samples = _sample_timestamps(input_path, sample_interval_s=sample_interval_s)
    if not samples:
        return []

    primary_records = {"largest": [], "rightmost": [], "lower": []}
    conservative_records = {"largest": [], "rightmost": [], "lower": []}
    track_hints = load_primary_vehicle_track_hints(run_dir)
    use_primary_track = bool(track_hints)
    vehicle_model = None
    vehicle_class_ids: set[int] = set()
    if not use_primary_track:
        _require_file(vehicle_model_path)
        vehicle_model = YOLO(str(vehicle_model_path))
        vehicle_class_ids = {
            int(index)
            for index, name in vehicle_model.names.items()
            if str(name).casefold() in VEHICLE_CLASS_NAMES
        }

    pending_frames: list[tuple[int, Any, dict[str, Any] | None, dict[str, Any] | None, dict[str, Any] | None]] = []
    cap = cv2.VideoCapture(str(input_path))
    try:
        for ts_ms in samples:
            cap.set(cv2.CAP_PROP_POS_MSEC, float(ts_ms))
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            track_hint = select_vehicle_track_hint(track_hints, ts_ms, max_gap_ms=1000)
            if use_primary_track and track_hint is None:
                continue
            if track_hint is not None:
                tracked = _detection_from_track_hint(track_hint, frame.shape)
                largest = lower = rightmost = tracked
            else:
                detections = _detect_vehicles(vehicle_model, frame, vehicle_class_ids)
                largest = _select_vehicle_for_seatbelt(detections, frame.shape, mode="largest")
                lower = _select_vehicle_for_seatbelt(detections, frame.shape, mode="lower")
                rightmost = _select_vehicle_for_seatbelt(detections, frame.shape, mode="rightmost")
            pending_frames.append((ts_ms, frame, largest, lower, rightmost))
            if len(pending_frames) >= SEATBELT_BATCH_SIZE:
                _append_seatbelt_frame_batch(
                    pending_frames,
                    primary_records=primary_records,
                    conservative_records=conservative_records,
                    primary_classifier=primary_classifier,
                    conservative_classifier=conservative_classifier,
                    primary_class_names=primary_class_names,
                    conservative_class_names=conservative_class_names,
                )
                pending_frames.clear()
        if pending_frames:
            _append_seatbelt_frame_batch(
                pending_frames,
                primary_records=primary_records,
                conservative_records=conservative_records,
                primary_classifier=primary_classifier,
                conservative_classifier=conservative_classifier,
                primary_class_names=primary_class_names,
                conservative_class_names=conservative_class_names,
            )
    finally:
        cap.release()

    return _seatbelt_events_from_records(
        input_path=input_path,
        primary_records=primary_records,
        conservative_records=conservative_records,
    )


def _seatbelt_events_from_records(
    *,
    input_path: Path,
    primary_records: dict[str, list[dict[str, Any]]],
    conservative_records: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    track_ids = sorted(
        {
            _record_vehicle_track_id(record)
            for records in [*primary_records.values(), *conservative_records.values()]
            for record in records
        }
    )
    events: list[dict[str, Any]] = []
    for track_id in track_ids:
        primary_final = _select_final_label(_records_for_track(primary_records, track_id))
        conservative_final = _select_final_label(_records_for_track(conservative_records, track_id))
        final = _select_dual_model_final(primary_final, conservative_final)
        if final is None or final["label"] != "seatbelt:absent":
            continue
        events.append(
            {
                "video_or_stream_id": input_path.name,
                "track_id": f"seatbelt:{track_id}",
                "ts_ms": int(final["ts_ms"]),
                "behavior_label": "normal",
                "behavior_conf": 0.0,
                "derived_labels": ["seatbelt:absent"],
                "derived_confidences": {"seatbelt:absent": float(final["score"])},
            }
        )
    return sorted(events, key=lambda event: int(event["ts_ms"]))


def _append_seatbelt_frame_batch(
    frames: list[tuple[int, Any, dict[str, Any] | None, dict[str, Any] | None, dict[str, Any] | None]],
    *,
    primary_records: dict[str, list[dict[str, Any]]],
    conservative_records: dict[str, list[dict[str, Any]]],
    primary_classifier: Any,
    conservative_classifier: Any,
    primary_class_names: dict[int, str],
    conservative_class_names: dict[int, str],
) -> None:
    primary_targets: list[tuple[list[dict[str, Any]], dict[str, Any] | None, str, str, Any, int]] = []
    conservative_targets: list[tuple[list[dict[str, Any]], dict[str, Any] | None, str, str, Any, int]] = []
    for ts_ms, frame, largest, lower, rightmost in frames:
        definitions = (
            ("largest", largest, "upper_right"),
            ("lower", lower, "upper_right"),
            ("rightmost", rightmost, "upper"),
        )
        for source, detection, crop_mode in definitions:
            primary_targets.append((primary_records[source], detection, source, crop_mode, frame, ts_ms))
            conservative_targets.append(
                (conservative_records[source], detection, source, crop_mode, frame, ts_ms)
            )
    _append_predictions_for_frames(primary_targets, primary_classifier, primary_class_names)
    _append_predictions_for_frames(
        conservative_targets,
        conservative_classifier,
        conservative_class_names,
    )


def _records_for_track(
    records: dict[str, list[dict[str, Any]]],
    track_id: str,
) -> dict[str, list[dict[str, Any]]]:
    return {
        source: [record for record in source_records if _record_vehicle_track_id(record) == track_id]
        for source, source_records in records.items()
    }


def _record_vehicle_track_id(record: dict[str, Any]) -> str:
    detection = record.get("det")
    if isinstance(detection, dict) and detection.get("track_id") not in (None, ""):
        return str(detection["track_id"])
    return "untracked"


def _require_file(path: Path) -> None:
    if not path.exists():
        raise FileNotFoundError(f"required delivery model file not found: {path}")


def _require_classifier_classes(names: dict[int, str]) -> None:
    values = {name.casefold() for name in names.values()}
    missing = {"seatbelt", "no_seatbelt"} - values
    if missing:
        raise ValueError(f"seatbelt classifier is missing classes: {sorted(missing)}")


def _sample_timestamps(path: Path, *, sample_interval_s: float) -> list[int]:
    cap = cv2.VideoCapture(str(path))
    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
        frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    finally:
        cap.release()
    if fps <= 0.0 or frame_count <= 0:
        return []
    duration_s = frame_count / fps
    timestamps: list[int] = []
    t = 0.0
    while t <= duration_s + 1e-9:
        timestamps.append(int(round(t * 1000.0)))
        t += max(0.1, float(sample_interval_s))
    return timestamps


def _detect_vehicles(model: Any, frame: Any, vehicle_class_ids: set[int]) -> list[dict[str, Any]]:
    result = model.predict(frame, conf=0.08, imgsz=960, verbose=False)[0]
    detections: list[dict[str, Any]] = []
    for box in result.boxes:
        class_id = int(box.cls[0].item())
        if class_id not in vehicle_class_ids:
            continue
        x_min, y_min, x_max, y_max = [float(value) for value in box.xyxy[0].tolist()]
        area = max(0.0, x_max - x_min) * max(0.0, y_max - y_min)
        detections.append(
            {
                "label": str(model.names[class_id]),
                "conf": float(box.conf[0].item()),
                "bbox": [x_min, y_min, x_max, y_max],
                "area": area,
                "cx": (x_min + x_max) / 2.0,
                "cy": (y_min + y_max) / 2.0,
            }
        )
    return detections


def _select_vehicle_for_seatbelt(
    detections: list[dict[str, Any]],
    frame_shape: tuple[int, ...],
    *,
    mode: str,
    track_hint: VehicleTrackHint | None = None,
) -> dict[str, Any] | None:
    if track_hint is not None:
        aligned = _select_track_aligned_detection(detections, track_hint, frame_shape)
        if aligned is not None:
            return aligned
        return None
    if mode == "largest":
        return _select_largest_car_else_largest(detections)
    if mode == "lower":
        return _select_lower_center_vehicle(detections, frame_shape)
    if mode == "rightmost":
        return _select_rightmost_car_else_largest(detections)
    raise ValueError(f"unknown seatbelt vehicle selection mode: {mode}")


def _select_track_aligned_detection(
    detections: list[dict[str, Any]],
    track_hint: VehicleTrackHint,
    frame_shape: tuple[int, ...],
) -> dict[str, Any] | None:
    hint = _detection_from_track_hint(track_hint, frame_shape)
    if hint is None:
        return None
    candidates: list[tuple[float, float, float, float, dict[str, Any]]] = []
    for detection in detections:
        overlap = _bbox_overlap_metrics(detection["bbox"], hint["bbox"])
        if not _is_track_aligned_overlap(overlap):
            continue
        candidates.append(
            (
                overlap["hint_coverage"],
                overlap["iou"],
                float(detection["area"]),
                float(detection["conf"]),
                detection,
            )
        )
    if not candidates:
        return None
    selected = max(candidates, key=lambda item: item[:4])[-1]
    selected = dict(selected)
    selected["track_id"] = track_hint.track_id
    selected["track_refined"] = True
    return selected


def _detection_from_track_hint(track_hint: VehicleTrackHint, frame_shape: tuple[int, ...]) -> dict[str, Any] | None:
    height, width = frame_shape[:2]
    x_min, y_min, x_max, y_max = [float(value) for value in track_hint.bbox_xyxy]
    x_min = max(0.0, min(float(width - 1), x_min))
    x_max = max(0.0, min(float(width), x_max))
    y_min = max(0.0, min(float(height - 1), y_min))
    y_max = max(0.0, min(float(height), y_max))
    if x_max <= x_min or y_max <= y_min:
        return None
    area = (x_max - x_min) * (y_max - y_min)
    return {
        "label": track_hint.vehicle_label or "car",
        "conf": float(track_hint.vehicle_conf),
        "bbox": [x_min, y_min, x_max, y_max],
        "area": area,
        "cx": (x_min + x_max) / 2.0,
        "cy": (y_min + y_max) / 2.0,
        "track_id": track_hint.track_id,
    }


def _bbox_overlap_metrics(first: list[float], second: list[float]) -> dict[str, float]:
    first_x_min, first_y_min, first_x_max, first_y_max = [float(value) for value in first]
    second_x_min, second_y_min, second_x_max, second_y_max = [float(value) for value in second]
    x_min = max(first_x_min, second_x_min)
    y_min = max(first_y_min, second_y_min)
    x_max = min(first_x_max, second_x_max)
    y_max = min(first_y_max, second_y_max)
    intersection = max(0.0, x_max - x_min) * max(0.0, y_max - y_min)
    first_area = max(0.0, first_x_max - first_x_min) * max(0.0, first_y_max - first_y_min)
    second_area = max(0.0, second_x_max - second_x_min) * max(0.0, second_y_max - second_y_min)
    union = first_area + second_area - intersection
    return {
        "iou": intersection / union if union > 0.0 else 0.0,
        "hint_coverage": intersection / second_area if second_area > 0.0 else 0.0,
        "area_ratio": max(first_area, second_area) / max(min(first_area, second_area), 1.0),
    }


def _is_track_aligned_overlap(overlap: dict[str, float]) -> bool:
    if overlap["area_ratio"] > 3.0:
        return False
    return overlap["iou"] >= 0.35 or overlap["hint_coverage"] >= 0.70


def _select_largest_car_else_largest(detections: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not detections:
        return None
    cars = [det for det in detections if det["label"].casefold() == "car"]
    return max(cars or detections, key=lambda det: float(det["area"]))


def _select_rightmost_car_else_largest(detections: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not detections:
        return None
    cars = [det for det in detections if det["label"].casefold() == "car"]
    return max(cars or detections, key=lambda det: (float(det["cx"]), float(det["area"])))


def _select_lower_center_vehicle(detections: list[dict[str, Any]], frame_shape: tuple[int, ...]) -> dict[str, Any] | None:
    if not detections:
        return None
    height, width = frame_shape[:2]

    def score(det: dict[str, Any]) -> float:
        center_score = 1.0 - abs(float(det["cx"]) - width / 2.0) / max(width / 2.0, 1.0)
        lower_score = float(det["cy"]) / max(float(height), 1.0)
        return float(det["area"]) * (0.72 + 0.18 * center_score + 0.10 * lower_score)

    return max(detections, key=score)


def _append_prediction(
    records: list[dict[str, Any]],
    classifier: Any,
    class_names: dict[int, str],
    frame: Any,
    detection: dict[str, Any] | None,
    *,
    ts_ms: int,
    source: str,
    crop_mode: str,
) -> None:
    crop_bbox = _crop_vehicle_bbox(frame, detection, crop_mode=crop_mode)
    if crop_bbox is None:
        return
    _append_classified_crop(
        records,
        classifier,
        class_names,
        frame,
        detection,
        crop_bbox,
        ts_ms=ts_ms,
        source=source,
        crop_mode=crop_mode,
    )


def _append_predictions(
    targets: list[tuple[list[dict[str, Any]], dict[str, Any] | None, str, str]],
    classifier: Any,
    class_names: dict[int, str],
    frame: Any,
    *,
    ts_ms: int,
) -> None:
    prepared: list[tuple[list[dict[str, Any]], dict[str, Any], str, str, list[int], tuple[int, ...]]] = []
    unique_crops: dict[tuple[int, ...], Any] = {}
    for records, detection, source, crop_mode in targets:
        crop_bbox = _crop_vehicle_bbox(frame, detection, crop_mode=crop_mode)
        if crop_bbox is None or detection is None:
            continue
        crop = _crop_frame_bbox(frame, crop_bbox)
        if crop is None:
            continue
        crop_key = tuple(crop_bbox)
        unique_crops.setdefault(crop_key, crop)
        prepared.append((records, detection, source, crop_mode, crop_bbox, crop_key))
    if not prepared:
        return
    crop_keys = list(unique_crops)
    probabilities = _classify_crops(
        classifier,
        class_names,
        [unique_crops[key] for key in crop_keys],
    )
    probability_by_crop = dict(zip(crop_keys, probabilities, strict=True))
    for records, detection, source, crop_mode, crop_bbox, crop_key in prepared:
        records.append(
            {
                "ts_ms": ts_ms,
                "source": source,
                "crop_mode": crop_mode,
                "det": detection,
                "crop_bbox": crop_bbox,
                "prob": probability_by_crop[crop_key],
            }
        )


def _append_predictions_for_frames(
    targets: list[tuple[list[dict[str, Any]], dict[str, Any] | None, str, str, Any, int]],
    classifier: Any,
    class_names: dict[int, str],
) -> None:
    prepared: list[
        tuple[list[dict[str, Any]], dict[str, Any], str, str, list[int], tuple[int, ...], int]
    ] = []
    unique_crops: dict[tuple[int, ...], Any] = {}
    for records, detection, source, crop_mode, frame, ts_ms in targets:
        crop_bbox = _crop_vehicle_bbox(frame, detection, crop_mode=crop_mode)
        if crop_bbox is None or detection is None:
            continue
        crop = _crop_frame_bbox(frame, crop_bbox)
        if crop is None:
            continue
        crop_key = (int(ts_ms), *crop_bbox)
        unique_crops.setdefault(crop_key, crop)
        prepared.append((records, detection, source, crop_mode, crop_bbox, crop_key, ts_ms))
    if not prepared:
        return
    crop_keys = list(unique_crops)
    probabilities = _classify_crops(
        classifier,
        class_names,
        [unique_crops[key] for key in crop_keys],
    )
    probability_by_crop = dict(zip(crop_keys, probabilities, strict=True))
    for records, detection, source, crop_mode, crop_bbox, crop_key, ts_ms in prepared:
        records.append(
            {
                "ts_ms": ts_ms,
                "source": source,
                "crop_mode": crop_mode,
                "det": detection,
                "crop_bbox": crop_bbox,
                "prob": probability_by_crop[crop_key],
            }
        )


def _append_classified_crop(
    records: list[dict[str, Any]],
    classifier: Any,
    class_names: dict[int, str],
    frame: Any,
    detection: dict[str, Any] | None,
    crop_bbox: list[int],
    *,
    ts_ms: int,
    source: str,
    crop_mode: str,
) -> None:
    crop = _crop_frame_bbox(frame, crop_bbox)
    if crop is None:
        return
    probability = _classify_crop(classifier, class_names, crop)
    records.append(
        {
            "ts_ms": ts_ms,
            "source": source,
            "crop_mode": crop_mode,
            "det": detection,
            "crop_bbox": crop_bbox,
            "prob": probability,
        }
    )


def _crop_vehicle(
    frame: Any,
    detection: dict[str, Any] | None,
    *,
    crop_mode: str,
) -> Any | None:
    crop_bbox = _crop_vehicle_bbox(frame, detection, crop_mode=crop_mode)
    if crop_bbox is None:
        return None
    return _crop_frame_bbox(frame, crop_bbox)


def _crop_vehicle_bbox(
    frame: Any,
    detection: dict[str, Any] | None,
    *,
    crop_mode: str,
) -> list[int] | None:
    if detection is None:
        return None
    height, width = frame.shape[:2]
    x_min, y_min, x_max, y_max = [int(round(value)) for value in detection["bbox"]]
    x_min = max(0, min(width - 1, x_min))
    x_max = max(0, min(width, x_max))
    y_min = max(0, min(height - 1, y_min))
    y_max = max(0, min(height, y_max))
    if x_max <= x_min or y_max <= y_min:
        return None
    box_width = x_max - x_min
    box_height = y_max - y_min
    if crop_mode == "upper_right":
        crop_x_min = x_min + int(round(box_width * 0.42))
        crop_x_max = x_max
    elif crop_mode == "upper":
        crop_x_min = x_min
        crop_x_max = x_max
    else:
        raise ValueError(f"unknown seatbelt crop mode: {crop_mode}")
    crop_y_min = y_min
    crop_y_max = y_min + int(round(box_height * 0.60))
    crop_x_min = max(0, min(width - 1, crop_x_min))
    crop_x_max = max(0, min(width, crop_x_max))
    crop_y_min = max(0, min(height - 1, crop_y_min))
    crop_y_max = max(0, min(height, crop_y_max))
    if crop_x_max <= crop_x_min or crop_y_max <= crop_y_min:
        return None
    return [crop_x_min, crop_y_min, crop_x_max, crop_y_max]


def _crop_frame_bbox(frame: Any, crop_bbox: list[int]) -> Any | None:
    height, width = frame.shape[:2]
    x_min, y_min, x_max, y_max = [int(value) for value in crop_bbox]
    x_min = max(0, min(width - 1, x_min))
    x_max = max(0, min(width, x_max))
    y_min = max(0, min(height - 1, y_min))
    y_max = max(0, min(height, y_max))
    if x_max - x_min < 24 or y_max - y_min < 24:
        return None
    return frame[y_min:y_max, x_min:x_max]


def _classify_crop(classifier: Any, class_names: dict[int, str], crop: Any) -> dict[str, Any]:
    return _classify_crops(classifier, class_names, [crop])[0]


def _classify_crops(
    classifier: Any,
    class_names: dict[int, str],
    crops: list[Any],
) -> list[dict[str, Any]]:
    device_name, use_half = _ultralytics_device_options()
    results = classifier.predict(
        crops,
        imgsz=320,
        batch=min(32, len(crops)),
        device=device_name,
        half=use_half,
        verbose=False,
    )
    return [_classification_probability(result, class_names) for result in results]


def _ultralytics_device_options() -> tuple[str, bool]:
    try:
        import torch
    except ModuleNotFoundError:
        return "cpu", False
    if torch.cuda.is_available():
        return "cuda:0", True
    return "cpu", False


def _classification_probability(result: Any, class_names: dict[int, str]) -> dict[str, Any]:
    values = result.probs.data.detach().cpu().numpy().tolist()
    scores = {class_names[index].casefold(): float(value) for index, value in enumerate(values)}
    seatbelt_probability = float(scores["seatbelt"])
    no_seatbelt_probability = float(scores["no_seatbelt"])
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


def _select_final_label(records: dict[str, list[dict[str, Any]]]) -> dict[str, Any] | None:
    return _select_model_final_label(records, probability_key="prob")


def _select_dual_model_final(
    primary: dict[str, Any] | None,
    conservative: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Combine the high-recall combined model with the conservative public40 model."""

    if primary is None and conservative is None:
        return None
    if primary is None:
        return _with_model_decision(conservative, "conservative_only")
    if conservative is None:
        return _with_model_decision(primary, "primary_only")

    primary_label = str(primary["label"])
    conservative_label = str(conservative["label"])
    if primary_label == conservative_label:
        return _with_model_decision(primary, "models_agree")

    if conservative_label == "seatbelt:present":
        return _with_model_decision(conservative, "conservative_present")

    if primary_label == "seatbelt:present":
        primary_score = float(primary["score"])
        conservative_score = float(conservative["score"])
        if primary_score >= PRIMARY_PRESENT_STRONG_SCORE:
            return _with_model_decision(primary, "primary_strong_present")
        if conservative_score <= CONSERVATIVE_ABSENT_WEAK_SCORE:
            return _with_model_decision(primary, "primary_present_conservative_absent_weak")

    return _with_model_decision(conservative, "fail_closed_conservative_absent")


def _with_model_decision(final: dict[str, Any] | None, decision: str) -> dict[str, Any] | None:
    if final is None:
        return None
    merged = dict(final)
    merged["model_decision"] = decision
    return merged


def _select_model_final_label(
    records: dict[str, list[dict[str, Any]]],
    *,
    probability_key: str,
) -> dict[str, Any] | None:
    largest = _average_probability_decision(records["largest"], probability_key=probability_key)
    rightmost = _average_probability_decision(records["rightmost"], probability_key=probability_key)
    lower = _majority_decision(records["lower"], probability_key=probability_key)
    if largest is None and lower is None:
        return None
    if largest is not None and rightmost is not None and largest["label"] == rightmost["label"]:
        ts_ms = _best_timestamp_for_label(records["largest"], largest["raw_label"], probability_key=probability_key)
        return {
            "label": largest["label"],
            "raw_label": largest["raw_label"],
            "score": largest["score"],
            "ts_ms": ts_ms,
            "source": "largest",
        }
    if lower is not None:
        ts_ms = _best_timestamp_for_label(records["lower"], lower["raw_label"], probability_key=probability_key)
        return {
            "label": lower["label"],
            "raw_label": lower["raw_label"],
            "score": lower["score"],
            "ts_ms": ts_ms,
            "source": "lower",
        }
    ts_ms = _best_timestamp_for_label(records["largest"], largest["raw_label"], probability_key=probability_key)
    return {
        "label": largest["label"],
        "raw_label": largest["raw_label"],
        "score": largest["score"],
        "ts_ms": ts_ms,
        "source": "largest",
    }


def _average_probability_decision(
    records: list[dict[str, Any]],
    *,
    probability_key: str,
) -> dict[str, Any] | None:
    if not records:
        return None
    seatbelt_probability = statistics.fmean(float(record[probability_key]["seatbelt"]) for record in records)
    if seatbelt_probability >= 0.5:
        return {
            "label": "seatbelt:present",
            "raw_label": "seatbelt",
            "score": round(min(1.0, max(0.0, seatbelt_probability)), 4),
        }
    return {
        "label": "seatbelt:absent",
        "raw_label": "no_seatbelt",
        "score": round(min(1.0, max(0.0, 1.0 - seatbelt_probability)), 4),
    }


def _majority_decision(
    records: list[dict[str, Any]],
    *,
    probability_key: str,
) -> dict[str, Any] | None:
    if not records:
        return None
    present = sum(1 for record in records if record[probability_key]["label"] == "seatbelt")
    absent = sum(1 for record in records if record[probability_key]["label"] == "no_seatbelt")
    if present >= absent:
        return {
            "label": "seatbelt:present",
            "raw_label": "seatbelt",
            "score": round(present / max(1, present + absent), 4),
        }
    return {
        "label": "seatbelt:absent",
        "raw_label": "no_seatbelt",
        "score": round(absent / max(1, present + absent), 4),
    }


def _best_timestamp_for_label(
    records: list[dict[str, Any]],
    raw_label: str,
    *,
    probability_key: str,
) -> int:
    matching = [record for record in records if record[probability_key]["label"] == raw_label]
    if matching:
        selected = max(
            matching,
            key=lambda record: (
                _record_detection_area(record),
                float(record[probability_key].get(raw_label, 0.0)),
                int(record["ts_ms"]),
            ),
        )
        return int(selected["ts_ms"])
    if records:
        return int(records[0]["ts_ms"])
    return 0


def _record_detection_area(record: dict[str, Any]) -> float:
    detection = record.get("det")
    if not isinstance(detection, dict):
        return 0.0
    try:
        return float(detection.get("area") or 0.0)
    except (TypeError, ValueError):
        return 0.0
