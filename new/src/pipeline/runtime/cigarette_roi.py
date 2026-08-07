"""Cigarette-detection ROI helpers."""

from __future__ import annotations

from pipeline.schemas import BoundingBox


def clip_bbox_to_region(
    bbox: BoundingBox,
    region_bbox: BoundingBox,
    frame_shape: tuple[int, int, int] | tuple[int, int],
) -> BoundingBox:
    return BoundingBox(
        x_min=max(0, max(region_bbox.x_min, bbox.x_min)),
        y_min=max(0, max(region_bbox.y_min, bbox.y_min)),
        x_max=min(int(frame_shape[1]), max(region_bbox.x_min + 1, min(region_bbox.x_max, bbox.x_max))),
        y_max=min(int(frame_shape[0]), max(region_bbox.y_min + 1, min(region_bbox.y_max, bbox.y_max))),
    )


def expand_bbox_within_region(
    bbox: BoundingBox,
    *,
    expand_ratio: float,
    region_bbox: BoundingBox,
    frame_shape: tuple[int, int, int] | tuple[int, int],
) -> BoundingBox:
    width = bbox.x_max - bbox.x_min
    height = bbox.y_max - bbox.y_min
    expanded = BoundingBox(
        x_min=max(0, int(round(bbox.x_min - (width * expand_ratio)))),
        y_min=max(0, int(round(bbox.y_min - (height * expand_ratio)))),
        x_max=max(1, int(round(bbox.x_max + (width * expand_ratio)))),
        y_max=max(1, int(round(bbox.y_max + (height * expand_ratio)))),
    )
    return clip_bbox_to_region(expanded, region_bbox, frame_shape)


def make_mouth_roi(
    face_bbox: BoundingBox,
    *,
    face_direction: str | None = None,
    region_bbox: BoundingBox,
    frame_shape: tuple[int, int, int] | tuple[int, int],
) -> BoundingBox:
    face_width = face_bbox.x_max - face_bbox.x_min
    face_height = face_bbox.y_max - face_bbox.y_min
    face_center_x = (face_bbox.x_min + face_bbox.x_max) / 2.0
    mouth_center_y = face_bbox.y_min + (0.72 * face_height)
    top_extent = 0.6 * face_height
    bottom_extent = 1.4 * face_height
    left_extent = 1.1 * face_width
    right_extent = 1.1 * face_width
    if face_direction == "sag":
        left_extent = 0.9 * face_width
        right_extent = 1.5 * face_width
    elif face_direction == "sol":
        left_extent = 1.5 * face_width
        right_extent = 0.9 * face_width
    mouth_bbox = BoundingBox(
        x_min=max(0, int(round(face_center_x - left_extent))),
        y_min=max(0, int(round(mouth_center_y - top_extent))),
        x_max=max(1, int(round(face_center_x + right_extent))),
        y_max=max(1, int(round(mouth_center_y + bottom_extent))),
    )
    return clip_bbox_to_region(mouth_bbox, region_bbox, frame_shape)


def bbox_center_ratios(
    bbox: BoundingBox,
    roi_bbox: BoundingBox,
) -> tuple[float, float]:
    roi_width = max(1.0, float(roi_bbox.x_max - roi_bbox.x_min))
    roi_height = max(1.0, float(roi_bbox.y_max - roi_bbox.y_min))
    center_x = (bbox.x_min + bbox.x_max) / 2.0
    center_y = (bbox.y_min + bbox.y_max) / 2.0
    return (
        (center_x - roi_bbox.x_min) / roi_width,
        (center_y - roi_bbox.y_min) / roi_height,
    )


def is_edge_pinned(
    bbox: BoundingBox,
    roi_bbox: BoundingBox,
    *,
    margin_ratio: float = 0.10,
) -> bool:
    center_x_ratio, center_y_ratio = bbox_center_ratios(bbox, roi_bbox)
    return (
        center_x_ratio <= margin_ratio
        or center_x_ratio >= 1.0 - margin_ratio
        or center_y_ratio <= margin_ratio
        or center_y_ratio >= 1.0 - margin_ratio
    )
