"""High-precision passenger selector for the official single-video delivery entrypoint."""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from pipeline.delivery.track_hints import VehicleTrackHint, load_primary_vehicle_track_hints, select_vehicle_track_hint


LOW_LIGHT_FACE_MODEL_PATH = (
    Path("artifacts")
    / "models"
    / "driver_anchor"
    / "insightface"
    / "models"
    / "buffalo_l"
    / "det_10g.onnx"
)
VISIBLE_FACE_MODEL_PATH = (
    Path("artifacts")
    / "models"
    / "driver_anchor"
    / "yolo_face"
    / "yolov10l-face"
    / "model.pt"
)
VISIBLE_FACE_SCORE_THRESHOLD = 0.35
LOW_LIGHT_FACE_SCORE_THRESHOLD = 0.06
VISIBLE_FACE_IMAGE_SIZE = 1280
VEHICLE_MODEL_PATH = Path("yolov8s.pt")
VEHICLE_CLASS_NAMES = {"car", "truck", "bus"}
MIN_MAIN_VEHICLE_CONFIDENCE = 0.25
FACE_BATCH_SIZE = 8
LOW_LIGHT_FACE_IMAGE_SIZE = 640
REAR_OCCUPANCY_PRIOR_MIN_TRACKS = 2
REAR_OCCUPANCY_PRIOR_MIN_PRIMARY_TRACKS = 3
REAR_OCCUPANCY_PRIOR_MIN_CONFIDENCE = 0.70
REAR_OCCUPANCY_PRIOR_MIN_MEAN_CONFIDENCE = 0.74
REAR_OCCUPANCY_PRIOR_CONFIDENCE_SCALE = 0.82
REAR_PASSENGER_LABELS = {"passenger:rear_left", "passenger:rear_right"}


@dataclass(frozen=True, slots=True)
class FaceObservation:
    ts_ms: int
    x_rel: float
    y_rel: float
    width_rel: float
    confidence: float
    source: str = "manual"
    x_min_rel: float | None = None
    y_min_rel: float | None = None
    x_max_rel: float | None = None
    y_max_rel: float | None = None
    vehicle_track_id: str | None = None


@dataclass(frozen=True, slots=True)
class PassengerSeatDecision:
    label: str
    hits: int
    confidence: float
    first_ts_ms: int
    event_ts_ms: int | None = None


@dataclass(frozen=True, slots=True)
class _FaceTrack:
    observations: tuple[FaceObservation, ...]

    @property
    def hits(self) -> int:
        return len(self.observations)

    @property
    def first_ts_ms(self) -> int:
        return min(observation.ts_ms for observation in self.observations)

    @property
    def last_ts_ms(self) -> int:
        return max(observation.ts_ms for observation in self.observations)

    @property
    def mean_confidence(self) -> float:
        return statistics.fmean(observation.confidence for observation in self.observations)

    @property
    def mean_width_rel(self) -> float:
        return statistics.fmean(observation.width_rel for observation in self.observations)

    @property
    def mean_x_rel(self) -> float:
        return statistics.fmean(observation.x_rel for observation in self.observations)

    @property
    def mean_y_rel(self) -> float:
        return statistics.fmean(observation.y_rel for observation in self.observations)


@dataclass(frozen=True, slots=True)
class _PassengerCandidate:
    kind: str
    track: _FaceTrack


@dataclass(slots=True)
class _PassengerFrameSample:
    ts_ms: int
    frame: Any
    enhanced_frame: Any
    vehicle_bbox: Any
    roi: Any
    vehicle_track_id: str | None


def confirm_passenger_faces(
    observations: Iterable[FaceObservation],
    *,
    min_label_hits: int = 2,
    min_face_confidence: float = LOW_LIGHT_FACE_SCORE_THRESHOLD,
    driver_min_x_rel: float = 0.55,
    min_x_separation: float = 0.06,
    min_face_y_rel: float = 0.06,
    max_face_y_rel: float = 0.72,
    min_track_mean_confidence: float = 0.16,
    min_track_width_rel: float = 0.025,
    min_track_duration_ms: int = 200,
    max_track_gap_ms: int = 700,
    max_track_distance: float = 0.18,
    passenger_track_distance: float = 0.18,
    driver_track_max_gap_ms: int = 1800,
    driver_match_time_gap_ms: int = 1000,
    driver_track_min_confidence: float = 0.55,
    driver_match_distance: float = 0.09,
    driver_continuation_gap_ms: int = 350,
    driver_continuation_distance: float = 0.12,
) -> list[PassengerSeatDecision]:
    """Convert frame-level face observations into stable rear-passenger labels.

    The delivery contract needs passenger presence, not every possible head-shaped region.
    Therefore this selector builds face tracklets, chooses the dominant driver track, and
    emits only stable non-driver tracks that are spatially separated from the driver.
    """

    observations = list(observations)
    low_light_front = _confirm_low_light_front_passenger(observations)
    filtered = [
        observation
        for observation in observations
        if observation.confidence >= min_face_confidence
        and observation.width_rel >= min_track_width_rel
        and -0.05 <= observation.x_rel <= 1.05
        and min_face_y_rel <= observation.y_rel <= max_face_y_rel
    ]
    driver_tracks = _build_face_tracks(
        [
            observation
            for observation in filtered
            if observation.confidence >= driver_track_min_confidence
            and observation.width_rel >= 0.035
            and observation.y_rel <= 0.35
        ],
        max_gap_ms=driver_track_max_gap_ms,
        max_distance=max_track_distance,
    )
    driver_candidates = [
        track
        for track in driver_tracks
        if _is_stable_track(
            track,
            min_hits=min_label_hits,
            min_duration_ms=max(400, min_track_duration_ms),
            min_confidence=max(0.60, min_track_mean_confidence),
        )
    ]
    if not driver_candidates:
        return [low_light_front] if low_light_front is not None else []

    driver = _select_driver_track(driver_candidates, driver_min_x_rel=driver_min_x_rel)
    if driver is None:
        return [low_light_front] if low_light_front is not None else []

    driver_reference_tracks = _driver_reference_tracks(driver_candidates, driver)
    passenger_observations = [
        observation
        for observation in filtered
        if not _matches_any_driver_track(
            observation,
            driver_reference_tracks,
            max_distance=driver_match_distance,
            max_time_gap_ms=driver_match_time_gap_ms,
        )
    ]
    tracks = _build_face_tracks(
        passenger_observations,
        max_gap_ms=max_track_gap_ms,
        max_distance=passenger_track_distance,
    )
    passenger_candidates: list[_PassengerCandidate] = []
    for track in tracks:
        cleaned = _without_any_driver_continuation_prefix(
            track,
            driver_reference_tracks,
            max_gap_ms=driver_continuation_gap_ms,
            max_distance=driver_continuation_distance,
        )
        if cleaned is None:
            continue
        if _track_separation(cleaned, driver) < min_x_separation and not _is_single_enhanced_upper_rear_face(
            cleaned,
            driver,
        ):
            continue
        candidate_kind = _classify_passenger_candidate(
            cleaned,
            driver=driver,
            min_hits=min_label_hits,
            min_duration_ms=min_track_duration_ms,
            min_confidence=min_track_mean_confidence,
        )
        if candidate_kind is None:
            continue
        if _is_edge_artifact_track(cleaned):
            continue
        if _is_front_passenger_track(cleaned, driver):
            passenger_candidates.append(_PassengerCandidate(kind="front_visible", track=cleaned))
            continue
        if (
            candidate_kind == "standard_visible"
            and _looks_like_front_seat_exit_track(cleaned, driver)
            and cleaned.mean_width_rel <= 0.11
        ):
            passenger_candidates.append(_PassengerCandidate(kind="front_exit_visible", track=cleaned))
            continue
        if not _is_final_passenger_candidate(candidate_kind, cleaned, driver):
            continue
        passenger_candidates.append(_PassengerCandidate(kind=candidate_kind, track=cleaned))

    has_rear_support_context = any(
        candidate.kind in {"low_light_rear_support", "upper_rear_visible", "enhanced_upper_rear_visible"}
        for candidate in passenger_candidates
    )
    passenger_candidates = [
        candidate
        for candidate in passenger_candidates
        if candidate.kind != "front_exit_visible" or has_rear_support_context
    ]
    passenger_candidates = [
        candidate
        for candidate in passenger_candidates
        if candidate.kind != "low_light_rear_support"
    ]

    support_only_kinds = {"enhanced_upper_rear_visible"}
    if not any(candidate.kind not in support_only_kinds for candidate in passenger_candidates):
        passenger_candidates = []

    if not passenger_candidates:
        return [low_light_front] if low_light_front is not None else []

    assignments = _assign_passenger_seats(passenger_candidates)
    decisions = [
        PassengerSeatDecision(
            label=label,
            hits=track.hits,
            confidence=_round_confidence(track.mean_confidence),
            first_ts_ms=track.first_ts_ms,
            event_ts_ms=(track.first_ts_ms if label == "passenger:front" else track.last_ts_ms),
        )
        for label, track in assignments
    ]
    if low_light_front is not None and not any(
        decision.label == "passenger:front" for decision in decisions
    ):
        decisions.append(low_light_front)
    return decisions


