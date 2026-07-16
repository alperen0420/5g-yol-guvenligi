"""Benchmark-only scene geometry bootstrap using GlobustVP + zebra scale."""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

from pipeline.runtime.scene_geometry import (
    SceneLine,
    _fit_line,
    _line_distance,
    _line_intersection,
    _line_scalar,
    _merge_close_centers,
)
from pipeline.runtime.tracker import Track, TrackManager
from pipeline.schemas import BoundingBox


_STRIPE_CENTER_SPACING_M = 1.0


@dataclass(slots=True)
class SceneCalibrationV2:
    ready: bool
    confidence: float
    reason: str
    sampled_frames: int
    track_point_count: int
    stripe_count: int
    motion_axis: SceneLine | None = None
    selected_vp: tuple[float, float] | None = None
    vp_candidates: list[tuple[float, float]] = field(default_factory=list)
    stripe_centers: list[tuple[float, float]] = field(default_factory=list)
    stripe_direction: tuple[float, float] | None = None
    stripe_threshold: int | None = None
    inverse_depth_base_delta: float | None = None
    projection_scale: float | None = None
    reference_t: float | None = None
    vanishing_t: float | None = None
    track_lateral_min_m: float | None = None
    track_lateral_max_m: float | None = None
    track_longitudinal_min_m: float | None = None
    track_longitudinal_max_m: float | None = None
    motion_fit_residual_px: float | None = None
    stripe_fit_residual_px: float | None = None
    vp_line_distance_px: float | None = None
    frame_shape: tuple[int, int] | None = None
    focal_estimate: dict[str, object] | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "ready": self.ready,
            "confidence": round(float(self.confidence), 4),
            "reason": self.reason,
            "sampled_frames": int(self.sampled_frames),
            "track_point_count": int(self.track_point_count),
            "focal_estimate": self.focal_estimate,
            "stripe_count": int(self.stripe_count),
            "selected_vp": (
                None
                if self.selected_vp is None
                else {"x": round(float(self.selected_vp[0]), 2), "y": round(float(self.selected_vp[1]), 2)}
            ),
            "vp_candidates": [
                {"x": round(float(point[0]), 2), "y": round(float(point[1]), 2)}
                for point in self.vp_candidates
            ],
            "stripe_centers": [
                {"x": round(float(point[0]), 2), "y": round(float(point[1]), 2)}
                for point in self.stripe_centers
            ],
            "stripe_direction": (
                None
                if self.stripe_direction is None
                else {"x": round(float(self.stripe_direction[0]), 4), "y": round(float(self.stripe_direction[1]), 4)}
            ),
            "stripe_threshold": self.stripe_threshold,
            "inverse_depth_base_delta": None if self.inverse_depth_base_delta is None else round(float(self.inverse_depth_base_delta), 8),
            "projection_scale": None if self.projection_scale is None else round(float(self.projection_scale), 4),
            "track_lateral_min_m": None if self.track_lateral_min_m is None else round(float(self.track_lateral_min_m), 4),
            "track_lateral_max_m": None if self.track_lateral_max_m is None else round(float(self.track_lateral_max_m), 4),
            "track_longitudinal_min_m": None if self.track_longitudinal_min_m is None else round(float(self.track_longitudinal_min_m), 4),
            "track_longitudinal_max_m": None if self.track_longitudinal_max_m is None else round(float(self.track_longitudinal_max_m), 4),
            "motion_fit_residual_px": None if self.motion_fit_residual_px is None else round(float(self.motion_fit_residual_px), 3),
            "stripe_fit_residual_px": None if self.stripe_fit_residual_px is None else round(float(self.stripe_fit_residual_px), 3),
            "vp_line_distance_px": None if self.vp_line_distance_px is None else round(float(self.vp_line_distance_px), 3),
        }

    def project_ground_point(self, image_point: tuple[float, float]) -> tuple[float, float] | None:
        if (
            self.motion_axis is None
            or self.projection_scale is None
            or self.reference_t is None
            or self.vanishing_t is None
        ):
            return None
        point = np.array(image_point, dtype=np.float32)
        axis_point = np.array(self.motion_axis.point, dtype=np.float32)
        axis_dir = np.array(self.motion_axis.direction, dtype=np.float32)
        t_value = float(np.dot(point - axis_point, axis_dir))
        if t_value <= self.vanishing_t + 4.0:
            return None
        reference_depth = 1.0 / max(1e-6, float(self.reference_t - self.vanishing_t))
        depth = 1.0 / max(1e-6, float(t_value - self.vanishing_t))
        longitudinal_m = float(self.projection_scale * (reference_depth - depth))
        local_meters_per_pixel = float(
            self.projection_scale / max(1e-6, float(t_value - self.vanishing_t) ** 2)
        )
        perpendicular_dir = np.array((-axis_dir[1], axis_dir[0]), dtype=np.float32)
        lateral_px = float(np.dot(point - axis_point, perpendicular_dir))
        lateral_m = float(lateral_px * local_meters_per_pixel)
        return (lateral_m, longitudinal_m)

    def point_on_axis_for_longitudinal(self, longitudinal_m: float) -> tuple[float, float] | None:
        if (
            self.motion_axis is None
            or self.projection_scale is None
            or self.reference_t is None
            or self.vanishing_t is None
        ):
            return None
        reference_depth = 1.0 / max(1e-6, float(self.reference_t - self.vanishing_t))
        depth = reference_depth - (float(longitudinal_m) / self.projection_scale)
        if depth <= 1e-6:
            return None
        t_value = self.vanishing_t + (1.0 / depth)
        axis_point = np.array(self.motion_axis.point, dtype=np.float32)
        axis_dir = np.array(self.motion_axis.direction, dtype=np.float32)
        point = axis_point + (t_value * axis_dir)
        return (float(point[0]), float(point[1]))

    def project_world_point(self, lateral_m: float, longitudinal_m: float) -> tuple[float, float] | None:
        if (
            self.motion_axis is None
            or self.projection_scale is None
            or self.reference_t is None
            or self.vanishing_t is None
        ):
            return None
        reference_depth = 1.0 / max(1e-6, float(self.reference_t - self.vanishing_t))
        depth = reference_depth - (float(longitudinal_m) / float(self.projection_scale))
        if depth <= 1e-6:
            return None
        t_value = self.vanishing_t + (1.0 / depth)
        local_meters_per_pixel = float(
            self.projection_scale / max(1e-6, float(t_value - self.vanishing_t) ** 2)
        )
        lateral_px = float(lateral_m) / max(1e-6, local_meters_per_pixel)
        axis_point = np.array(self.motion_axis.point, dtype=np.float32)
        axis_dir = np.array(self.motion_axis.direction, dtype=np.float32)
        perpendicular_dir = np.array((-axis_dir[1], axis_dir[0]), dtype=np.float32)
        point = axis_point + (t_value * axis_dir) + (lateral_px * perpendicular_dir)
        return (float(point[0]), float(point[1]))


