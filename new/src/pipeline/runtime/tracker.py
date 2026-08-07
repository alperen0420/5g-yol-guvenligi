"""ByteTrack-backed hybrid multi-vehicle tracker."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from types import SimpleNamespace

import numpy as np

from pipeline.exceptions import DependencyMissingError
from pipeline.schemas import BoundingBox


@dataclass(slots=True)
class Track:
    track_id: str
    bbox: BoundingBox
    center_x: float
    center_y: float
    age: int = 1
    miss_count: int = 0
    vehicle_conf: float = 0.0
    area_ratio: float = 0.0
    total_displacement_px: float = 0.0
    motion_score: float = 0.0
    stationary_frames: int = 0
    velocity_px: float = 0.0
    state: str = "candidate"
    updated_in_frame: bool = False
    vehicle_label: str | None = None


@dataclass(slots=True)
class TrackSelection:
    active_tracks: list[Track]
    visible_tracks: list[Track]
    inactive_tracks: list[Track]
    candidate_tracks: list[Track]


@dataclass(slots=True)
class PersistentTrackState:
    track_id: str
    age: int = 0
    miss_count: int = 0
    visible_streak: int = 0
    center_history: deque[float] = field(default_factory=deque)
    last_bbox: BoundingBox | None = None
    last_conf: float = 0.0
    area_ratio: float = 0.0
    total_displacement_px: float = 0.0
    motion_score: float = 0.0
    stationary_frames: int = 0
    velocity_px: float = 0.0
    current_state: str = "candidate"
    vehicle_label: str | None = None


class ByteTrackAdapter:
    def __init__(
        self,
        *,
        track_high_thresh: float,
        track_low_thresh: float,
        new_track_thresh: float,
        match_thresh: float,
        track_buffer: int,
    ) -> None:
        try:
            from ultralytics.engine.results import Boxes
            from ultralytics.trackers.byte_tracker import BYTETracker
        except ModuleNotFoundError as exc:
            msg = "ByteTrack bagimliligi eksik: ultralytics/lap"
            raise DependencyMissingError(msg) from exc
        self.Boxes = Boxes
        args = SimpleNamespace(
            track_high_thresh=track_high_thresh,
            track_low_thresh=track_low_thresh,
            new_track_thresh=new_track_thresh,
            match_thresh=match_thresh,
            track_buffer=track_buffer,
            fuse_score=True,
        )
        self.tracker = BYTETracker(args=args)

    def update(self, detections, frame_shape: tuple[int, int] | tuple[int, int, int]):  # noqa: ANN001
        frame_height = int(frame_shape[0])
        frame_width = int(frame_shape[1])
        if detections:
            rows = np.array(
                [
                    [
                        detection.vehicle_bbox.x_min,
                        detection.vehicle_bbox.y_min,
                        detection.vehicle_bbox.x_max,
                        detection.vehicle_bbox.y_max,
                        float(detection.vehicle_conf),
                        0.0,
                    ]
                    for detection in detections
                ],
                dtype=np.float32,
            )
        else:
            rows = np.empty((0, 6), dtype=np.float32)
        boxes = self.Boxes(rows, (frame_height, frame_width))
        blank_frame = np.zeros((frame_height, frame_width, 3), dtype=np.uint8)
        tracks = self.tracker.update(boxes, img=blank_frame)
        return np.asarray(tracks, dtype=np.float32)


class TrackStateSelector:
    def __init__(
        self,
        *,
        min_vehicle_area_ratio: float = 0.004,
        motion_window_frames: int = 8,
        activation_displacement_px: float = 12.0,
        activation_velocity_px: float = 5.0,
        stationary_displacement_px: float = 4.0,
        warmup_hits: int = 1,
        lost_ttl_frames: int = 8,
        active_hold_stationary_frames: int = 10,
        weights: dict[str, float] | None = None,
    ) -> None:
        self.min_vehicle_area_ratio = min_vehicle_area_ratio
        self.motion_window_frames = motion_window_frames
        self.activation_displacement_px = activation_displacement_px
        self.activation_velocity_px = activation_velocity_px
        self.stationary_displacement_px = stationary_displacement_px
        self.warmup_hits = warmup_hits
        self.lost_ttl_frames = lost_ttl_frames
        self.active_hold_stationary_frames = active_hold_stationary_frames
        self.weights = weights or {
            "motion": 0.45,
            "area": 0.20,
            "center": 0.20,
            "confidence": 0.15,
        }
        self._states: dict[str, PersistentTrackState] = {}

    def _center(self, bbox: BoundingBox) -> tuple[float, float]:
        return ((bbox.x_min + bbox.x_max) / 2.0, (bbox.y_min + bbox.y_max) / 2.0)

    def _update_state(
        self,
        track_id: str,
        bbox: BoundingBox,
        conf: float,
        frame_width: int,
        frame_height: int,
        *,
        vehicle_label: str | None = None,
    ) -> PersistentTrackState:
        state = self._states.get(track_id)
        if state is None:
            state = PersistentTrackState(track_id=track_id, center_history=deque(maxlen=self.motion_window_frames))
            self._states[track_id] = state
        center_x, _center_y = self._center(bbox)
        previous_center_x = state.center_history[-1] if state.center_history else None
        state.age += 1
        state.miss_count = 0
        state.visible_streak += 1
        state.center_history.append(center_x)
        state.last_bbox = bbox
        state.last_conf = conf
        if vehicle_label is not None:
            state.vehicle_label = vehicle_label
        state.area_ratio = bbox.area / max(1.0, float(frame_width * frame_height))
        state.total_displacement_px = max(state.center_history) - min(state.center_history) if state.center_history else 0.0
        state.velocity_px = abs(center_x - previous_center_x) if previous_center_x is not None else 0.0
        state.motion_score = min(
            1.0,
            max(state.total_displacement_px / max(1.0, self.activation_displacement_px), state.velocity_px / max(1.0, self.activation_velocity_px)),
        )
        if state.total_displacement_px <= self.stationary_displacement_px and state.velocity_px <= (self.stationary_displacement_px / 2.0):
            state.stationary_frames += 1
        else:
            state.stationary_frames = 0
        state.current_state = self._classify_state(state)
        return state

    def _classify_state(self, state: PersistentTrackState) -> str:
        if state.last_bbox is None:
            return "lost"
        if state.area_ratio < self.min_vehicle_area_ratio:
            return "candidate"
        if state.visible_streak < self.warmup_hits:
            return "candidate"
        if state.current_state == "active_moving":
            if state.stationary_frames >= self.active_hold_stationary_frames:
                return "inactive_stationary"
            return "active_moving"
        if state.total_displacement_px >= self.activation_displacement_px or state.velocity_px >= self.activation_velocity_px:
            return "active_moving"
        if state.total_displacement_px <= self.stationary_displacement_px and state.visible_streak >= max(2, self.warmup_hits):
            return "inactive_stationary"
        return "candidate"

    def _mark_missing(self, visible_ids: set[str]) -> None:
        stale_ids: list[str] = []
        for track_id, state in self._states.items():
            if track_id in visible_ids:
                continue
            state.miss_count += 1
            state.visible_streak = 0
            state.current_state = "lost"
            if state.miss_count >= self.lost_ttl_frames:
                stale_ids.append(track_id)
        for track_id in stale_ids:
            del self._states[track_id]

    def _build_track(self, state: PersistentTrackState) -> Track:
        bbox = state.last_bbox
        if bbox is None:
            msg = f"Track state bbox eksik: {state.track_id}"
            raise ValueError(msg)
        center_x, center_y = self._center(bbox)
        return Track(
            track_id=state.track_id,
            bbox=bbox,
            center_x=center_x,
            center_y=center_y,
            age=state.age,
            miss_count=state.miss_count,
            vehicle_conf=state.last_conf,
            area_ratio=state.area_ratio,
            total_displacement_px=state.total_displacement_px,
            motion_score=state.motion_score,
            stationary_frames=state.stationary_frames,
            velocity_px=state.velocity_px,
            state=state.current_state,
            updated_in_frame=True,
            vehicle_label=state.vehicle_label,
        )

    def update(
        self,
        byte_tracks: np.ndarray,
        frame_shape: tuple[int, int] | tuple[int, int, int],
        *,
        track_vehicle_labels: dict[str, str | None] | None = None,
    ) -> TrackSelection:
        frame_height = int(frame_shape[0])
        frame_width = int(frame_shape[1])
        track_vehicle_labels = track_vehicle_labels or {}
        visible_ids: set[str] = set()
        visible_tracks: list[Track] = []
        for row in byte_tracks.tolist():
            x_min, y_min, x_max, y_max, track_id, score = row[:6]
            bbox = BoundingBox(
                x_min=max(0, int(x_min)),
                y_min=max(0, int(y_min)),
                x_max=min(frame_width, int(x_max)),
                y_max=min(frame_height, int(y_max)),
            )
            track_id_str = str(int(track_id))
            visible_ids.add(track_id_str)
            state = self._update_state(
                track_id_str,
                bbox,
                float(score),
                frame_width,
                frame_height,
                vehicle_label=track_vehicle_labels.get(track_id_str),
            )
            visible_tracks.append(self._build_track(state))
        self._mark_missing(visible_ids)
        visible_tracks.sort(key=lambda track: (track.state != "active_moving", -track.area_ratio, -track.vehicle_conf))
        active_tracks = [track for track in visible_tracks if track.state == "active_moving"]
        inactive_tracks = [track for track in visible_tracks if track.state == "inactive_stationary"]
        candidate_tracks = [track for track in visible_tracks if track.state == "candidate"]
        return TrackSelection(
            active_tracks=active_tracks,
            visible_tracks=visible_tracks,
            inactive_tracks=inactive_tracks,
            candidate_tracks=candidate_tracks,
        )


class TrackManager:
    def __init__(
        self,
        *,
        track_high_thresh: float = 0.5,
        track_low_thresh: float = 0.1,
        new_track_thresh: float = 0.6,
        match_thresh: float = 0.8,
        track_buffer: int = 30,
        max_candidates_per_frame: int = 5,
        min_vehicle_area_ratio: float = 0.004,
        motion_window_frames: int = 8,
        activation_displacement_px: float = 12.0,
        activation_velocity_px: float = 5.0,
        stationary_displacement_px: float = 4.0,
        warmup_hits: int = 1,
        lost_ttl_frames: int = 8,
        active_hold_stationary_frames: int = 10,
        weights: dict[str, float] | None = None,
    ) -> None:
        self.max_candidates_per_frame = max_candidates_per_frame
        self.bytetrack = ByteTrackAdapter(
            track_high_thresh=track_high_thresh,
            track_low_thresh=track_low_thresh,
            new_track_thresh=new_track_thresh,
            match_thresh=match_thresh,
            track_buffer=track_buffer,
        )
        self.selector = TrackStateSelector(
            min_vehicle_area_ratio=min_vehicle_area_ratio,
            motion_window_frames=motion_window_frames,
            activation_displacement_px=activation_displacement_px,
            activation_velocity_px=activation_velocity_px,
            stationary_displacement_px=stationary_displacement_px,
            warmup_hits=warmup_hits,
            lost_ttl_frames=lost_ttl_frames,
            active_hold_stationary_frames=active_hold_stationary_frames,
            weights=weights,
        )

    @staticmethod
    def _bbox_iou(first: BoundingBox, second: BoundingBox) -> float:
        x_left = max(first.x_min, second.x_min)
        y_top = max(first.y_min, second.y_min)
        x_right = min(first.x_max, second.x_max)
        y_bottom = min(first.y_max, second.y_max)
        if x_right <= x_left or y_bottom <= y_top:
            return 0.0
        intersection = (x_right - x_left) * (y_bottom - y_top)
        union = first.area + second.area - intersection
        return float(intersection / union) if union else 0.0

    @classmethod
    def _match_vehicle_labels(
        cls,
        byte_tracks: np.ndarray,
        detections,  # noqa: ANN001
        frame_shape: tuple[int, int] | tuple[int, int, int],
    ) -> dict[str, str | None]:
        frame_height = int(frame_shape[0])
        frame_width = int(frame_shape[1])
        labels: dict[str, str | None] = {}
        for row in byte_tracks.tolist():
            x_min, y_min, x_max, y_max, track_id = row[:5]
            track_bbox = BoundingBox(
                x_min=max(0, int(x_min)),
                y_min=max(0, int(y_min)),
                x_max=min(frame_width, int(x_max)),
                y_max=min(frame_height, int(y_max)),
            )
            if track_bbox.x_max <= track_bbox.x_min or track_bbox.y_max <= track_bbox.y_min:
                continue
            best_label = None
            best_iou = 0.0
            for detection in detections:
                score = cls._bbox_iou(track_bbox, detection.vehicle_bbox)
                if score > best_iou:
                    best_iou = score
                    best_label = getattr(detection, "vehicle_label", None)
            if best_iou >= 0.50:
                labels[str(int(track_id))] = best_label
        return labels

    def update(self, detections, frame_shape: tuple[int, int] | tuple[int, int, int]) -> TrackSelection:  # noqa: ANN001
        ordered_detections = sorted(
            detections,
            key=lambda detection: float(detection.vehicle_conf),
            reverse=True,
        )[: self.max_candidates_per_frame]
        byte_tracks = self.bytetrack.update(ordered_detections, frame_shape)
        track_vehicle_labels = self._match_vehicle_labels(byte_tracks, ordered_detections, frame_shape)
        return self.selector.update(byte_tracks, frame_shape, track_vehicle_labels=track_vehicle_labels)