def _confirm_low_light_front_passenger(
    observations: Iterable[FaceObservation],
    *,
    min_hits: int = 3,
    min_duration_ms: int = 400,
    max_gap_ms: int = 700,
    max_track_distance: float = 0.08,
    min_mean_confidence: float = 0.12,
) -> PassengerSeatDecision | None:
    """Confirm a dim front passenger beside a concurrent visible driver.

    At low resolution the visible-light detector can keep a stable driver while
    the second, equally deep face is available only from SCRFD.  Requiring the
    same two-face geometry in at least three frames avoids promoting isolated
    low-light proposals or a fragmented driver track.
    """

    observations = list(observations)
    by_timestamp: dict[int, list[FaceObservation]] = {}
    for observation in observations:
        by_timestamp.setdefault(observation.ts_ms, []).append(observation)

    visible_driver_tracks = _build_face_tracks(
        [
            observation
            for observation in observations
            if observation.source in {"yolo_face", "yolo_face_enhanced"}
            and observation.confidence >= 0.45
            and observation.width_rel >= 0.035
            and observation.x_rel >= 0.55
            and observation.y_rel <= 0.35
        ],
        max_gap_ms=max_gap_ms,
        max_distance=max_track_distance,
    )
    stable_driver_tracks = [
        track
        for track in visible_driver_tracks
        if track.hits >= min_hits
        and track.last_ts_ms - track.first_ts_ms >= min_duration_ms
    ]
    if not stable_driver_tracks:
        return None

    paired_passenger_observations: list[FaceObservation] = []
    for driver_track in stable_driver_tracks:
        for driver in driver_track.observations:
            for candidate in by_timestamp.get(driver.ts_ms, []):
                if candidate.source != "scrfd_low_light" or candidate.confidence < 0.10:
                    continue
                width_ratio = candidate.width_rel / max(driver.width_rel, 1e-6)
                if (
                    0.44 <= candidate.x_rel <= 0.62
                    and candidate.x_rel <= driver.x_rel - 0.10
                    and abs(candidate.y_rel - driver.y_rel) <= 0.10
                    and 0.65 <= width_ratio <= 1.55
                ):
                    paired_passenger_observations.append(candidate)

    tracks = _build_face_tracks(
        paired_passenger_observations,
        max_gap_ms=max_gap_ms,
        max_distance=max_track_distance,
    )
    stable = [
        track
        for track in tracks
        if track.hits >= min_hits
        and track.last_ts_ms - track.first_ts_ms >= min_duration_ms
        and track.mean_confidence >= min_mean_confidence
    ]
    if not stable:
        return None
    selected = max(
        stable,
        key=lambda track: (track.hits, track.last_ts_ms - track.first_ts_ms, track.mean_confidence),
    )
    return PassengerSeatDecision(
        label="passenger:front",
        hits=selected.hits,
        confidence=_round_confidence(selected.mean_confidence),
        first_ts_ms=selected.first_ts_ms,
        event_ts_ms=selected.first_ts_ms,
    )