def _build_intrinsics(frame_shape: tuple[int, int]) -> np.ndarray:
    height, width = frame_shape
    focal = float(max(width, height))
    return np.array(
        [
            [focal, 0.0, width / 2.0],
            [0.0, focal, height / 2.0],
            [0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )


def _estimate_vanishing_points(gray_image: np.ndarray) -> tuple[bool, list[tuple[float, float]], str]:
    try:
        from globustvp.solver.core import globustvp
        from globustvp.utils.geometry import (
            compute_backprojection_normals,
            compute_line_uncertainties,
            normalize_lines,
        )
        from globustvp.utils.line_processing import detect_and_format_lines
    except ModuleNotFoundError as exc:
        msg = f"GlobustVP dependency missing: {exc}"
        return False, [], msg
    try:
        lines_2d = detect_and_format_lines(gray_image, min_length=40.0, angle_cluster_k=3)
    except ValueError as exc:
        return False, [], str(exc)
    if lines_2d.shape[1] < 6:
        return False, [], "not_enough_lines_for_globustvp"
    # Cluttered backgrounds can yield thousands of lines and the SDP solve time
    # explodes with line count (observed: hours on a 4K street composite, while
    # the sample parking-lot scenes stay far below this cap). Keep the longest
    # lines: caps the problem size without affecting simple scenes.
    # Layout is homogeneous (6, N): rows (x1, y1, 1, x2, y2, 1).
    if lines_2d.shape[1] > 250:
        lengths = np.hypot(lines_2d[3] - lines_2d[0], lines_2d[4] - lines_2d[1])
        keep = np.argsort(-lengths)[:250]
        lines_2d = lines_2d[:, keep]
    intrinsics = _build_intrinsics(gray_image.shape[:2])
    normalized_lines = normalize_lines(intrinsics, lines_2d).T
    para_lines = compute_backprojection_normals(normalized_lines)
    uncertainty = compute_line_uncertainties(normalized_lines, intrinsics, use_uncertainty=True)
    params = {
        "line_num": int(normalized_lines.shape[0]),
        "vanishing_point_num": 3,
        "c": 0.03,
        "sample_line_num": min(6, max(4, int(normalized_lines.shape[0] // 20) or 4)),
        "is_fast_solver": True,
        "eigen_threshold": 1,
        "solver": "SCS",
        # Backstop: never let one SDP run unbounded. Converged solutions are
        # unaffected; non-converged ones surface as a failed (fail-closed)
        # calibration instead of a hung pipeline.
        "solver_opts": {"max_iters": 20000, "time_limit_secs": 20.0},
        # Bound the solver's outer retry loop too (patched into our vendored
        # GlobustVP): scenes without a clean orthogonal VP triplet otherwise
        # reset and retry forever, one SDP solve per retry.
        "max_attempts": 120,
        "time_budget_secs": 45.0,
    }
    try:
        status, estimated_vps, _estimated_corrs = globustvp(normalized_lines, para_lines, uncertainty, params)
    except Exception as exc:  # noqa: BLE001 - solver failures must fail closed, not crash the run
        return False, [], f"globustvp_error:{type(exc).__name__}"
    if not status or estimated_vps.size == 0:
        return False, [], "globustvp_solver_failed"
    candidates: list[tuple[float, float]] = []
    for vp in estimated_vps:
        vp = np.asarray(vp, dtype=np.float64).reshape(3)
        image_h = intrinsics @ vp
        if abs(float(image_h[2])) <= 1e-6:
            continue
        candidates.append((float(image_h[0] / image_h[2]), float(image_h[1] / image_h[2])))
    if not candidates:
        return False, [], "globustvp_projection_failed"
    return True, candidates, "ok"


def _component_principal_direction(mask: np.ndarray) -> tuple[float, float] | None:
    points = cv2.findNonZero(mask)
    if points is None or len(points) < 8:
        return None
    coords = points.reshape(-1, 2).astype(np.float32)
    mean = np.mean(coords, axis=0)
    centered = coords - mean
    covariance = np.cov(centered.T)
    eigenvalues, eigenvectors = np.linalg.eigh(covariance)
    major_direction = eigenvectors[:, int(np.argmax(eigenvalues))]
    direction = np.asarray([major_direction[0], major_direction[1]], dtype=np.float32)
    norm = float(np.linalg.norm(direction))
    if norm <= 1e-6:
        return None
    direction = direction / norm
    if float(direction[0]) < 0.0:
        direction = -direction
    return (float(direction[0]), float(direction[1]))


def _aggregate_directions(directions: list[tuple[float, float]]) -> tuple[float, float] | None:
    if not directions:
        return None
    accumulator = np.zeros(2, dtype=np.float32)
    reference = np.asarray(directions[0], dtype=np.float32)
    for direction in directions:
        vector = np.asarray(direction, dtype=np.float32)
        if float(np.dot(vector, reference)) < 0.0:
            vector = -vector
        accumulator += vector
    norm = float(np.linalg.norm(accumulator))
    if norm <= 1e-6:
        return None
    accumulator = accumulator / norm
    if float(accumulator[0]) < 0.0:
        accumulator = -accumulator
    return (float(accumulator[0]), float(accumulator[1]))


def _detect_zebra_centers_v2(background_gray: np.ndarray) -> tuple[list[tuple[float, float]], tuple[float, float] | None, int | None, float | None]:
    height, width = background_gray.shape[:2]
    x_min = int(width * 0.74)
    x_max = int(width * 0.98)
    y_min = int(height * 0.25)
    y_max = height
    roi = background_gray[y_min:y_max, x_min:x_max]
    blurred = cv2.GaussianBlur(roi, (5, 5), 0)
    best_centers: list[tuple[float, float]] = []
    best_direction: tuple[float, float] | None = None
    best_threshold: int | None = None
    best_residual: float | None = None
    best_score = -1.0
    for threshold in (110, 100, 90, 80, 70):
        _, binary = cv2.threshold(blurred, threshold, 255, cv2.THRESH_BINARY)
        binary = cv2.morphologyEx(
            binary,
            cv2.MORPH_OPEN,
            cv2.getStructuringElement(cv2.MORPH_RECT, (21, 3)),
        )
        component_count, _labels, stats, centroids = cv2.connectedComponentsWithStats(binary)
        candidate_entries: list[tuple[tuple[float, float], tuple[float, float]]] = []
        for component_index in range(1, component_count):
            left, top, box_width, box_height, area = stats[component_index]
            aspect_ratio = box_width / max(1.0, float(box_height))
            center_x, center_y = centroids[component_index]
            global_center_x = float(x_min + center_x)
            global_center_y = float(y_min + center_y)
            if global_center_y < (height * 0.52):
                continue
            if area < 80 or box_width < 20 or box_height < 4:
                continue
            if aspect_ratio < 2.0:
                continue
            if box_width > int(roi.shape[1] * 0.88) or box_height > 40:
                continue
            component_mask = np.where(
                (binary[top : top + box_height, left : left + box_width] > 0)
                & (_labels[top : top + box_height, left : left + box_width] == component_index),
                255,
                0,
            ).astype(np.uint8)
            direction = _component_principal_direction(component_mask)
            if direction is None:
                continue
            candidate_entries.append(((global_center_x, global_center_y), direction))
        candidate_centers = [entry[0] for entry in candidate_entries]
        candidate_centers = _merge_close_centers(candidate_centers)
        if len(candidate_centers) < 2:
            continue
        stripe_line = _fit_line(candidate_centers)
        if stripe_line is None:
            continue
        inlier_entries = [entry for entry in candidate_entries if _line_distance(entry[0], stripe_line) <= 55.0]
        inliers = [entry[0] for entry in inlier_entries]
        inliers = _merge_close_centers(inliers)
        if len(inliers) < 2:
            continue
        stripe_line = _fit_line(inliers)
        if stripe_line is None:
            continue
        residual = float(np.median([_line_distance(center, stripe_line) for center in inliers]))
        if residual > 45.0:
            continue
        stripe_direction = _aggregate_directions([entry[1] for entry in inlier_entries])
        if stripe_direction is None:
            continue
        median_y = float(np.median([center[1] for center in inliers]))
        coverage_score = min(1.0, len(inliers) / 5.0)
        lower_scene_score = min(1.0, median_y / float(height))
        residual_score = max(0.0, 1.0 - (residual / 45.0))
        threshold_score = max(0.0, min(1.0, (threshold - 70) / 40.0))
        score = (0.40 * coverage_score) + (0.30 * lower_scene_score) + (0.20 * residual_score) + (0.10 * threshold_score)
        if score > best_score:
            best_score = score
            best_centers = inliers
            best_direction = stripe_direction
            best_threshold = threshold
            best_residual = residual
    return best_centers, best_direction, best_threshold, best_residual


def _estimate_projection_scale(selected_vp: tuple[float, float], motion_axis: SceneLine, stripe_centers: list[tuple[float, float]]) -> tuple[float | None, float | None, float | None]:
    vanishing_t = _line_scalar(selected_vp, motion_axis)
    stripe_scalars = sorted(
        scalar
        for scalar in (_line_scalar(center, motion_axis) for center in stripe_centers)
        if scalar > vanishing_t + 4.0
    )
    if len(stripe_scalars) < 2:
        return None, None, vanishing_t
    inverse_depth_deltas: list[float] = []
    for first_scalar, second_scalar in zip(stripe_scalars[:-1], stripe_scalars[1:]):
        first_depth = 1.0 / max(1e-6, float(first_scalar - vanishing_t))
        second_depth = 1.0 / max(1e-6, float(second_scalar - vanishing_t))
        delta = first_depth - second_depth
        if delta > 1e-8:
            inverse_depth_deltas.append(delta)
    if not inverse_depth_deltas:
        return None, None, vanishing_t
    delta_array = np.asarray(inverse_depth_deltas, dtype=np.float64)
    min_delta = float(np.min(delta_array))
    median_delta = float(np.median(delta_array))
    ratio = median_delta / max(1e-8, min_delta)
    use_aggressive_min = len(stripe_centers) <= 3 and ratio > 1.6
    base_delta = min_delta if use_aggressive_min else median_delta
    projection_scale = float(_STRIPE_CENTER_SPACING_M / base_delta)
    return projection_scale, base_delta, vanishing_t


def _calibration_confidence_v2(
    *,
    frame_shape: tuple[int, int],
    motion_track_points: list[tuple[float, float]],
    motion_residual: float,
    stripe_centers: list[tuple[float, float]],
    stripe_residual: float,
    vp_line_distance_px: float,
) -> float:
    height, _width = frame_shape
    track_count_conf = min(1.0, len(motion_track_points) / 18.0)
    motion_fit_conf = max(0.0, 1.0 - (motion_residual / 55.0))
    stripe_count_conf = 0.60 + min(0.30, max(0.0, len(stripe_centers) - 2) * 0.10)
    stripe_fit_conf = max(0.0, 1.0 - (stripe_residual / 45.0))
    vp_alignment_conf = max(0.0, 1.0 - (vp_line_distance_px / max(120.0, float(height * 0.12))))
    return float(
        max(
            0.0,
            min(
                1.0,
                (0.30 * track_count_conf)
                + (0.25 * motion_fit_conf)
                + (0.20 * stripe_count_conf)
                + (0.15 * stripe_fit_conf)
                + (0.10 * vp_alignment_conf),
            ),
        )
    )


class SceneGeometryBootstrapV2:
    def __init__(
        self,
        *,
        calibration_bootstrap_frames: int,
        vehicle_mask_expand_px: int = 40,
    ) -> None:
        self.calibration_bootstrap_frames = max(1, int(calibration_bootstrap_frames))
        self.vehicle_mask_expand_px = max(0, int(vehicle_mask_expand_px))
        self.sampled_frames = 0
        self.track_points: list[tuple[float, float]] = []
        self.background_gray: np.ndarray | None = None
        self.frame_shape: tuple[int, int] | None = None
        # Separate small median stack for focal estimation: the max-composite
        # used for zebra detection is full of ghost edges that poison line
        # families, a median background suppresses moving objects cleanly.
        self._focal_frames: list[np.ndarray] = []
        self._focal_frame_limit = 25

    def add_sample(self, frame: np.ndarray, visible_tracks: list[Track]) -> None:
        if self.sampled_frames >= self.calibration_bootstrap_frames:
            return
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        height, width = gray.shape[:2]
        self.frame_shape = (height, width)
        vehicle_mask = np.zeros_like(gray, dtype=np.uint8)
        for track in visible_tracks:
            x_min = max(0, track.bbox.x_min - self.vehicle_mask_expand_px)
            y_min = max(0, track.bbox.y_min - self.vehicle_mask_expand_px)
            x_max = min(width, track.bbox.x_max + self.vehicle_mask_expand_px)
            y_max = min(height, track.bbox.y_max + self.vehicle_mask_expand_px)
            cv2.rectangle(vehicle_mask, (x_min, y_min), (x_max, y_max), 255, -1)
            self.track_points.append(((track.bbox.x_min + track.bbox.x_max) / 2.0, float(track.bbox.y_max)))
        candidate = np.where(vehicle_mask == 0, gray, 0)
        if self.background_gray is None:
            self.background_gray = candidate
        else:
            self.background_gray = np.maximum(self.background_gray, candidate)
        if len(self._focal_frames) < self._focal_frame_limit:
            if width > 1280:
                scale = 1280.0 / width
                small = cv2.resize(gray, (1280, int(round(height * scale))), interpolation=cv2.INTER_AREA)
            else:
                small = gray
            self._focal_frames.append(small)
        self.sampled_frames += 1

    def finalize(self, *, min_calibration_confidence: float, use_globustvp: bool = True) -> SceneCalibrationV2:
        calibration = self._finalize_geometry(
            min_calibration_confidence=min_calibration_confidence,
            use_globustvp=use_globustvp,
        )
        # Per-camera focal diagnostic from orthogonal vanishing points; attached
        # regardless of whether the ground-plane calibration succeeded, because
        # the plate-metric speed branch can use it even without zebra scale.
        # The median stack suppresses moving vehicles; estimates are rescaled
        # back to the original frame width.
        if self._focal_frames or self.background_gray is not None:
            try:
                from pipeline.runtime.focal_estimation import estimate_focal_from_gray

                if self._focal_frames:
                    median_bg = np.median(
                        np.stack(self._focal_frames).astype(np.float32), axis=0
                    ).astype(np.uint8)
                    estimate = estimate_focal_from_gray(median_bg)
                    if self.frame_shape is not None and estimate.focal_px is not None:
                        full_width = self.frame_shape[1]
                        ratio = full_width / float(estimate.frame_width_px)
                        estimate.focal_px = estimate.focal_px * ratio
                        estimate.frame_width_px = full_width
                    elif self.frame_shape is not None:
                        estimate.frame_width_px = self.frame_shape[1]
                else:
                    estimate = estimate_focal_from_gray(self.background_gray)
                calibration.focal_estimate = estimate.to_dict()
            except Exception:  # noqa: BLE001 - diagnostics must never break calibration
                calibration.focal_estimate = None
        return calibration

    def _finalize_geometry(self, *, min_calibration_confidence: float, use_globustvp: bool = True) -> SceneCalibrationV2:
        if self.frame_shape is None or self.background_gray is None:
            return SceneCalibrationV2(
                ready=False,
                confidence=0.0,
                reason="no_bootstrap_frames",
                sampled_frames=self.sampled_frames,
                track_point_count=0,
                stripe_count=0,
            )
        base_motion_axis = _fit_line(self.track_points)
        if base_motion_axis is None:
            return SceneCalibrationV2(
                ready=False,
                confidence=0.0,
                reason="insufficient_track_points",
                sampled_frames=self.sampled_frames,
                track_point_count=len(self.track_points),
                stripe_count=0,
                frame_shape=self.frame_shape,
            )
        if use_globustvp:
            ok, vp_candidates, vp_reason = _estimate_vanishing_points(self.background_gray)
        else:
            ok, vp_candidates, vp_reason = True, [], "skipped_for_live_fast_calibration"
        if use_globustvp and (not ok or not vp_candidates):
            return SceneCalibrationV2(
                ready=False,
                confidence=0.0,
                reason=f"globustvp_failed:{vp_reason}",
                sampled_frames=self.sampled_frames,
                track_point_count=len(self.track_points),
                stripe_count=0,
                motion_axis=base_motion_axis,
                frame_shape=self.frame_shape,
            )
        stripe_centers, stripe_direction, stripe_threshold, stripe_residual = _detect_zebra_centers_v2(self.background_gray)
        if len(stripe_centers) < 2 or stripe_residual is None:
            return SceneCalibrationV2(
                ready=False,
                confidence=0.0,
                reason="stripe_scale_not_found",
                sampled_frames=self.sampled_frames,
                track_point_count=len(self.track_points),
                stripe_count=len(stripe_centers),
                motion_axis=base_motion_axis,
                selected_vp=None,
                vp_candidates=vp_candidates,
                stripe_centers=stripe_centers,
                stripe_direction=stripe_direction,
                stripe_threshold=stripe_threshold,
                motion_fit_residual_px=float(np.median([_line_distance(point, base_motion_axis) for point in self.track_points])),
                vp_line_distance_px=None,
                frame_shape=self.frame_shape,
            )
        stripe_line = _fit_line(stripe_centers)
        if stripe_line is None:
            return SceneCalibrationV2(
                ready=False,
                confidence=0.0,
                reason="stripe_line_fit_failed",
                sampled_frames=self.sampled_frames,
                track_point_count=len(self.track_points),
                stripe_count=len(stripe_centers),
                motion_axis=base_motion_axis,
                selected_vp=None,
                vp_candidates=vp_candidates,
                stripe_centers=stripe_centers,
                stripe_direction=stripe_direction,
                stripe_threshold=stripe_threshold,
                motion_fit_residual_px=float(np.median([_line_distance(point, base_motion_axis) for point in self.track_points])),
                stripe_fit_residual_px=stripe_residual,
                frame_shape=self.frame_shape,
            )
        selected_vp = _line_intersection(base_motion_axis, stripe_line)
        if selected_vp is None:
            return SceneCalibrationV2(
                ready=False,
                confidence=0.0,
                reason="classical_vp_failed",
                sampled_frames=self.sampled_frames,
                track_point_count=len(self.track_points),
                stripe_count=len(stripe_centers),
                motion_axis=base_motion_axis,
                selected_vp=None,
                vp_candidates=vp_candidates,
                stripe_centers=stripe_centers,
                stripe_direction=stripe_direction,
                stripe_threshold=stripe_threshold,
                motion_fit_residual_px=float(np.median([_line_distance(point, base_motion_axis) for point in self.track_points])),
                stripe_fit_residual_px=stripe_residual,
                frame_shape=self.frame_shape,
            )
        motion_axis = base_motion_axis
        motion_residual = float(np.median([_line_distance(point, motion_axis) for point in self.track_points]))
        if vp_candidates:
            vp_line_distance_px = float(min(np.linalg.norm(np.asarray(candidate) - np.asarray(selected_vp)) for candidate in vp_candidates))
        else:
            vp_line_distance_px = float(max(120.0, float(self.frame_shape[0]) * 0.12) * 0.5)
        scale_tuple = _estimate_projection_scale(selected_vp, motion_axis, stripe_centers)
        projection_scale, base_delta, vanishing_t = scale_tuple
        if projection_scale is None or base_delta is None or vanishing_t is None:
            return SceneCalibrationV2(
                ready=False,
                confidence=0.0,
                reason="projection_scale_failed",
                sampled_frames=self.sampled_frames,
                track_point_count=len(self.track_points),
                stripe_count=len(stripe_centers),
                motion_axis=motion_axis,
                selected_vp=selected_vp,
                vp_candidates=vp_candidates,
                stripe_centers=stripe_centers,
                stripe_direction=stripe_direction,
                stripe_threshold=stripe_threshold,
                motion_fit_residual_px=motion_residual,
                stripe_fit_residual_px=stripe_residual,
                vp_line_distance_px=vp_line_distance_px,
                frame_shape=self.frame_shape,
            )
        track_world_longitudinals: list[float] = []
        track_world_laterals: list[float] = []
        reference_t = min(_line_scalar(center, motion_axis) for center in stripe_centers)
        calibration = SceneCalibrationV2(
            ready=False,
            confidence=0.0,
            reason="pending",
            sampled_frames=self.sampled_frames,
            track_point_count=len(self.track_points),
            stripe_count=len(stripe_centers),
            motion_axis=motion_axis,
            selected_vp=selected_vp,
            vp_candidates=vp_candidates,
            stripe_centers=stripe_centers,
            stripe_direction=stripe_direction,
            stripe_threshold=stripe_threshold,
            inverse_depth_base_delta=base_delta,
            projection_scale=projection_scale,
            reference_t=reference_t,
            vanishing_t=vanishing_t,
            motion_fit_residual_px=motion_residual,
            stripe_fit_residual_px=stripe_residual,
            vp_line_distance_px=vp_line_distance_px,
            frame_shape=self.frame_shape,
        )
        for point in self.track_points:
            world_point = calibration.project_ground_point(point)
            if world_point is not None:
                track_world_laterals.append(world_point[0])
                track_world_longitudinals.append(world_point[1])
        if len(track_world_longitudinals) < 2:
            calibration.reason = "track_projection_failed"
            return calibration
        calibration.track_lateral_min_m = float(min(track_world_laterals)) if track_world_laterals else None
        calibration.track_lateral_max_m = float(max(track_world_laterals)) if track_world_laterals else None
        calibration.track_longitudinal_min_m = float(min(track_world_longitudinals))
        calibration.track_longitudinal_max_m = float(max(track_world_longitudinals))
        calibration.confidence = _calibration_confidence_v2(
            frame_shape=self.frame_shape,
            motion_track_points=self.track_points,
            motion_residual=motion_residual,
            stripe_centers=stripe_centers,
            stripe_residual=float(stripe_residual),
            vp_line_distance_px=vp_line_distance_px,
        )
        calibration.ready = calibration.confidence >= float(min_calibration_confidence)
        calibration.reason = "ok" if calibration.ready else "low_calibration_confidence"
        return calibration


def bootstrap_scene_calibration_v2(
    *,
    input_path,
    vehicle_detector,
    tracker_config: dict[str, object],
    sample_every_n_frames: int,
    calibration_bootstrap_frames: int,
    low_quality_width: int,
    low_quality_height: int,
    min_calibration_confidence: float,
) -> SceneCalibrationV2:
    tracker = TrackManager(
        track_high_thresh=float(tracker_config["track_high_thresh"]),
        track_low_thresh=float(tracker_config["track_low_thresh"]),
        new_track_thresh=float(tracker_config["new_track_thresh"]),
        match_thresh=float(tracker_config["match_thresh"]),
        track_buffer=int(tracker_config["track_buffer"]),
        max_candidates_per_frame=int(tracker_config["max_candidates_per_frame"]),
        min_vehicle_area_ratio=float(tracker_config["min_vehicle_area_ratio"]),
        motion_window_frames=int(tracker_config["motion_window_frames"]),
        activation_displacement_px=float(tracker_config["activation_displacement_px"]),
        activation_velocity_px=float(tracker_config["activation_velocity_px"]),
        stationary_displacement_px=float(tracker_config["stationary_displacement_px"]),
        warmup_hits=int(tracker_config["warmup_hits"]),
        lost_ttl_frames=int(tracker_config["lost_ttl_frames"]),
        active_hold_stationary_frames=int(tracker_config["active_hold_stationary_frames"]),
        weights=tracker_config.get("weights"),
    )
    bootstrap = SceneGeometryBootstrapV2(calibration_bootstrap_frames=calibration_bootstrap_frames)
    capture = cv2.VideoCapture(str(input_path))
    frame_index = 0
    while bootstrap.sampled_frames < calibration_bootstrap_frames:
        success = capture.grab()
        if not success:
            break
        frame_index += 1
        if frame_index % max(1, int(sample_every_n_frames)) != 0:
            continue
        success, source_frame = capture.retrieve()
        if not success:
            break
        low_frame = cv2.resize(source_frame, (int(low_quality_width), int(low_quality_height)))
        detections = vehicle_detector.predict(low_frame)
        selection = tracker.update(detections, low_frame.shape)
        source_tracks: list[Track] = []
        scale_x = source_frame.shape[1] / float(low_frame.shape[1])
        scale_y = source_frame.shape[0] / float(low_frame.shape[0])
        preferred_tracks = selection.active_tracks if selection.active_tracks else selection.visible_tracks
        for track in preferred_tracks:
            scaled_bbox = BoundingBox(
                x_min=max(0, int(track.bbox.x_min * scale_x)),
                y_min=max(0, int(track.bbox.y_min * scale_y)),
                x_max=min(int(source_frame.shape[1]), int(track.bbox.x_max * scale_x)),
                y_max=min(int(source_frame.shape[0]), int(track.bbox.y_max * scale_y)),
            )
            source_tracks.append(
                Track(
                    track_id=track.track_id,
                    bbox=scaled_bbox,
                    center_x=(scaled_bbox.x_min + scaled_bbox.x_max) / 2.0,
                    center_y=(scaled_bbox.y_min + scaled_bbox.y_max) / 2.0,
                    age=track.age,
                    miss_count=track.miss_count,
                    vehicle_conf=track.vehicle_conf,
                    area_ratio=track.area_ratio,
                    total_displacement_px=track.total_displacement_px,
                    motion_score=track.motion_score,
                    stationary_frames=track.stationary_frames,
                    velocity_px=track.velocity_px,
                    state=track.state,
                    updated_in_frame=track.updated_in_frame,
                )
            )
        bootstrap.add_sample(source_frame, source_tracks)
    capture.release()
    return bootstrap.finalize(min_calibration_confidence=min_calibration_confidence)
