"""Automatic scene-geometry bootstrap for trajectory and speed estimation."""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

from pipeline.runtime.tracker import Track, TrackManager
from pipeline.schemas import BoundingBox


_STRIPE_CENTER_SPACING_M = 1.0


@dataclass(slots=True)
class SceneLine:
    point: tuple[float, float]
    direction: tuple[float, float]


@dataclass(slots=True)
class SceneCalibration:
    ready: bool
    confidence: float
    reason: str
    sampled_frames: int
    track_point_count: int
    stripe_count: int
    motion_axis: SceneLine | None = None
    stripe_line: SceneLine | None = None
    vanishing_point: tuple[float, float] | None = None
    stripe_centers: list[tuple[float, float]] = field(default_factory=list)
    stripe_threshold: int | None = None
    projection_scale: float | None = None
    reference_t: float | None = None
    vanishing_t: float | None = None
    motion_fit_residual_px: float | None = None
    stripe_fit_residual_px: float | None = None
    frame_shape: tuple[int, int] | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "ready": self.ready,
            "confidence": round(float(self.confidence), 4),
            "reason": self.reason,
            "sampled_frames": int(self.sampled_frames),
            "track_point_count": int(self.track_point_count),
            "stripe_count": int(self.stripe_count),
            "stripe_threshold": self.stripe_threshold,
            "vanishing_point": (
                {
                    "x": round(float(self.vanishing_point[0]), 2),
                    "y": round(float(self.vanishing_point[1]), 2),
                }
                if self.vanishing_point is not None
                else None
            ),
            "motion_fit_residual_px": None if self.motion_fit_residual_px is None else round(float(self.motion_fit_residual_px), 3),
            "stripe_fit_residual_px": None if self.stripe_fit_residual_px is None else round(float(self.stripe_fit_residual_px), 3),
            "stripe_centers": [
                {"x": round(float(x), 2), "y": round(float(y), 2)}
                for x, y in self.stripe_centers
            ],
        }

    def project_ground_point(self, image_point: tuple[float, float]) -> tuple[float, float] | None:
        if (
            not self.ready
            or self.motion_axis is None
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
        ref_depth = 1.0 / max(1e-3, float(self.reference_t - self.vanishing_t))
        depth = 1.0 / max(1e-3, float(t_value - self.vanishing_t))
        longitudinal_m = float(self.projection_scale * (ref_depth - depth))
        local_meters_per_pixel = float(
            self.projection_scale / max(1e-3, float(t_value - self.vanishing_t) ** 2)
        )
        perpendicular_dir = np.array((-axis_dir[1], axis_dir[0]), dtype=np.float32)
        lateral_px = float(np.dot(point - axis_point, perpendicular_dir))
        lateral_m = float(lateral_px * local_meters_per_pixel)
        return (lateral_m, longitudinal_m)


def _normalize(vector: np.ndarray) -> np.ndarray | None:
    norm = float(np.linalg.norm(vector))
    if norm <= 1e-6:
        return None
    return vector / norm


def _fit_line(points: list[tuple[float, float]]) -> SceneLine | None:
    if len(points) < 2:
        return None
    sample = np.asarray(points, dtype=np.float32)
    vx, vy, x0, y0 = cv2.fitLine(sample, cv2.DIST_L2, 0, 0.01, 0.01)
    direction = _normalize(np.array([float(vx[0]), float(vy[0])], dtype=np.float32))
    if direction is None:
        return None
    if direction[1] < 0:
        direction = -direction
    return SceneLine(point=(float(x0[0]), float(y0[0])), direction=(float(direction[0]), float(direction[1])))


def _line_scalar(point: tuple[float, float], line: SceneLine) -> float:
    delta = np.array(point, dtype=np.float32) - np.array(line.point, dtype=np.float32)
    direction = np.array(line.direction, dtype=np.float32)
    return float(np.dot(delta, direction))


def _line_distance(point: tuple[float, float], line: SceneLine) -> float:
    delta = np.array(point, dtype=np.float32) - np.array(line.point, dtype=np.float32)
    direction = np.array(line.direction, dtype=np.float32)
    perpendicular = np.array([-direction[1], direction[0]], dtype=np.float32)
    return abs(float(np.dot(delta, perpendicular)))


def _line_intersection(first: SceneLine, second: SceneLine) -> tuple[float, float] | None:
    first_direction = np.array(first.direction, dtype=np.float32)
    second_direction = np.array(second.direction, dtype=np.float32)
    matrix = np.array(
        [
            [first_direction[0], -second_direction[0]],
            [first_direction[1], -second_direction[1]],
        ],
        dtype=np.float32,
    )
    determinant = float(np.linalg.det(matrix))
    if abs(determinant) <= 1e-6:
        return None
    delta = np.array(second.point, dtype=np.float32) - np.array(first.point, dtype=np.float32)
    parameters = np.linalg.solve(matrix, delta)
    intersection = np.array(first.point, dtype=np.float32) + (parameters[0] * first_direction)
    return (float(intersection[0]), float(intersection[1]))


def _merge_close_centers(centers: list[tuple[float, float]], y_gap_px: float = 18.0) -> list[tuple[float, float]]:
    if not centers:
        return []
    ordered = sorted(centers, key=lambda item: item[1])
    merged: list[list[tuple[float, float]]] = [[ordered[0]]]
    for center in ordered[1:]:
        if abs(center[1] - merged[-1][-1][1]) <= y_gap_px:
            merged[-1].append(center)
            continue
        merged.append([center])
    result: list[tuple[float, float]] = []
    for group in merged:
        xs = [item[0] for item in group]
        ys = [item[1] for item in group]
        result.append((float(np.mean(xs)), float(np.mean(ys))))
    return result


def _detect_zebra_stripe_centers(background_gray: np.ndarray) -> tuple[list[tuple[float, float]], int | None, float | None]:
    height, width = background_gray.shape[:2]
    x_min = int(width * 0.74)
    x_max = int(width * 0.98)
    y_min = int(height * 0.25)
    y_max = height
    roi = background_gray[y_min:y_max, x_min:x_max]
    blurred = cv2.GaussianBlur(roi, (5, 5), 0)
    best_centers: list[tuple[float, float]] = []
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
        candidate_centers: list[tuple[float, float]] = []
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
            if box_width > int(roi.shape[1] * 0.85) or box_height > 40:
                continue
            candidate_centers.append((global_center_x, global_center_y))
        candidate_centers = _merge_close_centers(candidate_centers)
        if len(candidate_centers) < 2:
            continue
        stripe_line = _fit_line(candidate_centers)
        if stripe_line is None:
            continue
        inliers = [
            center for center in candidate_centers
            if _line_distance(center, stripe_line) <= 55.0
        ]
        inliers = _merge_close_centers(inliers)
        if len(inliers) < 2:
            continue
        stripe_line = _fit_line(inliers)
        if stripe_line is None:
            continue
        residual = float(np.median([_line_distance(center, stripe_line) for center in inliers]))
        if residual > 45.0:
            continue
        median_y = float(np.median([center[1] for center in inliers]))
        coverage_score = min(1.0, len(inliers) / 4.0)
        lower_scene_score = min(1.0, median_y / float(height))
        residual_score = max(0.0, 1.0 - (residual / 45.0))
        threshold_score = max(0.0, min(1.0, (threshold - 70) / 40.0))
        score = (0.35 * coverage_score) + (0.35 * lower_scene_score) + (0.20 * residual_score) + (0.10 * threshold_score)
        if score > best_score:
            best_score = score
            best_centers = inliers
            best_threshold = threshold
            best_residual = residual
    return best_centers, best_threshold, best_residual


def _calibration_confidence(
    *,
    frame_shape: tuple[int, int],
    motion_axis: SceneLine,
    motion_track_points: list[tuple[float, float]],
    motion_residual: float,
    stripe_centers: list[tuple[float, float]],
    stripe_residual: float,
    vanishing_point: tuple[float, float],
) -> float:
    height, width = frame_shape
    track_count_conf = min(1.0, len(motion_track_points) / 18.0)
    stripe_count_conf = 0.60 + min(0.30, max(0.0, len(stripe_centers) - 2) * 0.10)
    motion_fit_conf = max(0.0, 1.0 - (motion_residual / 35.0))
    stripe_fit_conf = max(0.0, 1.0 - (stripe_residual / 35.0))
    vp_x, vp_y = vanishing_point
    vp_in_bounds = (-0.25 * width) <= vp_x <= (1.25 * width) and (-0.25 * height) <= vp_y <= (0.85 * height)
    vp_conf = 1.0 if vp_in_bounds else 0.45
    return float(
        max(
            0.0,
            min(
                1.0,
                (0.35 * track_count_conf)
                + (0.25 * motion_fit_conf)
                + (0.20 * stripe_count_conf)
                + (0.10 * stripe_fit_conf)
                + (0.10 * vp_conf),
            ),
        )
    )


class SceneGeometryBootstrap:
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
        self.max_gray: np.ndarray | None = None
        self.background_gray: np.ndarray | None = None
        self.frame_shape: tuple[int, int] | None = None

    def add_sample(self, frame: np.ndarray, visible_tracks: list[Track]) -> None:
        if self.sampled_frames >= self.calibration_bootstrap_frames:
            return
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        height, width = gray.shape[:2]
        self.frame_shape = (height, width)
        if self.max_gray is None:
            self.max_gray = gray.copy()
        else:
            self.max_gray = np.maximum(self.max_gray, gray)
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
        self.sampled_frames += 1

    def finalize(self, *, min_calibration_confidence: float) -> SceneCalibration:
        if self.frame_shape is None or self.max_gray is None or self.background_gray is None:
            return SceneCalibration(
                ready=False,
                confidence=0.0,
                reason="no_bootstrap_frames",
                sampled_frames=self.sampled_frames,
                track_point_count=0,
                stripe_count=0,
                frame_shape=self.frame_shape,
            )
        motion_axis = _fit_line(self.track_points)
        if motion_axis is None:
            return SceneCalibration(
                ready=False,
                confidence=0.0,
                reason="insufficient_track_points",
                sampled_frames=self.sampled_frames,
                track_point_count=len(self.track_points),
                stripe_count=0,
                frame_shape=self.frame_shape,
            )
        motion_residual = float(np.median([_line_distance(point, motion_axis) for point in self.track_points])) if self.track_points else 999.0
        stripe_centers, stripe_threshold, stripe_residual = _detect_zebra_stripe_centers(self.background_gray)
        if len(stripe_centers) < 2:
            return SceneCalibration(
                ready=False,
                confidence=0.0,
                reason="stripe_scale_not_found",
                sampled_frames=self.sampled_frames,
                track_point_count=len(self.track_points),
                stripe_count=len(stripe_centers),
                motion_axis=motion_axis,
                stripe_centers=stripe_centers,
                stripe_threshold=stripe_threshold,
                motion_fit_residual_px=motion_residual,
                frame_shape=self.frame_shape,
            )
        stripe_line = _fit_line(stripe_centers)
        if stripe_line is None or stripe_residual is None:
            return SceneCalibration(
                ready=False,
                confidence=0.0,
                reason="stripe_line_fit_failed",
                sampled_frames=self.sampled_frames,
                track_point_count=len(self.track_points),
                stripe_count=len(stripe_centers),
                motion_axis=motion_axis,
                stripe_centers=stripe_centers,
                stripe_threshold=stripe_threshold,
                motion_fit_residual_px=motion_residual,
                frame_shape=self.frame_shape,
            )
        vanishing_point = _line_intersection(motion_axis, stripe_line)
        if vanishing_point is None:
            return SceneCalibration(
                ready=False,
                confidence=0.0,
                reason="vanishing_point_failed",
                sampled_frames=self.sampled_frames,
                track_point_count=len(self.track_points),
                stripe_count=len(stripe_centers),
                motion_axis=motion_axis,
                stripe_line=stripe_line,
                stripe_centers=stripe_centers,
                stripe_threshold=stripe_threshold,
                motion_fit_residual_px=motion_residual,
                stripe_fit_residual_px=stripe_residual,
                frame_shape=self.frame_shape,
            )
        vanishing_t = _line_scalar(vanishing_point, motion_axis)
        stripe_scalars = sorted(
            scalar
            for scalar in (_line_scalar(center, motion_axis) for center in stripe_centers)
            if scalar > vanishing_t + 4.0
        )
        if len(stripe_scalars) < 2:
            return SceneCalibration(
                ready=False,
                confidence=0.0,
                reason="stripe_projection_failed",
                sampled_frames=self.sampled_frames,
                track_point_count=len(self.track_points),
                stripe_count=len(stripe_centers),
                motion_axis=motion_axis,
                stripe_line=stripe_line,
                vanishing_point=vanishing_point,
                stripe_centers=stripe_centers,
                stripe_threshold=stripe_threshold,
                motion_fit_residual_px=motion_residual,
                stripe_fit_residual_px=stripe_residual,
                frame_shape=self.frame_shape,
            )
        inverse_depth_deltas: list[float] = []
        for first, second in zip(stripe_scalars[:-1], stripe_scalars[1:]):
            first_depth = 1.0 / max(1e-3, float(first - vanishing_t))
            second_depth = 1.0 / max(1e-3, float(second - vanishing_t))
            delta = first_depth - second_depth
            if delta > 1e-5:
                inverse_depth_deltas.append(delta)
        if not inverse_depth_deltas:
            return SceneCalibration(
                ready=False,
                confidence=0.0,
                reason="metric_scale_fit_failed",
                sampled_frames=self.sampled_frames,
                track_point_count=len(self.track_points),
                stripe_count=len(stripe_centers),
                motion_axis=motion_axis,
                stripe_line=stripe_line,
                vanishing_point=vanishing_point,
                stripe_centers=stripe_centers,
                stripe_threshold=stripe_threshold,
                motion_fit_residual_px=motion_residual,
                stripe_fit_residual_px=stripe_residual,
                frame_shape=self.frame_shape,
            )
        projection_scale = float(_STRIPE_CENTER_SPACING_M / float(np.median(inverse_depth_deltas)))
        confidence = _calibration_confidence(
            frame_shape=self.frame_shape,
            motion_axis=motion_axis,
            motion_track_points=self.track_points,
            motion_residual=motion_residual,
            stripe_centers=stripe_centers,
            stripe_residual=float(stripe_residual),
            vanishing_point=vanishing_point,
        )
        ready = confidence >= float(min_calibration_confidence)
        return SceneCalibration(
            ready=ready,
            confidence=confidence,
            reason="ok" if ready else "low_calibration_confidence",
            sampled_frames=self.sampled_frames,
            track_point_count=len(self.track_points),
            stripe_count=len(stripe_centers),
            motion_axis=motion_axis,
            stripe_line=stripe_line,
            vanishing_point=vanishing_point,
            stripe_centers=stripe_centers,
            stripe_threshold=stripe_threshold,
            projection_scale=projection_scale,
            reference_t=min(stripe_scalars),
            vanishing_t=vanishing_t,
            motion_fit_residual_px=motion_residual,
            stripe_fit_residual_px=float(stripe_residual),
            frame_shape=self.frame_shape,
        )


def expand_bbox(bbox: BoundingBox, frame_shape: tuple[int, int], expand_px: int) -> BoundingBox:
    frame_height, frame_width = frame_shape
    return BoundingBox(
        x_min=max(0, bbox.x_min - expand_px),
        y_min=max(0, bbox.y_min - expand_px),
        x_max=min(frame_width, bbox.x_max + expand_px),
        y_max=min(frame_height, bbox.y_max + expand_px),
    )


def bootstrap_scene_calibration(
    *,
    input_path,
    vehicle_detector,
    tracker_config: dict[str, object],
    sample_every_n_frames: int,
    calibration_bootstrap_frames: int,
    low_quality_width: int,
    low_quality_height: int,
    min_calibration_confidence: float,
) -> SceneCalibration:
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
    bootstrap = SceneGeometryBootstrap(calibration_bootstrap_frames=calibration_bootstrap_frames)
    capture = cv2.VideoCapture(str(input_path))
    frame_index = 0
    while bootstrap.sampled_frames < calibration_bootstrap_frames:
        success, source_frame = capture.read()
        if not success:
            break
        frame_index += 1
        if frame_index % max(1, int(sample_every_n_frames)) != 0:
            continue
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