def run_passenger_selector(
    *,
    input_path: Path | str,
    app_root: Path | str,
    run_dir: Path | str | None = None,
    sample_interval_s: float = 0.2,
    max_samples: int = 360,
) -> list[dict[str, Any]]:
    """Return runtime-style passenger events for the official exporter."""

    input_path = Path(input_path)
    app_root = Path(app_root)
    vehicle_model_path = app_root / VEHICLE_MODEL_PATH
    visible_face_model_path = app_root / VISIBLE_FACE_MODEL_PATH
    low_light_face_model_path = app_root / LOW_LIGHT_FACE_MODEL_PATH
    _require_file(visible_face_model_path)
    _require_file(low_light_face_model_path)

    import cv2

    from pipeline.runtime.components import FaceAnchorModel, YoloDetectorModel, YoloFaceDetectorModel
    from pipeline.schemas import BoundingBox

    track_hints = load_primary_vehicle_track_hints(run_dir)
    vehicle_model = None
    if not track_hints:
        _require_file(vehicle_model_path)
        vehicle_model = YoloDetectorModel(
            vehicle_model_path,
            score_threshold=0.08,
            class_names=VEHICLE_CLASS_NAMES,
            image_size=960,
        )
    visible_face_model = YoloFaceDetectorModel(
        visible_face_model_path,
        score_threshold=VISIBLE_FACE_SCORE_THRESHOLD,
        image_size=VISIBLE_FACE_IMAGE_SIZE,
    )
    low_light_face_model = FaceAnchorModel(
        low_light_face_model_path,
        min_confidence=LOW_LIGHT_FACE_SCORE_THRESHOLD,
        image_size=LOW_LIGHT_FACE_IMAGE_SIZE,
    )
    use_primary_track = bool(track_hints)
    timestamps = (
        _sample_track_hint_timestamps(
            track_hints,
            sample_interval_s=sample_interval_s,
            max_samples=max_samples,
        )
        if track_hints
        else _sample_timestamps(input_path, sample_interval_s=sample_interval_s, max_samples=max_samples)
    )
    if not timestamps:
        return []

    observations: list[FaceObservation] = []
    pending_samples: list[_PassengerFrameSample] = []
    frame_width = 0
    frame_height = 0
    cap = cv2.VideoCapture(str(input_path))
    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
        frame_width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        frame_height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        if fps <= 0.0:
            return []
        for ts_ms in timestamps:
            cap.set(cv2.CAP_PROP_POS_FRAMES, _frame_index_for_timestamp(ts_ms, fps))
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            track_hint = select_vehicle_track_hint(track_hints, ts_ms, max_gap_ms=800)
            if use_primary_track and track_hint is None:
                continue
            detections = vehicle_model.predict(frame) if vehicle_model is not None else []
            vehicle_bbox = _select_main_vehicle_bbox(
                detections,
                frame.shape,
                BoundingBox,
                track_hint=track_hint,
            )
            if vehicle_bbox is None:
                continue
            roi = _face_search_roi(vehicle_bbox, frame.shape, BoundingBox)
            if roi is None:
                continue
            pending_samples.append(
                _PassengerFrameSample(
                    ts_ms=ts_ms,
                    frame=frame,
                    enhanced_frame=_enhance_low_light_frame(frame),
                    vehicle_bbox=vehicle_bbox,
                    roi=roi,
                    vehicle_track_id=track_hint.track_id if track_hint is not None else None,
                )
            )
            if len(pending_samples) >= FACE_BATCH_SIZE:
                _append_face_observations(
                    pending_samples,
                    visible_face_model=visible_face_model,
                    low_light_face_model=low_light_face_model,
                    observations=observations,
                )
                pending_samples.clear()
        if pending_samples:
            _append_face_observations(
                pending_samples,
                visible_face_model=visible_face_model,
                low_light_face_model=low_light_face_model,
                observations=observations,
            )
    finally:
        cap.release()

    observations_by_vehicle_track: dict[str, list[FaceObservation]] = {}
    for observation in observations:
        vehicle_track_id = observation.vehicle_track_id or "untracked"
        observations_by_vehicle_track.setdefault(vehicle_track_id, []).append(observation)

    preferred_rear_timestamps = _best_visibility_timestamps_by_track(
        track_hints,
        frame_width=frame_width,
        frame_height=frame_height,
    )
    decisions_by_vehicle_track = {
        vehicle_track_id: confirm_passenger_faces(track_observations)
        for vehicle_track_id, track_observations in observations_by_vehicle_track.items()
    }
    decisions_by_vehicle_track = _apply_rear_occupancy_prior(
        decisions_by_vehicle_track,
        preferred_rear_timestamps=preferred_rear_timestamps,
    )

    events: list[dict[str, Any]] = []
    ordered_track_ids = sorted(
        decisions_by_vehicle_track,
        key=lambda track_id: (preferred_rear_timestamps.get(track_id, 2**63 - 1), track_id),
    )
    for vehicle_track_id in ordered_track_ids:
        events.extend(
            _passenger_events(
                input_path=input_path,
                decisions=decisions_by_vehicle_track[vehicle_track_id],
                vehicle_track_id=vehicle_track_id,
                preferred_rear_ts_ms=preferred_rear_timestamps.get(vehicle_track_id),
            )
        )
    return events


def _apply_rear_occupancy_prior(
    decisions_by_track: dict[str, list[PassengerSeatDecision]],
    *,
    preferred_rear_timestamps: dict[str, int],
    min_support_tracks: int = REAR_OCCUPANCY_PRIOR_MIN_TRACKS,
    min_confidence: float = REAR_OCCUPANCY_PRIOR_MIN_CONFIDENCE,
    min_mean_confidence: float = REAR_OCCUPANCY_PRIOR_MIN_MEAN_CONFIDENCE,
) -> dict[str, list[PassengerSeatDecision]]:
    """Carry repeated rear-seat evidence across fragments of one primary vehicle.

    Tracker IDs can restart after an occlusion or scene boundary. A rear-seat
    occupancy prior is accepted only after the same seat is independently and
    strongly confirmed in multiple fragments. A conflicting rear-seat decision
    blocks propagation into that fragment.
    """

    if min_support_tracks < 2:
        raise ValueError("min_support_tracks must be at least two")
    copied = {track_id: list(decisions) for track_id, decisions in decisions_by_track.items()}
    if len(preferred_rear_timestamps) < REAR_OCCUPANCY_PRIOR_MIN_PRIMARY_TRACKS:
        return copied

    support: dict[str, list[tuple[str, PassengerSeatDecision, int]]] = {
        label: [] for label in REAR_PASSENGER_LABELS
    }
    for track_id, decisions in copied.items():
        for decision in decisions:
            if decision.label not in support or decision.confidence < min_confidence:
                continue
            timestamp = preferred_rear_timestamps.get(
                track_id,
                decision.event_ts_ms if decision.event_ts_ms is not None else decision.first_ts_ms,
            )
            support[decision.label].append((track_id, decision, int(timestamp)))

    strongest_by_track: dict[str, tuple[str, PassengerSeatDecision, int]] = {}
    for entries in support.values():
        for entry in entries:
            current = strongest_by_track.get(entry[0])
            if current is None or entry[1].confidence > current[1].confidence:
                strongest_by_track[entry[0]] = entry
    occupancy_support = sorted(
        strongest_by_track.values(),
        key=lambda entry: (entry[2], -entry[1].confidence, entry[1].label),
    )
    if len(occupancy_support) < min_support_tracks:
        return copied

    occupancy_confidence = statistics.fmean(entry[1].confidence for entry in occupancy_support)
    if occupancy_confidence < min_mean_confidence:
        return copied

    canonical_label = occupancy_support[0][1].label
    stable_labels = {canonical_label}
    stable_confidences = {
        canonical_label: _round_confidence(
            occupancy_confidence * REAR_OCCUPANCY_PRIOR_CONFIDENCE_SCALE
        )
    }

    canonical_support_tracks = {entry[0] for entry in support[canonical_label]}
    for label in REAR_PASSENGER_LABELS - {canonical_label}:
        simultaneous = [entry for entry in support[label] if entry[0] in canonical_support_tracks]
        if len(simultaneous) < min_support_tracks:
            continue
        mean_confidence = statistics.fmean(entry[1].confidence for entry in simultaneous)
        if mean_confidence < min_mean_confidence:
            continue
        stable_labels.add(label)
        stable_confidences[label] = _round_confidence(
            mean_confidence * REAR_OCCUPANCY_PRIOR_CONFIDENCE_SCALE
        )

    for track_id, timestamp in preferred_rear_timestamps.items():
        decisions = copied.setdefault(track_id, [])
        decisions[:] = [
            decision
            for decision in decisions
            if decision.label not in REAR_PASSENGER_LABELS or decision.label in stable_labels
        ]
        existing_rear_labels = {decision.label for decision in decisions if decision.label in stable_labels}
        for label in sorted(stable_labels):
            if label in existing_rear_labels:
                continue
            decisions.append(
                PassengerSeatDecision(
                    label=label,
                    hits=(len(occupancy_support) if label == canonical_label else len(support[label])),
                    confidence=stable_confidences[label],
                    first_ts_ms=int(timestamp),
                    event_ts_ms=int(timestamp),
                )
            )
    return copied


