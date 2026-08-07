"""Automatic per-camera focal length estimation from orthogonal vanishing points.

The plate-metric speed scales linearly with the camera focal length, and a focal
calibrated for one camera is wrong for every other camera. This module estimates
the focal once per video/stream from the scene itself: straight background
segments are grouped into a vertical family and dominant horizontal-direction
families, a vanishing point is fitted per family, and every world-orthogonal VP
pair yields a focal candidate via ``f^2 = -(v1 - p) . (v2 - p)``.

Stability over reactivity (deliberate design):
- ONE estimate per run, computed at scene-calibration time; never updated
  frame-by-frame.
- Hard quality gates: enough segments per family, low VP fit residuals, focal
  inside a plausibility band relative to the frame width, and agreement between
  independent pairs. If any gate fails the estimate is REJECTED and the caller
  keeps the configured default focal (which itself scales with frame width), so
  the worst case is exactly today's behaviour.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from math import atan2, degrees
from typing import Any

import cv2
import numpy as np


@dataclass(slots=True)
class _Segment:
    p1: np.ndarray
    p2: np.ndarray
    angle_deg: float
    length: float


@dataclass(slots=True)
class FocalEstimate:
    accepted: bool
    focal_px: float | None
    frame_width_px: int
    reason: str
    candidates: dict[str, float] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "accepted": self.accepted,
            "focal_px": None if self.focal_px is None else round(float(self.focal_px), 2),
            "frame_width_px": int(self.frame_width_px),
            "reason": self.reason,
            "candidates": {key: round(float(value), 1) for key, value in self.candidates.items()},
            "meta": self.meta,
        }


def _normalized_angle_deg(direction: np.ndarray) -> float:
    angle = degrees(atan2(float(direction[1]), float(direction[0])))
    while angle <= -90.0:
        angle += 180.0
    while angle > 90.0:
        angle -= 180.0
    return angle


def _angle_delta(a: float, b: float) -> float:
    delta = abs(float(a) - float(b)) % 180.0
    return min(delta, 180.0 - delta)


def _detect_segments(gray: np.ndarray, min_length_px: float) -> list[_Segment]:
    equalized = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
    blur = cv2.GaussianBlur(equalized, (3, 3), 0)
    segments: list[_Segment] = []

    def add(x1: float, y1: float, x2: float, y2: float) -> None:
        p1 = np.array([x1, y1], dtype=np.float64)
        p2 = np.array([x2, y2], dtype=np.float64)
        delta = p2 - p1
        length = float(np.linalg.norm(delta))
        if length < min_length_px:
            return
        angle = _normalized_angle_deg(delta)
        # Segments aligned with the image axes to within ~1.5 degrees are
        # suspicious: vehicle-mask rectangle borders and frame edges produce
        # exactly axis-aligned lines that would poison the vanishing points.
        if _angle_delta(angle, 0.0) < 1.5 or _angle_delta(angle, 90.0) < 1.5:
            return
        segments.append(_Segment(p1=p1, p2=p2, angle_deg=angle, length=length))

    if hasattr(cv2, "createLineSegmentDetector"):
        try:
            lines = cv2.createLineSegmentDetector(0).detect(blur)[0]
            if lines is not None:
                for x1, y1, x2, y2 in lines[:, 0, :]:
                    add(float(x1), float(y1), float(x2), float(y2))
        except cv2.error:
            pass
    edges = cv2.Canny(blur, 55, 150)
    hough = cv2.HoughLinesP(
        edges, 1, np.pi / 180, threshold=45, minLineLength=int(min_length_px), maxLineGap=20
    )
    if hough is not None:
        for x1, y1, x2, y2 in hough[:, 0, :]:
            add(float(x1), float(y1), float(x2), float(y2))
    return segments


def _family_arrays(segments: list[_Segment]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Precompute (midpoints[n,2], unit directions[n,2], lengths[n]) once."""
    midpoints = np.asarray([(s.p1 + s.p2) * 0.5 for s in segments], dtype=np.float64)
    directions = np.asarray([s.p2 - s.p1 for s in segments], dtype=np.float64)
    lengths = np.linalg.norm(directions, axis=1)
    directions = directions / np.maximum(lengths[:, None], 1e-9)
    return midpoints, directions, lengths


def _angular_residuals_deg_fast(
    point: np.ndarray, midpoints: np.ndarray, directions: np.ndarray
) -> np.ndarray:
    """Angle (deg) between each segment direction and its direction to the VP.

    Scale-invariant: a distant (near-infinity) VP from a near-parallel family
    yields tiny angles, whereas an absolute pixel residual would explode there.
    Fully vectorised — this runs inside the RANSAC loop.
    """
    to_vp = point[None, :] - midpoints
    norms = np.linalg.norm(to_vp, axis=1)
    cosine = np.abs(np.einsum("ij,ij->i", to_vp, directions)) / np.maximum(norms, 1e-9)
    return np.degrees(np.arccos(np.clip(cosine, -1.0, 1.0)))


