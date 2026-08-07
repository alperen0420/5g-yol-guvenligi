"""Helpers for canonical filtered in-cabin supporting object detection."""

from __future__ import annotations

import re
from dataclasses import dataclass

from pipeline.runtime.components import ObjectDetectionResult
from pipeline.schemas import BoundingBox


CABIN_OBJECT_PROMPTS = [
    "bottle",
    "cup",
    "can",
    "bag",
    "backpack",
    "handbag",
    "tissue box",
    "tablet",
    "plush toy",
    "teddy bear",
    "stuffed animal",
    "jacket",
    "umbrella",
]

_CANONICAL_LABEL_MAP = {
    "bottle": "cabin:bottle",
    "water bottle": "cabin:bottle",
    "plastic bottle": "cabin:bottle",
    "transparent bottle": "cabin:bottle",
    "drinking bottle": "cabin:bottle",
    "hand holding bottle": "cabin:bottle",
    "cup": "cabin:cup",
    "can": "cabin:can",
    "bag": "cabin:bag",
    "backpack": "cabin:backpack",
    "handbag": "cabin:handbag",
    "box": "cabin:box",
    "book": "cabin:book",
    "paper": "cabin:paper",
    "tissue box": "cabin:tissue_box",
    "tablet": "cabin:tablet",
    "computer": "cabin:computer",
    "laptop": "cabin:laptop",
    "laptop computer": "cabin:laptop",
    "notebook computer": "cabin:laptop",
    "toy": "cabin:toy",
    "plush toy": "cabin:toy",
    "teddy bear": "cabin:toy",
    "stuffed animal": "cabin:toy",
    "child seat": "cabin:child_seat",
    "helmet": "cabin:helmet",
    "jacket": "cabin:jacket",
    "umbrella": "cabin:umbrella",
}

_LABEL_ALIASES = {
    "tissuebox": "tissue box",
    "tissue-box": "tissue box",
    "childseat": "child seat",
    "child-seat": "child seat",
    "back pack": "backpack",
    "hand bag": "handbag",
    "paper bag": "bag",
    "notebook pc": "notebook computer",
    "laptop pc": "laptop computer",
}

_BLACKLIST = {
    "cell phone",
    "phone",
    "smartphone",
    "cigarette",
    "person",
    "face",
    "hand",
}


@dataclass(slots=True)
class CabinObjectFilterStats:
    kept_count: int = 0
    rejected_blacklist: int = 0
    rejected_unknown: int = 0
    rejected_overlap: int = 0
    rejected_geometry: int = 0
    rejected_disabled: int = 0
    rejected_duplicate: int = 0
    post_filter_overlap_violations: int = 0