def _append_face_observations(
    samples: list[_PassengerFrameSample],
    *,
    visible_face_model: Any,
    low_light_face_model: Any,
    observations: list[FaceObservation],
) -> None:
    original_faces = visible_face_model.detect_rois(
        [(sample.frame, sample.roi) for sample in samples],
        batch_size=FACE_BATCH_SIZE,
    )
    enhanced_faces = visible_face_model.detect_rois(
        [(sample.enhanced_frame, sample.roi) for sample in samples],
        batch_size=FACE_BATCH_SIZE,
    )
    for sample, original, enhanced in zip(samples, original_faces, enhanced_faces, strict=True):
        frame_observations: list[FaceObservation] = []
        for faces, source in ((original, "yolo_face"), (enhanced, "yolo_face_enhanced")):
            for face in faces:
                observation = _face_to_observation(
                    face.bbox,
                    sample.vehicle_bbox,
                    face.confidence,
                    ts_ms=sample.ts_ms,
                    source=source,
                    vehicle_track_id=sample.vehicle_track_id,
                )
                if observation is None:
                    continue
                if _has_nearby_observation(observation, frame_observations, max_distance=0.06):
                    continue
                frame_observations.append(observation)
                observations.append(observation)
        if not _needs_low_light_face_fallback(frame_observations):
            continue
        for face in low_light_face_model.detect_roi(sample.enhanced_frame, sample.roi):
            observation = _face_to_observation(
                face.bbox,
                sample.vehicle_bbox,
                face.confidence,
                ts_ms=sample.ts_ms,
                source="scrfd_low_light",
                vehicle_track_id=sample.vehicle_track_id,
            )
            if observation is None or not _is_scrfd_low_light_candidate_observation(observation):
                continue
            if _has_nearby_observation(observation, frame_observations, max_distance=0.08):
                continue
            frame_observations.append(observation)
            observations.append(observation)


def _needs_low_light_face_fallback(observations: list[FaceObservation]) -> bool:
    """Run SCRFD only when the visible-light detector found no driver anchor."""

    return not any(
        observation.source in {"yolo_face", "yolo_face_enhanced"}
        and observation.confidence >= 0.55
        and observation.x_rel >= 0.50
        and observation.y_rel <= 0.38
        for observation in observations
    )


def _build_face_tracks(
    observations: list[FaceObservation],
    *,
    max_gap_ms: int,
    max_distance: float,
) -> list[_FaceTrack]:
    mutable_tracks: list[list[FaceObservation]] = []
    for observation in sorted(observations, key=lambda item: (item.ts_ms, -item.confidence)):
        best_index: int | None = None
        best_distance = float("inf")
        for index, track in enumerate(mutable_tracks):
            previous = track[-1]
            if previous.ts_ms >= observation.ts_ms:
                continue
            if observation.ts_ms - previous.ts_ms > max_gap_ms:
                continue
            distance = _face_distance(previous, observation)
            if distance < best_distance:
                best_distance = distance
                best_index = index
        if best_index is not None and best_distance <= max_distance:
            mutable_tracks[best_index].append(observation)
        else:
            mutable_tracks.append([observation])
    return [_FaceTrack(tuple(track)) for track in mutable_tracks]


def _select_driver_track(tracks: list[_FaceTrack], *, driver_min_x_rel: float) -> _FaceTrack | None:
    right_side_tracks = [track for track in tracks if track.mean_x_rel >= driver_min_x_rel]
    candidate_tracks = right_side_tracks or tracks
    return max(
        candidate_tracks,
        key=lambda track: (
            track.hits,
            track.mean_confidence,
            track.mean_width_rel,
        ),
        default=None,
    )


def _driver_reference_tracks(driver_candidates: list[_FaceTrack], driver: _FaceTrack) -> list[_FaceTrack]:
    references = [driver]
    for track in driver_candidates:
        if track == driver:
            continue
        if _tracks_overlap(track, driver) and _track_separation(track, driver) <= 0.09:
            references.append(track)
            continue
        width_ratio = max(track.mean_width_rel, driver.mean_width_rel) / max(
            min(track.mean_width_rel, driver.mean_width_rel),
            1e-6,
        )
        if (
            track.mean_x_rel >= 0.58
            and driver.mean_x_rel >= 0.58
            and abs(track.mean_y_rel - driver.mean_y_rel) <= 0.10
            and width_ratio <= 1.65
        ):
            references.append(track)
            continue
        if _looks_like_strict_driver_continuation(track, driver) and _track_follows_driver_prediction(track, driver):
            references.append(track)
    return references


def _is_stable_track(
    track: _FaceTrack,
    *,
    min_hits: int,
    min_duration_ms: int,
    min_confidence: float,
) -> bool:
    return (
        track.hits >= min_hits
        and track.last_ts_ms - track.first_ts_ms >= min_duration_ms
        and track.mean_confidence >= min_confidence
    )


def _classify_passenger_candidate(
    track: _FaceTrack,
    *,
    driver: _FaceTrack,
    min_hits: int,
    min_duration_ms: int,
    min_confidence: float,
) -> str | None:
    if _is_upper_visible_rear_face_band(track, driver):
        return "upper_rear_visible"
    if _is_single_enhanced_upper_rear_face(track, driver):
        return "enhanced_upper_rear_visible"
    if _is_low_light_rear_support_track(track, driver):
        return "low_light_rear_support"
    if _is_stable_track(
        track,
        min_hits=min_hits,
        min_duration_ms=min_duration_ms,
        min_confidence=min_confidence,
    ) and _is_standard_visible_rear_face_band(track) and _has_visible_detector_support(track):
        return "standard_visible"
    if _is_single_frame_high_confidence_rear_face(track):
        return "single_exit_visible"
    return None


def _is_standard_visible_rear_face_band(track: _FaceTrack) -> bool:
    return 0.16 <= track.mean_y_rel <= 0.58


def _has_visible_detector_support(track: _FaceTrack) -> bool:
    sources = {observation.source for observation in track.observations}
    if "manual" in sources:
        return True
    yolo_hits = sum(1 for observation in track.observations if observation.source == "yolo_face")
    return yolo_hits >= 1 and any(
        observation.source == "yolo_face" and observation.confidence >= VISIBLE_FACE_SCORE_THRESHOLD
        for observation in track.observations
    )


def _is_upper_visible_rear_face_band(track: _FaceTrack, driver: _FaceTrack) -> bool:
    if not _has_visible_detector_support(track):
        return False
    if _track_separation(track, driver) < 0.055:
        return False
    raw_yolo_confidences = [
        observation.confidence
        for observation in track.observations
        if observation.source == "yolo_face"
    ]
    if len(raw_yolo_confidences) < 2:
        return False
    if max(raw_yolo_confidences) < 0.45:
        return False
    if statistics.fmean(raw_yolo_confidences) < 0.58:
        return False
    return (
        track.hits >= 3
        and track.last_ts_ms - track.first_ts_ms >= 200
        and 0.10 <= track.mean_y_rel <= 0.28
        and 0.25 <= track.mean_x_rel <= 0.78
        and track.mean_confidence >= 0.30
        and 0.028 <= track.mean_width_rel <= 0.095
    )