def _angular_residuals_deg(point: np.ndarray, segments: list[_Segment]) -> np.ndarray:
    midpoints, directions, _ = _family_arrays(segments)
    return _angular_residuals_deg_fast(point, midpoints, directions)


def _fit_vanishing_point(segments: list[_Segment]) -> tuple[np.ndarray | None, float | None, int]:
    """RANSAC + length-weighted least-squares VP.

    Returns (vp, median angular residual in degrees over inliers, inlier count).
    """

    def solve(items: list[_Segment]) -> np.ndarray | None:
        rows: list[np.ndarray] = []
        targets: list[float] = []
        weights: list[float] = []
        for segment in items:
            line = np.cross(
                np.array([segment.p1[0], segment.p1[1], 1.0], dtype=np.float64),
                np.array([segment.p2[0], segment.p2[1], 1.0], dtype=np.float64),
            )
            norm = float(np.linalg.norm(line[:2]))
            if norm <= 1e-9:
                continue
            line = line / norm
            rows.append(line[:2])
            targets.append(-float(line[2]))
            weights.append(segment.length)
        if len(rows) < 2:
            return None
        a = np.asarray(rows, dtype=np.float64)
        b = np.asarray(targets, dtype=np.float64)
        w = np.sqrt(np.asarray(weights, dtype=np.float64) / max(max(weights), 1e-9))
        point, *_ = np.linalg.lstsq(a * w[:, None], b * w, rcond=None)
        return point.astype(np.float64)

    if len(segments) < 4:
        point = solve(segments)
        if point is None:
            return None, None, 0
        return point, float(np.median(_angular_residuals_deg(point, segments))), len(segments)

    # RANSAC: real scenes mix structural lines with clutter at similar image
    # angles; a global least-squares fit is dominated by the clutter. Sample
    # segment pairs, intersect, and keep the VP with the strongest
    # length-weighted angular consensus, then refit on its inliers.
    rng = np.random.default_rng(11)
    midpoints, directions, lengths = _family_arrays(segments)
    best_inliers: np.ndarray | None = None
    best_score = 0.0
    inlier_angle_deg = 1.0
    for _ in range(240):
        i, j = rng.choice(len(segments), size=2, replace=False)
        l1 = np.cross([*segments[i].p1, 1.0], [*segments[i].p2, 1.0])
        l2 = np.cross([*segments[j].p1, 1.0], [*segments[j].p2, 1.0])
        cross = np.cross(l1, l2)
        if abs(cross[2]) < 1e-9:
            continue
        candidate = np.asarray(cross[:2] / cross[2], dtype=np.float64)
        angles = _angular_residuals_deg_fast(candidate, midpoints, directions)
        inliers = angles <= inlier_angle_deg
        score = float(lengths[inliers].sum())
        if score > best_score:
            best_score = score
            best_inliers = inliers
    if best_inliers is None or int(best_inliers.sum()) < 3:
        return None, None, 0
    consensus = [segment for segment, ok in zip(segments, best_inliers) if ok]
    point = solve(consensus)
    if point is None:
        return None, None, 0
    residual = float(np.median(_angular_residuals_deg(point, consensus)))
    return point, residual, len(consensus)


def _focal_from_orthogonal_vps(v1: np.ndarray, v2: np.ndarray, principal: np.ndarray) -> float | None:
    f_squared = -float(
        (v1[0] - principal[0]) * (v2[0] - principal[0])
        + (v1[1] - principal[1]) * (v2[1] - principal[1])
    )
    if f_squared <= 0.0 or not np.isfinite(f_squared):
        return None
    return float(np.sqrt(f_squared))


def _cluster_by_angle(segments: list[_Segment], linkage_deg: float = 10.0) -> list[list[_Segment]]:
    """Greedy 1D angle clustering (circular over 180 degrees).

    Cluster centers are length-weighted running means (incremental), so the
    pass stays O(n * k) with tiny constants even on cluttered backgrounds.
    """
    remaining = sorted(segments, key=lambda s: s.angle_deg)
    clusters: list[list[_Segment]] = []
    centers: list[float] = []
    center_weights: list[float] = []
    for segment in remaining:
        placed = False
        for index, center in enumerate(centers):
            if _angle_delta(segment.angle_deg, center) <= linkage_deg:
                clusters[index].append(segment)
                weight = center_weights[index] + segment.length
                # circular-safe incremental update: walk the center toward the
                # new angle along the short arc
                delta = ((segment.angle_deg - center + 90.0) % 180.0) - 90.0
                centers[index] = center + delta * (segment.length / weight)
                center_weights[index] = weight
                placed = True
                break
        if not placed:
            clusters.append([segment])
            centers.append(segment.angle_deg)
            center_weights.append(segment.length)
    clusters.sort(key=lambda c: -sum(s.length for s in c))
    return clusters


