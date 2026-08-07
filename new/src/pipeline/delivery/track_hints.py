"""Vehicle track hints exported by the canonical runtime pipeline."""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class VehicleTrackHint:
    ts_ms: int
    track_id: str
    bbox_xyxy: tuple[int, int, int, int]
    vehicle_conf: float = 0.0
    vehicle_label: str | None = None

    @property
    def area(self) -> float:
        x_min, y_min, x_max, y_max = self.bbox_xyxy
        return float(max(0, x_max - x_min) * max(0, y_max - y_min))


@dataclass(frozen=True, slots=True)
class PrimaryVehicleTrack:
    track_id: str
    hints: tuple[VehicleTrackHint, ...]
    score: tuple[float, ...]


def load_vehicle_track_hints(run_dir: Path | str | None) -> list[VehicleTrackHint]:
    """Read detailed vehicle bboxes from a runtime output directory."""

    rows = _read_event_rows(run_dir)
    hints: list[VehicleTrackHint] = []
    for row in rows:
        hint = _hint_from_event_row(row)
        if hint is not None:
            hints.append(hint)
    return sorted(hints, key=lambda hint: (hint.ts_ms, hint.track_id))


def load_primary_vehicle_track_hints(run_dir: Path | str | None) -> list[VehicleTrackHint]:
    """Return hints for all scene fragments belonging to the primary vehicle.

    A montage can assign a new tracker identity to the same vehicle after every
    scene cut. Fragments are linked by plate first and, for plate-missing scenes,
    only by matching appearance plus non-overlapping, sufficiently long tracks.
    """

    tracks = select_primary_vehicle_tracks(_read_event_rows(run_dir))
    return sorted(
        [hint for track in tracks for hint in track.hints],
        key=lambda hint: (hint.ts_ms, hint.track_id),
    )


def select_primary_vehicle_tracks(rows: list[dict[str, Any]]) -> list[PrimaryVehicleTrack]:
    """Select scene-disjoint tracker fragments representing one physical vehicle."""

    candidates = _primary_track_candidates(rows)
    if not candidates:
        return []
    anchor = max(candidates, key=lambda track: track.score)
    rows_by_track: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        track_id = str(row.get("track_id") or "")
        if track_id:
            rows_by_track.setdefault(track_id, []).append(row)

    anchor_rows = rows_by_track.get(anchor.track_id, [])
    anchor_plate = _dominant_plate_token(anchor_rows)
    selected: list[PrimaryVehicleTrack] = [anchor]
    remaining = [track for track in candidates if track.track_id != anchor.track_id]

    if anchor_plate:
        plate_linked = [
            track
            for track in remaining
            if _track_plate_matches(
                rows_by_track.get(track.track_id, []),
                anchor_plate=anchor_plate,
                anchor_rows=anchor_rows,
            )
        ]
        selected.extend(plate_linked)
        linked_ids = {track.track_id for track in plate_linked}
        remaining = [track for track in remaining if track.track_id not in linked_ids]

    for track in sorted(remaining, key=lambda item: item.hints[0].ts_ms):
        candidate_rows = rows_by_track.get(track.track_id, [])
        if len(track.hints) < 6:
            continue
        if not _same_vehicle_appearance(anchor_rows, candidate_rows, anchor, track):
            continue
        if any(_tracks_overlap_in_time(track, existing) for existing in selected):
            continue
        selected.append(track)

    return sorted(selected, key=lambda track: track.hints[0].ts_ms)


def select_primary_vehicle_track(rows: list[dict[str, Any]]) -> PrimaryVehicleTrack | None:
    candidates = _primary_track_candidates(rows)
    if not candidates:
        return None
    return max(candidates, key=lambda track: track.score)


def _primary_track_candidates(rows: list[dict[str, Any]]) -> list[PrimaryVehicleTrack]:
    tracks: dict[str, list[tuple[dict[str, Any], VehicleTrackHint]]] = {}
    for row in rows:
        hint = _hint_from_event_row(row)
        if hint is None:
            continue
        tracks.setdefault(hint.track_id, []).append((row, hint))
    if not tracks:
        return []

    scored: list[PrimaryVehicleTrack] = []
    for track_id, items in tracks.items():
        rows_for_track = [row for row, _hint in items]
        hints = tuple(sorted((hint for _row, hint in items), key=lambda hint: hint.ts_ms))
        score = _primary_track_score(rows_for_track, hints)
        scored.append(PrimaryVehicleTrack(track_id=track_id, hints=hints, score=score))
    return scored


def _dominant_plate_token(rows: list[dict[str, Any]]) -> str | None:
    counts: Counter[str] = Counter()
    for row in rows:
        token = re.sub(r"[^A-Z0-9]", "", str(row.get("plate_text") or "").upper())
        if len(token) >= 5:
            counts[token] += 1
    return counts.most_common(1)[0][0] if counts else None


def _track_plate_matches(
    rows: list[dict[str, Any]],
    *,
    anchor_plate: str,
    anchor_rows: list[dict[str, Any]],
) -> bool:
    candidate_plate = _dominant_plate_token(rows)
    if candidate_plate is None:
        return False
    if candidate_plate == anchor_plate:
        return True
    if _edit_distance(candidate_plate, anchor_plate) > 2:
        return False
    # A low-resolution body-type vote is less reliable than a near-matching
    # plate.  Require the stable colour signal here, but do not reject a scene
    # fragment solely because its sedan/SUV vote changed with viewpoint.
    return _same_vehicle_color(anchor_rows, rows)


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