def _is_single_enhanced_upper_rear_face(track: _FaceTrack, driver: _FaceTrack) -> bool:
    if track.hits != 1:
        return False
    observation = track.observations[0]
    if observation.source != "yolo_face_enhanced":
        return False
    if observation.confidence < 0.42:
        return False
    nearest_driver = _nearest_driver_observation(driver, observation.ts_ms, max_time_gap_ms=600)
    if nearest_driver is None:
        return False
    if observation.y_rel > nearest_driver.y_rel - 0.055:
        return False
    return (
        0.52 <= observation.x_rel <= 0.72
        and 0.10 <= observation.y_rel <= 0.16
        and 0.028 <= observation.width_rel <= 0.045
    )


def _is_low_light_rear_support_track(track: _FaceTrack, driver: _FaceTrack) -> bool:
    if any(observation.source != "scrfd_low_light" for observation in track.observations):
        return False
    if track.hits < 5:
        return False
    if track.last_ts_ms - track.first_ts_ms < 800:
        return False
    if track.mean_confidence < 0.08:
        return False
    if _track_separation(track, driver) < 0.095:
        return False
    x_values = [observation.x_rel for observation in track.observations]
    y_values = [observation.y_rel for observation in track.observations]
    if max(x_values) - min(x_values) > 0.18:
        return False
    if max(y_values) - min(y_values) > 0.08:
        return False
    return (
        0.30 <= track.mean_x_rel <= 0.66
        and 0.16 <= track.mean_y_rel <= 0.27
        and 0.040 <= track.mean_width_rel <= 0.075
    )


def _is_single_frame_high_confidence_rear_face(track: _FaceTrack) -> bool:
    if track.hits != 1:
        return False
    observation = track.observations[0]
    if observation.source != "yolo_face":
        return False
    if observation.confidence < 0.70:
        return False
    if track.mean_width_rel < 0.07:
        return False
    return 0.20 <= track.mean_x_rel <= 0.75 and 0.28 <= track.mean_y_rel <= 0.55


def _is_final_passenger_candidate(kind: str, track: _FaceTrack, driver: _FaceTrack) -> bool:
    if _looks_like_front_seat_exit_track(track, driver):
        return False
    if _looks_like_ambiguous_late_center_track(track, driver):
        return False
    if kind == "upper_rear_visible":
        return True
    if kind == "enhanced_upper_rear_visible":
        return True
    if kind == "low_light_rear_support":
        return True
    if kind == "single_exit_visible":
        return True
    if kind != "standard_visible":
        return False
    if not 0.20 <= track.mean_x_rel <= 0.85:
        return False
    width_values = [observation.width_rel for observation in track.observations]
    width_variation = max(width_values) / max(min(width_values), 1e-6)
    if track.hits <= 2 and width_variation > 1.5:
        return False
    if _is_long_mixed_visible_rear_track(track):
        return True
    if track.mean_confidence >= 0.50:
        return True
    visible_confidences = [
        observation.confidence
        for observation in track.observations
        if observation.source in {"yolo_face", "yolo_face_enhanced"}
    ]
    x_values = [observation.x_rel for observation in track.observations]
    if (
        track.hits >= 2
        and track.last_ts_ms - track.first_ts_ms >= 200
        and track.mean_y_rel >= 0.20
        and visible_confidences
        and max(visible_confidences) >= 0.65
        and track.mean_confidence >= 0.30
        and width_variation <= 1.8
        and max(x_values) - min(x_values) <= 0.15
    ):
        return True
    if (
        track.hits >= 3
        and track.last_ts_ms - track.first_ts_ms >= 400
        and len(visible_confidences) >= 2
        and track.mean_y_rel >= 0.20
        and max(visible_confidences) >= 0.45
        and track.mean_confidence >= 0.38
    ):
        return True
    return track.hits >= 3 and track.mean_confidence >= 0.45


def _is_long_mixed_visible_rear_track(track: _FaceTrack) -> bool:
    if track.hits < 8:
        return False
    if track.last_ts_ms - track.first_ts_ms < 1200:
        return False
    if not 0.12 <= track.mean_y_rel <= 0.26:
        return False
    if not 0.035 <= track.mean_width_rel <= 0.08:
        return False
    raw_yolo_confidences = [
        observation.confidence
        for observation in track.observations
        if observation.source == "yolo_face"
    ]
    if not raw_yolo_confidences:
        return False
    return max(raw_yolo_confidences) >= 0.65


def _looks_like_ambiguous_late_center_track(track: _FaceTrack, driver: _FaceTrack) -> bool:
    if track.first_ts_ms <= driver.last_ts_ms + 1200:
        return False
    if _has_concurrent_separate_driver_evidence(track, driver):
        return False
    return (
        0.38 <= track.mean_x_rel <= 0.58
        and 0.28 <= track.mean_y_rel <= 0.40
        and track.mean_width_rel < 0.08
    )


def _looks_like_front_seat_exit_track(track: _FaceTrack, driver: _FaceTrack) -> bool:
    if _has_concurrent_separate_driver_evidence(track, driver):
        return False
    if (
        track.first_ts_ms >= driver.last_ts_ms - 200
        and any(observation.source == "yolo_face_enhanced" for observation in track.observations)
        and track.mean_x_rel <= driver.mean_x_rel - 0.25
        and track.mean_y_rel >= 0.30
        and track.mean_width_rel >= max(0.075, driver.mean_width_rel * 1.4)
    ):
        return True
    if track.mean_x_rel > min(0.23, driver.mean_x_rel - 0.35):
        return False
    if track.mean_y_rel > 0.38:
        return False
    if track.mean_width_rel < max(0.085, driver.mean_width_rel * 1.6):
        return False
    return track.first_ts_ms >= driver.last_ts_ms - 800


def _has_concurrent_separate_driver_evidence(track: _FaceTrack, driver: _FaceTrack) -> bool:
    for track_observation in track.observations:
        for driver_observation in driver.observations:
            if abs(track_observation.ts_ms - driver_observation.ts_ms) > 300:
                continue
            if _face_distance(track_observation, driver_observation) >= 0.18:
                return True
    return False


def _assign_passenger_seats(candidates: list[_PassengerCandidate]) -> list[tuple[str, _FaceTrack]]:
    """Map image-space detections to vehicle-space seat labels.

    The delivery camera observes the vehicle from the front. Image-left is
    therefore vehicle-right, and image-right is vehicle-left.
    """

    assignments: list[tuple[str, _FaceTrack]] = []
    front_candidates = [candidate for candidate in candidates if candidate.kind == "front_visible"]
    if front_candidates:
        front = max(front_candidates, key=_passenger_candidate_rank).track
        assignments.append(("passenger:front", front))

    rear_candidates = [candidate for candidate in candidates if candidate.kind != "front_visible"]
    selected = _select_separated_passenger_candidates(rear_candidates)
    if not selected:
        return assignments
    if len(selected) == 1:
        label = "passenger:rear_right" if selected[0].mean_x_rel <= 0.55 else "passenger:rear_left"
        assignments.append((label, selected[0]))
        return assignments
    image_left, image_right = sorted(selected[:2], key=lambda track: track.mean_x_rel)
    assignments.extend(
        [
            ("passenger:rear_left", image_right),
            ("passenger:rear_right", image_left),
        ]
    )
    return assignments