def estimate_focal_from_gray(
    background_gray: np.ndarray,
    *,
    analysis_width: int = 1280,
    min_segments_per_family: int = 8,
    max_vp_angle_deg: float = 1.5,
    min_focal_per_width: float = 0.4,
    max_focal_per_width: float = 1.4,
    max_pair_spread: float = 1.35,
) -> FocalEstimate:
    """Estimate the focal length (in ORIGINAL frame pixels) from one gray background."""
    source_height, source_width = background_gray.shape[:2]
    scale = 1.0
    gray = background_gray
    if source_width > analysis_width:
        scale = analysis_width / float(source_width)
        gray = cv2.resize(
            background_gray,
            (analysis_width, int(round(source_height * scale))),
            interpolation=cv2.INTER_AREA,
        )
    height, width = gray.shape[:2]
    principal = np.array([width * 0.5, height * 0.5], dtype=np.float64)
    min_length = max(22.0, 0.02 * width)

    segments = _detect_segments(gray, min_length)
    # Cluttered backgrounds (max-composites with ghost edges) can yield tens of
    # thousands of segments; the structure lives in the LONG ones. Hard cap for
    # bounded runtime.
    if len(segments) > 1500:
        segments = sorted(segments, key=lambda s: -s.length)[:1500]
    vertical = [s for s in segments if _angle_delta(s.angle_deg, 90.0) <= 22.0]
    horizontal = [s for s in segments if _angle_delta(s.angle_deg, 90.0) > 22.0]
    meta: dict[str, Any] = {
        "segment_count": len(segments),
        "vertical_count": len(vertical),
        "horizontal_count": len(horizontal),
        "analysis_scale": round(scale, 4),
    }

    families: list[tuple[str, list[_Segment]]] = []
    if len(vertical) >= min_segments_per_family:
        families.append(("vertical", vertical))
    horizontal_clusters = [
        cluster for cluster in _cluster_by_angle(horizontal) if len(cluster) >= min_segments_per_family
    ][:3]
    for index, cluster in enumerate(horizontal_clusters):
        families.append((f"horizontal_{index}", cluster))
    if len(families) < 2:
        return FocalEstimate(False, None, source_width, "not_enough_line_families", meta=meta)

    vps: dict[str, tuple[np.ndarray, float, float]] = {}
    for name, family in families:
        vp, residual_deg, inlier_count = _fit_vanishing_point(family)
        if (
            vp is None
            or residual_deg is None
            or residual_deg > max_vp_angle_deg
            or inlier_count < min_segments_per_family
        ):
            continue
        median_angle = float(np.median([s.angle_deg for s in family]))
        vps[name] = (vp, residual_deg, median_angle)
        meta[f"vp_{name}"] = {
            "point": [round(float(vp[0]), 1), round(float(vp[1]), 1)],
            "residual_deg": round(residual_deg, 3),
            "median_angle_deg": round(median_angle, 1),
            "segments": len(family),
            "inliers": inlier_count,
        }
    if len(vps) < 2:
        return FocalEstimate(False, None, source_width, "vanishing_points_unreliable", meta=meta)

    # World-orthogonal pairs: vertical x any horizontal family is orthogonal by
    # gravity; two horizontal families only when their image angles suggest a
    # perpendicular street structure.
    candidates: dict[str, float] = {}
    names = list(vps.keys())
    for i, first in enumerate(names):
        for second in names[i + 1:]:
            vertical_pair = "vertical" in (first, second)
            if not vertical_pair:
                separation = _angle_delta(vps[first][2], vps[second][2])
                if not 70.0 <= separation <= 110.0:
                    continue
            focal = _focal_from_orthogonal_vps(vps[first][0], vps[second][0], principal)
            if focal is None:
                continue
            focal_fullres = focal / scale
            if not (min_focal_per_width * source_width <= focal_fullres <= max_focal_per_width * source_width):
                continue
            candidates[f"{first}x{second}"] = focal_fullres
    if not candidates:
        return FocalEstimate(False, None, source_width, "no_plausible_focal_candidate", candidates, meta)

    values = np.asarray(list(candidates.values()), dtype=np.float64)
    if len(values) >= 2 and float(values.max() / max(values.min(), 1e-9)) > max_pair_spread:
        return FocalEstimate(False, None, source_width, "inconsistent_focal_pairs", candidates, meta)

    focal_px = float(np.median(values))
    meta["pair_count"] = len(values)
    return FocalEstimate(True, focal_px, source_width, "ok", candidates, meta)