def _same_vehicle_appearance(
    anchor_rows: list[dict[str, Any]],
    candidate_rows: list[dict[str, Any]],
    anchor: PrimaryVehicleTrack,
    candidate: PrimaryVehicleTrack,
) -> bool:
    if not _same_basic_appearance(anchor_rows, candidate_rows):
        return False
    anchor_area = _median([hint.area for hint in anchor.hints])
    candidate_area = _median([hint.area for hint in candidate.hints])
    if anchor_area <= 0.0 or candidate_area <= 0.0:
        return False
    return max(anchor_area, candidate_area) / min(anchor_area, candidate_area) <= 4.0


def _same_basic_appearance(first_rows: list[dict[str, Any]], second_rows: list[dict[str, Any]]) -> bool:
    if not _same_vehicle_color(first_rows, second_rows):
        return False
    first_type = _dominant_token(first_rows, "vehicle_type", "vehicle_label")
    second_type = _dominant_token(second_rows, "vehicle_type", "vehicle_label")
    return bool(first_type and first_type == second_type)


def _same_vehicle_color(first_rows: list[dict[str, Any]], second_rows: list[dict[str, Any]]) -> bool:
    first_color = _dominant_token(first_rows, "vehicle_color", "color", "renk")
    second_color = _dominant_token(second_rows, "vehicle_color", "color", "renk")
    return bool(first_color and first_color == second_color)


def _dominant_token(rows: list[dict[str, Any]], *keys: str) -> str | None:
    counts: Counter[str] = Counter()
    for row in rows:
        for key in keys:
            value = _to_label(row.get(key))
            if value:
                counts[value.casefold()] += 1
                break
    return counts.most_common(1)[0][0] if counts else None


def _tracks_overlap_in_time(first: PrimaryVehicleTrack, second: PrimaryVehicleTrack) -> bool:
    first_start, first_end = first.hints[0].ts_ms, first.hints[-1].ts_ms
    second_start, second_end = second.hints[0].ts_ms, second.hints[-1].ts_ms
    return max(first_start, second_start) <= min(first_end, second_end)


def select_vehicle_track_hint(
    hints: list[VehicleTrackHint],
    ts_ms: int,
    *,
    max_gap_ms: int = 800,
) -> VehicleTrackHint | None:
    """Return the nearest detailed track hint for the requested timestamp."""

    if not hints:
        return None
    selected = min(
        hints,
        key=lambda hint: (
            abs(hint.ts_ms - int(ts_ms)),
            -hint.vehicle_conf,
            -hint.area,
        ),
    )
    if abs(selected.ts_ms - int(ts_ms)) > max_gap_ms:
        return None
    return selected


def _read_event_rows(run_dir: Path | str | None) -> list[dict[str, Any]]:
    if run_dir is None:
        return []
    events_path = Path(run_dir) / "events.jsonl"
    if not events_path.exists():
        return []
    rows: list[dict[str, Any]] = []
    with events_path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            row = json.loads(line)
            if isinstance(row, dict):
                rows.append(row)
    return rows


def _hint_from_event_row(row: dict[str, Any]) -> VehicleTrackHint | None:
    if row.get("analysis_scope") != "detailed":
        return None
    bbox = _coerce_bbox(row.get("vehicle_bbox"))
    if bbox is None:
        return None
    return VehicleTrackHint(
        ts_ms=int(row.get("ts_ms") or 0),
        track_id=str(row.get("track_id") or ""),
        bbox_xyxy=bbox,
        vehicle_conf=_to_float(row.get("vehicle_conf")) or 0.0,
        vehicle_label=_to_label(row.get("vehicle_label")),
    )


def _primary_track_score(rows: list[dict[str, Any]], hints: tuple[VehicleTrackHint, ...]) -> tuple[float, ...]:
    plate_rows = sum(1 for row in rows if _to_label(row.get("plate_text")))
    support_rows = sum(1 for row in rows if _has_driver_or_cabin_signal(row))
    detailed_count = len(rows)
    confidences = [hint.vehicle_conf for hint in hints if hint.vehicle_conf > 0.0]
    mean_confidence = sum(confidences) / len(confidences) if confidences else 0.0
    visual_dominance = _median([hint.area for hint in hints])
    x_centers = [(hint.bbox_xyxy[0] + hint.bbox_xyxy[2]) / 2.0 for hint in hints]
    x_span = max(x_centers) - min(x_centers) if x_centers else 0.0
    first_ts = min((hint.ts_ms for hint in hints), default=0)

    return (
        1.0 if plate_rows > 0 else 0.0,
        float(min(support_rows, 8)),
        float(min(detailed_count, 12)),
        min(x_span / 200.0, 1.0),
        visual_dominance,
        mean_confidence,
        -float(first_ts) / 100000.0,
    )


def _has_driver_or_cabin_signal(row: dict[str, Any]) -> bool:
    behavior = str(row.get("behavior_label") or "")
    if behavior and behavior != "normal":
        return True
    for label in row.get("derived_labels") or []:
        label = str(label)
        if label and label != "normal":
            return True
    return False


def _median(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[mid])
    return float((ordered[mid - 1] + ordered[mid]) / 2.0)


def _coerce_bbox(value: Any) -> tuple[int, int, int, int] | None:
    if isinstance(value, dict):
        raw = [value.get("x_min"), value.get("y_min"), value.get("x_max"), value.get("y_max")]
    elif isinstance(value, (list, tuple)) and len(value) >= 4:
        raw = list(value[:4])
    else:
        return None
    try:
        x_min, y_min, x_max, y_max = [int(round(float(item))) for item in raw]
    except (TypeError, ValueError):
        return None
    if x_max <= x_min or y_max <= y_min:
        return None
    return x_min, y_min, x_max, y_max


def _to_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_label(value: Any) -> str | None:
    if value in (None, ""):
        return None
    return str(value)