def _is_front_passenger_track(track: _FaceTrack, driver: _FaceTrack) -> bool:
    """Identify a front passenger from concurrent, same-depth face evidence."""

    concurrent_pairs = _concurrent_face_pairs(track, driver, max_time_gap_ms=300)
    if len(concurrent_pairs) < 4:
        return False
    if track.last_ts_ms - track.first_ts_ms < 1000:
        return False
    if not _has_visible_detector_support(track):
        return False
    visible_hits = sum(
        observation.source in {"yolo_face", "yolo_face_enhanced"}
        for observation in track.observations
    )
    if visible_hits < 4 or visible_hits / max(track.hits, 1) < 0.50:
        return False

    compatible_pairs = 0
    for passenger_observation, driver_observation in concurrent_pairs:
        width_ratio = passenger_observation.width_rel / max(driver_observation.width_rel, 1e-6)
        if (
            passenger_observation.x_rel <= driver_observation.x_rel - 0.10
            and abs(passenger_observation.y_rel - driver_observation.y_rel) <= 0.10
            and 0.65 <= width_ratio <= 1.55
        ):
            compatible_pairs += 1
    return compatible_pairs >= max(4, int(round(len(concurrent_pairs) * 0.60)))


def _select_separated_passenger_candidates(candidates: list[_PassengerCandidate]) -> list[_FaceTrack]:
    ranked = sorted(
        candidates,
        key=_passenger_candidate_rank,
        reverse=True,
    )
    selected: list[_FaceTrack] = []
    for candidate in ranked:
        track = candidate.track
        if any(_looks_like_same_moving_face(track, existing) for existing in selected):
            continue
        if all(_track_separation(track, existing) >= 0.06 for existing in selected):
            selected.append(track)
        if len(selected) == 2:
            break
    return selected


def _passenger_candidate_rank(candidate: _PassengerCandidate) -> tuple[int, int, int, float, float]:
    kind_priority = {
        "front_exit_visible": 4,
        "upper_rear_visible": 3,
        "enhanced_upper_rear_visible": 3,
        "standard_visible": 2,
        "single_exit_visible": 1,
    }.get(candidate.kind, 0)
    track = candidate.track
    return (
        kind_priority,
        min(track.hits, 6),
        min(track.last_ts_ms - track.first_ts_ms, 1200),
        max(observation.confidence for observation in track.observations),
        track.mean_confidence,
    )


def _looks_like_same_moving_face(first: _FaceTrack, second: _FaceTrack) -> bool:
    first_ordered = sorted(first.observations, key=lambda observation: observation.ts_ms)
    second_ordered = sorted(second.observations, key=lambda observation: observation.ts_ms)
    if not first_ordered or not second_ordered:
        return False
    if first_ordered[-1].ts_ms < second_ordered[0].ts_ms:
        earlier = first_ordered
        later = second_ordered
    elif second_ordered[-1].ts_ms < first_ordered[0].ts_ms:
        earlier = second_ordered
        later = first_ordered
    else:
        return False
    temporal_gap_ms = later[0].ts_ms - earlier[-1].ts_ms
    if temporal_gap_ms < 0 or temporal_gap_ms > 900:
        return False
    endpoint_distance = _face_distance(earlier[-1], later[0])
    if endpoint_distance > 0.14:
        return False
    if abs(first.mean_y_rel - second.mean_y_rel) > 0.10:
        return False
    width_ratio = max(first.mean_width_rel, second.mean_width_rel) / max(
        min(first.mean_width_rel, second.mean_width_rel),
        1e-6,
    )
    return width_ratio <= 1.8


def _tracks_overlap(first: _FaceTrack, second: _FaceTrack) -> bool:
    return first.first_ts_ms <= second.last_ts_ms and second.first_ts_ms <= first.last_ts_ms


def _looks_like_strict_driver_continuation(track: _FaceTrack, driver: _FaceTrack) -> bool:
    """Link only a geometrically continuous driver fragment.

    Passenger faces often become visible immediately after the driver is occluded. A
    loose moving-face rule merges those people into the driver. Driver fragments must
    therefore preserve position, scale, and vertical placement across a short gap.
    """

    if _tracks_overlap(track, driver):
        return False
    if track.first_ts_ms < driver.first_ts_ms:
        track, driver = driver, track
    gap_ms = track.first_ts_ms - driver.last_ts_ms
    if gap_ms < 0 or gap_ms > 500:
        return False
    previous = max(driver.observations, key=lambda observation: observation.ts_ms)
    current = min(track.observations, key=lambda observation: observation.ts_ms)
    width_ratio = max(previous.width_rel, current.width_rel) / max(
        min(previous.width_rel, current.width_rel),
        1e-6,
    )
    return (
        _face_distance(previous, current) <= 0.075
        and abs(previous.y_rel - current.y_rel) <= 0.055
        and width_ratio <= 1.35
    )


def _track_follows_driver_prediction(track: _FaceTrack, driver: _FaceTrack) -> bool:
    close_observations = 0
    checked_observations = 0
    for observation in track.observations:
        predicted = _predict_driver_position(driver, observation.ts_ms)
        if predicted is None:
            continue
        checked_observations += 1
        predicted_x, predicted_y = predicted
        distance = ((observation.x_rel - predicted_x) ** 2 + (observation.y_rel - predicted_y) ** 2) ** 0.5
        if distance <= 0.10:
            close_observations += 1
    return checked_observations >= 2 and close_observations >= max(2, int(round(checked_observations * 0.70)))


def _concurrent_face_pairs(
    first: _FaceTrack,
    second: _FaceTrack,
    *,
    max_time_gap_ms: int,
) -> list[tuple[FaceObservation, FaceObservation]]:
    pairs: list[tuple[FaceObservation, FaceObservation]] = []
    for observation in first.observations:
        nearest = min(
            second.observations,
            key=lambda candidate: abs(candidate.ts_ms - observation.ts_ms),
            default=None,
        )
        if nearest is not None and abs(nearest.ts_ms - observation.ts_ms) <= max_time_gap_ms:
            pairs.append((observation, nearest))
    return pairs


def _is_edge_artifact_track(track: _FaceTrack) -> bool:
    return track.mean_x_rel >= 0.90 and track.mean_y_rel < 0.32


def _is_scrfd_low_light_candidate_observation(observation: FaceObservation) -> bool:
    return (
        observation.confidence >= LOW_LIGHT_FACE_SCORE_THRESHOLD
        and 0.10 <= observation.y_rel <= 0.31
        and 0.08 <= observation.x_rel <= 0.82
        and 0.025 <= observation.width_rel <= 0.09
    )


def _has_nearby_observation(
    candidate: FaceObservation,
    observations: list[FaceObservation],
    *,
    max_distance: float,
) -> bool:
    return any(_face_distance(candidate, observation) <= max_distance for observation in observations)


