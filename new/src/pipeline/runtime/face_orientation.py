"""Benchmark helpers for driver face orientation evaluation."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import statistics

from pipeline.runtime.components import FaceOrientationResult


LEFT = "sol"
RIGHT = "sag"
FRONT = "on"
NO_FACE = "yuz_yok"


@dataclass(slots=True)
class OrientationBucket:
    index: int
    gt_label: str
    predicted_label: str
    frame_count: int
    face_frame_count: int
    yaw_values: list[float]
    pitch_values: list[float]
    roll_values: list[float]


def classify_face_orientation(
    orientation: FaceOrientationResult | None,
    *,
    yaw_front_threshold_deg: float,
    yaw_center_bias_deg: float = 0.0,
    yaw_right_extra_threshold_deg: float = 0.0,
) -> str:
    if orientation is None:
        return NO_FACE
    adjusted_yaw = orientation.yaw - yaw_center_bias_deg
    left_threshold = -float(yaw_front_threshold_deg)
    right_threshold = float(yaw_front_threshold_deg) + float(yaw_right_extra_threshold_deg)
    if left_threshold <= adjusted_yaw <= right_threshold:
        return FRONT
    return LEFT if adjusted_yaw < left_threshold else RIGHT


def median_orientation(
    orientations: list[FaceOrientationResult],
) -> FaceOrientationResult | None:
    if not orientations:
        return None
    return FaceOrientationResult(
        pitch=float(statistics.median(item.pitch for item in orientations)),
        yaw=float(statistics.median(item.yaw for item in orientations)),
        roll=float(statistics.median(item.roll for item in orientations)),
    )


def aggregate_interval_label(labels: list[str]) -> str:
    if not labels:
        return NO_FACE
    counts = Counter(labels)
    if counts.get(NO_FACE, 0) == len(labels):
        return NO_FACE
    if NO_FACE in counts:
        del counts[NO_FACE]
    if not counts:
        return NO_FACE
    return counts.most_common(1)[0][0]
