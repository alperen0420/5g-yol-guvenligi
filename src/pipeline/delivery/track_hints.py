"""Vehicle track hints exported by the canonical runtime pipeline."""

from __future__ import annotations

import json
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
    """Return hints for one delivery primary vehicle track.

    Runtime can analyze multiple moving tracks. Delivery-only cabin models need one
    stable vehicle crop, so this selects a single detailed track and never falls
    through to parked or secondary vehicles after that track leaves the frame.
    """

    primary = select_primary_vehicle_track(_read_event_rows(run_dir))
    if primary is None:
        return []
    return list(primary.hints)


def select_primary_vehicle_track(rows: list[dict[str, Any]]) -> PrimaryVehicleTrack | None:
    tracks: dict[str, list[tuple[dict[str, Any], VehicleTrackHint]]] = {}
    for row in rows:
        hint = _hint_from_event_row(row)
        if hint is None:
            continue
        tracks.setdefault(hint.track_id, []).append((row, hint))
    if not tracks:
        return None

    scored: list[PrimaryVehicleTrack] = []
    for track_id, items in tracks.items():
        rows_for_track = [row for row, _hint in items]
        hints = tuple(sorted((hint for _row, hint in items), key=lambda hint: hint.ts_ms))
        score = _primary_track_score(rows_for_track, hints)
        scored.append(PrimaryVehicleTrack(track_id=track_id, hints=hints, score=score))
    return max(scored, key=lambda track: track.score)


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