def _matches_driver_track(
    observation: FaceObservation,
    driver: _FaceTrack,
    *,
    max_distance: float,
    max_time_gap_ms: int,
) -> bool:
    driver_observation = _nearest_driver_observation(driver, observation.ts_ms, max_time_gap_ms=max_time_gap_ms)
    if driver_observation is None:
        return False
    return _face_distance(observation, driver_observation) <= max_distance


def _matches_any_driver_track(
    observation: FaceObservation,
    drivers: list[_FaceTrack],
    *,
    max_distance: float,
    max_time_gap_ms: int,
) -> bool:
    return any(
        _matches_driver_track(
            observation,
            driver,
            max_distance=max_distance,
            max_time_gap_ms=max_time_gap_ms,
        )
        for driver in drivers
    )


def _nearest_driver_observation(
    driver: _FaceTrack,
    ts_ms: int,
    *,
    max_time_gap_ms: int,
) -> FaceObservation | None:
    nearest = min(driver.observations, key=lambda observation: abs(observation.ts_ms - ts_ms), default=None)
    if nearest is None or abs(nearest.ts_ms - ts_ms) > max_time_gap_ms:
        return None
    return nearest


def _without_any_driver_continuation_prefix(
    track: _FaceTrack,
    drivers: list[_FaceTrack],
    *,
    max_gap_ms: int,
    max_distance: float,
) -> _FaceTrack | None:
    observations = list(track.observations)
    while observations and any(
        _looks_like_driver_continuation(
            observations[0],
            driver,
            max_gap_ms=max_gap_ms,
            max_distance=max_distance,
        )
        for driver in drivers
    ):
        observations.pop(0)
    if not observations:
        return None
    return _FaceTrack(tuple(observations))


def _looks_like_driver_continuation(
    observation: FaceObservation,
    driver: _FaceTrack,
    *,
    max_gap_ms: int,
    max_distance: float,
) -> bool:
    if observation.ts_ms <= driver.last_ts_ms:
        return False
    if observation.ts_ms - driver.last_ts_ms > max_gap_ms:
        return False
    predicted = _predict_driver_position(driver, observation.ts_ms)
    if predicted is None:
        return False
    predicted_x, predicted_y = predicted
    if (
        observation.source == "yolo_face_enhanced"
        and observation.confidence >= 0.42
        and observation.y_rel <= predicted_y - 0.055
        and 0.10 <= observation.y_rel <= 0.16
        and 0.028 <= observation.width_rel <= 0.045
    ):
        return False
    distance = ((observation.x_rel - predicted_x) ** 2 + (observation.y_rel - predicted_y) ** 2) ** 0.5
    return distance <= max_distance


def _predict_driver_position(driver: _FaceTrack, ts_ms: int) -> tuple[float, float] | None:
    ordered = sorted(driver.observations, key=lambda observation: observation.ts_ms)
    if len(ordered) < 2:
        return None
    previous = ordered[-2]
    current = ordered[-1]
    delta_ms = current.ts_ms - previous.ts_ms
    if delta_ms <= 0:
        return None
    horizon_ms = ts_ms - current.ts_ms
    velocity_x = (current.x_rel - previous.x_rel) / delta_ms
    velocity_y = (current.y_rel - previous.y_rel) / delta_ms
    return (
        current.x_rel + velocity_x * horizon_ms,
        current.y_rel + velocity_y * horizon_ms,
    )


def _track_separation(first: _FaceTrack, second: _FaceTrack) -> float:
    second_by_ts = {observation.ts_ms: observation for observation in second.observations}
    overlaps = [
        abs(observation.x_rel - second_by_ts[observation.ts_ms].x_rel)
        for observation in first.observations
        if observation.ts_ms in second_by_ts
    ]
    if overlaps:
        return statistics.fmean(overlaps)
    return abs(first.mean_x_rel - second.mean_x_rel)


def _face_distance(first: FaceObservation, second: FaceObservation) -> float:
    return ((first.x_rel - second.x_rel) ** 2 + (first.y_rel - second.y_rel) ** 2) ** 0.5


def _sample_timestamps(path: Path, *, sample_interval_s: float, max_samples: int) -> list[int]:
    import cv2

    cap = cv2.VideoCapture(str(path))
    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
        frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    finally:
        cap.release()
    if fps <= 0.0 or frame_count <= 0:
        return []
    duration_s = frame_count / fps
    step = max(0.1, float(sample_interval_s))
    timestamps: list[int] = []
    t = 0.0
    while t <= duration_s + 1e-9:
        timestamps.append(int(round(t * 1000.0)))
        t += step
    if max_samples > 0 and len(timestamps) > max_samples:
        stride = max(1, round(len(timestamps) / max_samples))
        timestamps = timestamps[::stride][:max_samples]
    return timestamps


def _sample_track_hint_timestamps(
    hints: list[VehicleTrackHint],
    *,
    sample_interval_s: float,
    max_samples: int,
) -> list[int]:
    minimum_gap_ms = max(100, int(round(float(sample_interval_s) * 1000.0)))
    selected: list[int] = []
    last_by_track: dict[str, int] = {}
    for hint in sorted(hints, key=lambda item: (item.ts_ms, item.track_id)):
        previous = last_by_track.get(hint.track_id)
        if previous is not None and hint.ts_ms - previous < minimum_gap_ms:
            continue
        selected.append(hint.ts_ms)
        last_by_track[hint.track_id] = hint.ts_ms
    if max_samples > 0 and len(selected) > max_samples:
        stride = max(1, round(len(selected) / max_samples))
        selected = selected[::stride][:max_samples]
    return selected


def _frame_index_for_timestamp(ts_ms: int, fps: float) -> int:
    if fps <= 0.0:
        return 0
    return max(0, int(round((ts_ms / 1000.0) * fps)))


def _select_main_vehicle(detections: list[Any], frame_shape: tuple[int, ...]) -> Any | None:
    if not detections:
        return None
    frame_height, frame_width = frame_shape[:2]
    frame_area = float(frame_width * frame_height)
    candidates = [
        detection
        for detection in detections
        if detection.bbox.area / max(frame_area, 1.0) >= 0.015
        and detection.confidence >= MIN_MAIN_VEHICLE_CONFIDENCE
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda detection: (detection.bbox.area, detection.confidence))


def _select_main_vehicle_bbox(
    detections: list[Any],
    frame_shape: tuple[int, ...],
    bbox_type: Any,
    *,
    track_hint: VehicleTrackHint | None = None,
) -> Any | None:
    if track_hint is not None:
        aligned_bbox = _select_track_aligned_vehicle_bbox(detections, track_hint, frame_shape)
        if aligned_bbox is not None:
            return aligned_bbox
        hinted_bbox = _bbox_from_track_hint(track_hint, frame_shape, bbox_type)
        if hinted_bbox is not None:
            return hinted_bbox
    vehicle = _select_main_vehicle(detections, frame_shape)
    if vehicle is None:
        return None
    return vehicle.bbox