def normalize_cabin_label(raw_label: str) -> str | None:
    lowered = raw_label.strip().lower()
    if not lowered:
        return None
    if lowered.startswith("cabin:"):
        return lowered if lowered in _CANONICAL_LABEL_MAP.values() else None
    normalized = re.sub(r"[_\-]+", " ", lowered)
    normalized = re.sub(r"[^a-z0-9 ]+", "", normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    if not normalized:
        return None
    normalized = _LABEL_ALIASES.get(normalized, normalized)
    if normalized in _BLACKLIST:
        return None
    return _CANONICAL_LABEL_MAP.get(normalized)


def bbox_iou(first: BoundingBox | None, second: BoundingBox | None) -> float:
    if first is None or second is None:
        return 0.0
    inter_x_min = max(first.x_min, second.x_min)
    inter_y_min = max(first.y_min, second.y_min)
    inter_x_max = min(first.x_max, second.x_max)
    inter_y_max = min(first.y_max, second.y_max)
    if inter_x_max <= inter_x_min or inter_y_max <= inter_y_min:
        return 0.0
    intersection = (inter_x_max - inter_x_min) * (inter_y_max - inter_y_min)
    union = first.area + second.area - intersection
    if union <= 0:
        return 0.0
    return float(intersection / union)


def bbox_center_inside(candidate: BoundingBox, region: BoundingBox | None) -> bool:
    if region is None:
        return False
    center_x = (candidate.x_min + candidate.x_max) / 2.0
    center_y = (candidate.y_min + candidate.y_max) / 2.0
    return region.x_min <= center_x <= region.x_max and region.y_min <= center_y <= region.y_max


def build_cabin_exclusion_regions(
    *,
    face_anchor_bbox: BoundingBox | None,
    driver_roi_bbox: BoundingBox | None,
    phone_search_roi: BoundingBox | None,
    mouth_roi: BoundingBox | None,
    phone_boxes: list[ObjectDetectionResult],
    cigarette_boxes: list[ObjectDetectionResult],
) -> list[BoundingBox]:
    regions = [
        region
        for region in [face_anchor_bbox, driver_roi_bbox, phone_search_roi, mouth_roi]
        if region is not None
    ]
    regions.extend(box.bbox for box in phone_boxes)
    regions.extend(box.bbox for box in cigarette_boxes)
    return regions


def _deduplicate_canonical_boxes(
    detections: list[ObjectDetectionResult],
    *,
    iou_threshold: float = 0.85,
) -> tuple[list[ObjectDetectionResult], int]:
    kept: list[ObjectDetectionResult] = []
    rejected = 0
    for detection in sorted(detections, key=lambda item: item.confidence, reverse=True):
        duplicate = any(
            detection.label == existing.label and bbox_iou(detection.bbox, existing.bbox) >= iou_threshold
            for existing in kept
        )
        if duplicate:
            rejected += 1
            continue
        kept.append(detection)
    return kept, rejected


def filter_cabin_object_detections(
    detections: list[ObjectDetectionResult],
    exclusion_regions: list[BoundingBox],
    *,
    exclusion_iou_threshold: float,
    vehicle_bbox: BoundingBox | None = None,
    disabled_labels: set[str] | None = None,
    max_box_area_ratio: float | None = None,
    max_box_width_ratio: float | None = None,
    max_box_height_ratio: float | None = None,
) -> tuple[list[ObjectDetectionResult], CabinObjectFilterStats]:
    stats = CabinObjectFilterStats()
    filtered: list[ObjectDetectionResult] = []
    for detection in detections:
        normalized_label = normalize_cabin_label(detection.label)
        if normalized_label is None:
            lowered = detection.label.strip().lower()
            if lowered in _BLACKLIST:
                stats.rejected_blacklist += 1
            else:
                stats.rejected_unknown += 1
            continue
        if disabled_labels is not None and normalized_label in disabled_labels:
            stats.rejected_disabled += 1
            continue
        if vehicle_bbox is not None:
            vehicle_width = max(1.0, float(vehicle_bbox.x_max - vehicle_bbox.x_min))
            vehicle_height = max(1.0, float(vehicle_bbox.y_max - vehicle_bbox.y_min))
            vehicle_area = max(1.0, float(vehicle_bbox.area))
            box_width = float(detection.bbox.x_max - detection.bbox.x_min)
            box_height = float(detection.bbox.y_max - detection.bbox.y_min)
            box_area = max(1.0, float(detection.bbox.area))
            if (
                (max_box_area_ratio is not None and (box_area / vehicle_area) > max_box_area_ratio)
                or (max_box_width_ratio is not None and (box_width / vehicle_width) > max_box_width_ratio)
                or (max_box_height_ratio is not None and (box_height / vehicle_height) > max_box_height_ratio)
            ):
                stats.rejected_geometry += 1
                continue
        overlaps_exclusion = any(
            bbox_iou(detection.bbox, region) > exclusion_iou_threshold or bbox_center_inside(detection.bbox, region)
            for region in exclusion_regions
        )
        if overlaps_exclusion:
            stats.rejected_overlap += 1
            continue
        filtered.append(
            ObjectDetectionResult(
                label=normalized_label,
                confidence=detection.confidence,
                bbox=detection.bbox,
            )
        )
    filtered, stats.rejected_duplicate = _deduplicate_canonical_boxes(filtered)
    stats.kept_count = len(filtered)
    stats.post_filter_overlap_violations = sum(
        1
        for detection in filtered
        for region in exclusion_regions
        if bbox_iou(detection.bbox, region) > exclusion_iou_threshold or bbox_center_inside(detection.bbox, region)
    )
    return filtered, stats