def _select_track_aligned_vehicle_bbox(
    detections: list[Any],
    track_hint: VehicleTrackHint,
    frame_shape: tuple[int, ...],
) -> Any | None:
    """Refine a primary runtime bbox with a same-frame detector bbox.

    The primary track is still the anchor. A detector bbox is only accepted when it
    substantially overlaps that anchor, preventing jumps to parked or secondary
    vehicles while recovering cabin crops when the runtime bbox is too tight.
    """

    if not detections:
        return None
    hint_bbox = _bbox_from_track_hint(track_hint, frame_shape, type(detections[0].bbox))
    if hint_bbox is None:
        return None
    candidates = []
    for detection in detections:
        if detection.confidence < MIN_MAIN_VEHICLE_CONFIDENCE:
            continue
        overlap = _bbox_overlap_metrics(detection.bbox, hint_bbox)
        if not _is_track_aligned_overlap(overlap):
            continue
        candidates.append((overlap["hint_coverage"], overlap["iou"], detection.bbox.area, detection.confidence, detection))
    if not candidates:
        return None
    return max(candidates, key=lambda item: item[:4])[-1].bbox


def _bbox_from_track_hint(track_hint: VehicleTrackHint, frame_shape: tuple[int, ...], bbox_type: Any) -> Any | None:
    frame_height, frame_width = frame_shape[:2]
    x_min, y_min, x_max, y_max = track_hint.bbox_xyxy
    x_min = max(0, min(frame_width - 1, int(x_min)))
    x_max = max(0, min(frame_width, int(x_max)))
    y_min = max(0, min(frame_height - 1, int(y_min)))
    y_max = max(0, min(frame_height, int(y_max)))
    if x_max <= x_min or y_max <= y_min:
        return None
    return bbox_type(x_min=x_min, y_min=y_min, x_max=x_max, y_max=y_max)


def _bbox_overlap_metrics(first: Any, second: Any) -> dict[str, float]:
    x_min = max(float(first.x_min), float(second.x_min))
    y_min = max(float(first.y_min), float(second.y_min))
    x_max = min(float(first.x_max), float(second.x_max))
    y_max = min(float(first.y_max), float(second.y_max))
    intersection = max(0.0, x_max - x_min) * max(0.0, y_max - y_min)
    first_area = max(0.0, float(first.x_max - first.x_min)) * max(0.0, float(first.y_max - first.y_min))
    second_area = max(0.0, float(second.x_max - second.x_min)) * max(0.0, float(second.y_max - second.y_min))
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


def _face_search_roi(bbox: Any, frame_shape: tuple[int, ...], bbox_type: Any) -> Any | None:
    return _cabin_roi(bbox, frame_shape, bbox_type)


def _cabin_roi(bbox: Any, frame_shape: tuple[int, ...], bbox_type: Any) -> Any | None:
    frame_height, frame_width = frame_shape[:2]
    width = bbox.x_max - bbox.x_min
    height = bbox.y_max - bbox.y_min
    if width <= 0 or height <= 0:
        return None
    x_pad = int(round(width * 0.06))
    return bbox_type(
        x_min=max(0, bbox.x_min - x_pad),
        y_min=max(0, bbox.y_min),
        x_max=min(frame_width, bbox.x_max + x_pad),
        y_max=min(frame_height, bbox.y_min + int(round(height * 0.72))),
    )


def _enhance_low_light_frame(frame: Any) -> Any:
    import cv2

    lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB)
    lightness, a_channel, b_channel = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    enhanced_lightness = clahe.apply(lightness)
    enhanced_lab = cv2.merge((enhanced_lightness, a_channel, b_channel))
    return cv2.cvtColor(enhanced_lab, cv2.COLOR_LAB2BGR)


def _face_to_observation(
    face_bbox: Any,
    vehicle_bbox: Any,
    confidence: float,
    *,
    ts_ms: int,
    source: str = "manual",
    vehicle_track_id: str | None = None,
) -> FaceObservation | None:
    vehicle_width = vehicle_bbox.x_max - vehicle_bbox.x_min
    vehicle_height = vehicle_bbox.y_max - vehicle_bbox.y_min
    face_width = face_bbox.x_max - face_bbox.x_min
    if vehicle_width <= 0 or vehicle_height <= 0 or face_width <= 0:
        return None
    face_cx = (face_bbox.x_min + face_bbox.x_max) / 2.0
    face_cy = (face_bbox.y_min + face_bbox.y_max) / 2.0
    return FaceObservation(
        ts_ms=int(ts_ms),
        x_rel=(face_cx - vehicle_bbox.x_min) / vehicle_width,
        y_rel=(face_cy - vehicle_bbox.y_min) / vehicle_height,
        width_rel=face_width / vehicle_width,
        confidence=float(confidence),
        source=source,
        x_min_rel=(face_bbox.x_min - vehicle_bbox.x_min) / vehicle_width,
        y_min_rel=(face_bbox.y_min - vehicle_bbox.y_min) / vehicle_height,
        x_max_rel=(face_bbox.x_max - vehicle_bbox.x_min) / vehicle_width,
        y_max_rel=(face_bbox.y_max - vehicle_bbox.y_min) / vehicle_height,
        vehicle_track_id=vehicle_track_id,
    )


def _passenger_events(
    *,
    input_path: Path,
    decisions: list[PassengerSeatDecision],
    vehicle_track_id: str = "untracked",
    preferred_rear_ts_ms: int | None = None,
) -> list[dict[str, Any]]:
    return [
        {
            "video_or_stream_id": input_path.name,
            "track_id": f"passenger:{vehicle_track_id}",
            "ts_ms": _passenger_event_timestamp(
                decision,
                preferred_rear_ts_ms=preferred_rear_ts_ms,
            ),
            "behavior_label": "normal",
            "behavior_conf": 0.0,
            "derived_labels": [decision.label],
            "derived_confidences": {decision.label: decision.confidence},
        }
        for decision in decisions
    ]


def _passenger_event_timestamp(
    decision: PassengerSeatDecision,
    *,
    preferred_rear_ts_ms: int | None,
) -> int:
    detected_ts_ms = decision.event_ts_ms if decision.event_ts_ms is not None else decision.first_ts_ms
    if decision.label == "passenger:front" or preferred_rear_ts_ms is None:
        return detected_ts_ms
    if abs(int(preferred_rear_ts_ms) - int(detected_ts_ms)) > 4000:
        return detected_ts_ms
    return int(preferred_rear_ts_ms)


def _best_visibility_timestamps_by_track(
    hints: list[Any],
    *,
    frame_width: int,
    frame_height: int,
) -> dict[str, int]:
    """Choose a near-camera view before the terminal frame-exit phase."""

    if frame_width <= 0 or frame_height <= 0:
        return {}
    grouped: dict[str, list[Any]] = {}
    for hint in hints:
        grouped.setdefault(str(hint.track_id), []).append(hint)
    selected: dict[str, int] = {}
    for track_id, track_hints in grouped.items():
        ordered = sorted(track_hints, key=lambda hint: hint.ts_ms)
        if not ordered:
            continue
        # At the 80th percentile the cabin is generally large enough for a
        # reliable annotation while the final clipped/empty tail is excluded.
        index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * 0.80)))
        selected[track_id] = int(ordered[index].ts_ms)
    return selected


def _require_file(path: Path) -> None:
    if not path.exists():
        raise FileNotFoundError(f"required delivery model file not found: {path}")


def _round_confidence(value: float) -> float:
    return round(max(0.0, min(1.0, float(value))), 4)
