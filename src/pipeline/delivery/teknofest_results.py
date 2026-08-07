"""Exporter for the official TEKNOFEST inference results.json contract."""

from __future__ import annotations

import argparse
import json
import re
import statistics
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any

from pipeline.delivery.track_hints import select_primary_vehicle_tracks

VALID_VEHICLE_TYPES = {"sedan", "suv", "hatchback", "pickup", "minibus", "panelvan", "kamyon"}
VALID_COLORS = {
    "beyaz",
    "siyah",
    "gri",
    "kirmizi",
    "mavi",
    "sari",
    "yesil",
    "turuncu",
    "kahverengi",
}
VALID_CATEGORIES = {"sofor_eylemi", "nesneler", "yolcular"}
VALID_LABELS = {
    "sofor_eylemi": {
        "arkaya_bakma",
        "esneme",
        "sigara_icme",
        "su_icme",
        "telefonla_konusma",
        "slalom",
        "etrafa_bakinma",
        "emniyet_kemeri_ihlali",
    },
    "nesneler": {"teknocan", "bilgisayar"},
    "yolcular": {"arka_koltuk_1", "arka_koltuk_2", "on_koltuk"},
}

VEHICLE_TYPE_ALIASES = {
    "car": "sedan",
    "sedan": "sedan",
    "saloon": "sedan",
    "coupe": "sedan",
    "convertible": "sedan",
    "roadster": "sedan",
    "suv": "suv",
    "crossover": "suv",
    "hatchback": "hatchback",
    "hatch": "hatchback",
    "wagon": "hatchback",
    "pickup": "pickup",
    "pick up": "pickup",
    "pick-up": "pickup",
    "minibus": "minibus",
    "bus": "minibus",
    "minivan": "minibus",
    "panelvan": "panelvan",
    "panel van": "panelvan",
    "van": "panelvan",
    "cargo van": "panelvan",
    "kamyon": "kamyon",
    "truck": "kamyon",
}

COLOR_ALIASES = {
    "white": "beyaz",
    "black": "siyah",
    "gray": "gri",
    "grey": "gri",
    "red": "kirmizi",
    "blue": "mavi",
    "yellow": "sari",
    "green": "yesil",
    "orange": "turuncu",
    "brown": "kahverengi",
}

BEHAVIOR_LABELS = {
    "phone_call": ("sofor_eylemi", "telefonla_konusma"),
    "smoking": ("sofor_eylemi", "sigara_icme"),
}

DERIVED_LABELS = {
    "phone_call": ("sofor_eylemi", "telefonla_konusma"),
    "smoking": ("sofor_eylemi", "sigara_icme"),
    "dangerous_driving": ("sofor_eylemi", "slalom"),
    "slalom_motion": ("sofor_eylemi", "slalom"),
    "driver_attention_off_center": ("sofor_eylemi", "etrafa_bakinma"),
    "driver_eye_fatigue_risk": ("sofor_eylemi", "esneme"),
    "driver_yawning": ("sofor_eylemi", "esneme"),
    "seatbelt_violation": ("sofor_eylemi", "emniyet_kemeri_ihlali"),
    "seatbelt:absent": ("sofor_eylemi", "emniyet_kemeri_ihlali"),
    "driver_drinking": ("sofor_eylemi", "su_icme"),
    "water_drinking": ("sofor_eylemi", "su_icme"),
    "drinking_water": ("sofor_eylemi", "su_icme"),
    "looking_back": ("sofor_eylemi", "arkaya_bakma"),
    "semantic:looking_back": ("sofor_eylemi", "arkaya_bakma"),
    "semantic:attention_off_center": ("sofor_eylemi", "etrafa_bakinma"),
    "cabin:computer": ("nesneler", "bilgisayar"),
    "cabin:laptop": ("nesneler", "bilgisayar"),
    "cabin:tablet": ("nesneler", "bilgisayar"),
    "cabin:teknocan": ("nesneler", "teknocan"),
    "cabin:toy": ("nesneler", "teknocan"),
    "semantic:cabin:toy": ("nesneler", "teknocan"),
    "passenger:rear_left": ("yolcular", "arka_koltuk_1"),
    "passenger:rear_right": ("yolcular", "arka_koltuk_2"),
    "passenger:front": ("yolcular", "on_koltuk"),
}

PLATE_RE = re.compile(
    r"^(0[1-9]|[1-7][0-9]|8[01])"
    r"((\s?[a-zA-Z]\s?)(\d{4,5})|(\s?[a-zA-Z]{2}\s?)(\d{3,4})|(\s?[a-zA-Z]{3}\s?)(\d{2,3}))$"
)


def build_teknofest_results(
    events: list[dict[str, Any]],
    *,
    video_id: str | None = None,
    min_event_gap_s: float = 0.5,
    event_episode_gap_s: float = 1.5,
) -> dict[str, Any]:
    """Build the official results.json payload from runtime event rows."""

    if not events:
        raise ValueError("events must contain at least one runtime event")

    vehicle = _build_vehicle_summary(events)
    detections = _build_detections(
        events,
        min_event_gap_s=min_event_gap_s,
        event_episode_gap_s=event_episode_gap_s,
    )
    result = {
        "video_id": video_id or _video_id(events),
        "arac_bilgisi": vehicle,
        "tespitler": detections,
    }
    _validate_result(result)
    return result


def export_teknofest_results(
    *,
    run_dir: Path | str,
    output_path: Path | str,
    video_id: str | None = None,
    min_event_gap_s: float = 0.5,
    event_episode_gap_s: float = 1.5,
    extra_events: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Read a runtime output directory and write the official results.json file."""

    run_dir = Path(run_dir)
    output_path = Path(output_path)
    events_path = run_dir / "events.jsonl"
    if not events_path.exists():
        raise FileNotFoundError(f"events.jsonl not found: {events_path}")
    events = _read_jsonl(events_path)
    if extra_events:
        events.extend(extra_events)
    result = build_teknofest_results(
        events,
        video_id=video_id,
        min_event_gap_s=min_event_gap_s,
        event_episode_gap_s=event_episode_gap_s,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            value = json.loads(line)
            if not isinstance(value, dict):
                raise ValueError(f"{path}:{line_number} is not a JSON object")
            rows.append(value)
    return rows


def _build_vehicle_summary(events: list[dict[str, Any]]) -> dict[str, Any]:
    row = _select_vehicle_row(events)
    track_id = str(row.get("track_id") or "")
    selected_track_rows = [event for event in events if str(event.get("track_id") or "") == track_id] or events
    track_rows = _rows_for_same_vehicle(events, selected_track_rows)

    semantic_type_rows = [
        event
        for event in events
        if str(event.get("vehicle_type_model") or "").strip().casefold() == "clip-temporal-consensus"
    ]
    refined_type_rows = [
        event
        for event in track_rows
        if str(event.get("vehicle_type_model") or "").strip().casefold() not in {"", "yolo-coco"}
    ]
    type_rows = semantic_type_rows or refined_type_rows or track_rows

    vehicle_type, vehicle_type_conf = _dominant_track_value(
        type_rows,
        value_keys=("vehicle_type", "vehicle_type_label", "vehicle_label"),
        confidence_keys=("vehicle_type_conf",),
        normalizer=_normalize_vehicle_type,
    )
    if vehicle_type is None:
        raise ValueError("valid vehicle type is required for arac_bilgisi.tip")

    color, color_conf = _dominant_track_value(
        track_rows,
        value_keys=("vehicle_color", "color", "renk"),
        confidence_keys=("vehicle_color_conf", "color_conf", "renk_conf"),
        normalizer=_normalize_color,
    )
    if color is None:
        raise ValueError("valid vehicle color is required for arac_bilgisi.renk")

    native_plate_rows = [
        event
        for event in events
        if str(event.get("plate_text_model") or "").strip().casefold()
        == "native-resolution-temporal-consensus"
    ]
    plate, plate_conf = _dominant_plate(native_plate_rows or track_rows)
    confidence_parts = [vehicle_type_conf, color_conf]
    if plate:
        confidence_parts.append(plate_conf)
    confidence = _mean_confidence(confidence_parts)
    return {
        "tip": vehicle_type,
        "plaka": plate,
        "renk": color,
        "confidence_score": confidence,
    }


def _rows_for_same_vehicle(
    events: list[dict[str, Any]],
    selected_track_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Merge scene-cut track fragments when the same validated plate links them."""

    primary_tracks = select_primary_vehicle_tracks(events)
    if primary_tracks:
        primary_track_ids = {track.track_id for track in primary_tracks}
        selected_track_id = str(selected_track_rows[0].get("track_id") or "")
        if selected_track_id in primary_track_ids:
            primary_rows = [
                event for event in events if str(event.get("track_id") or "") in primary_track_ids
            ]
            if primary_rows:
                return primary_rows

    plate, _ = _dominant_plate(selected_track_rows)
    if not plate:
        return selected_track_rows

    matching_track_ids = {
        str(event.get("track_id") or "")
        for event in events
        if _normalize_plate(event.get("plate_text")) == plate
    }
    if not matching_track_ids:
        return selected_track_rows
    return [event for event in events if str(event.get("track_id") or "") in matching_track_ids]


def _select_vehicle_row(events: list[dict[str, Any]]) -> dict[str, Any]:
    candidates = [
        event
        for event in events
        if _normalize_vehicle_type(_first_present(event, "vehicle_type", "vehicle_type_label", "vehicle_label"))
        is not None
    ]
    if not candidates:
        raise ValueError("valid vehicle type is required for arac_bilgisi.tip")
    color_candidates = [
        event for event in candidates if _normalize_color(_first_present(event, "vehicle_color", "color", "renk"))
    ]
    if not color_candidates:
        raise ValueError("valid vehicle color is required for arac_bilgisi.renk")

    rows_by_track: dict[str, list[dict[str, Any]]] = {}
    for event in color_candidates:
        track_id = str(event.get("track_id") or "")
        rows_by_track.setdefault(track_id, []).append(event)

    def track_score(rows: list[dict[str, Any]]) -> tuple[int, float, int, int, int, float, int]:
        visual_dominance = _track_visual_dominance(rows)
        persistence = min(len(rows), 30)
        detailed_count = sum(1 for row in rows if row.get("analysis_scope") == "detailed")
        plate_count = sum(1 for row in rows if _normalize_plate(row.get("plate_text")))
        mean_confidence = _mean_confidence(
            [
                _to_float(row.get("vehicle_conf"))
                for row in rows
                if _to_float(row.get("vehicle_conf")) is not None
            ]
        )
        latest_ts = max((int(row.get("ts_ms") or 0) for row in rows), default=0)
        return (
            1 if plate_count > 0 else 0,
            visual_dominance,
            persistence,
            detailed_count,
            plate_count,
            mean_confidence,
            latest_ts,
        )

    selected_track_rows = max(rows_by_track.values(), key=track_score)

    def row_score(event: dict[str, Any]) -> tuple[int, float, float, float, float, int]:
        return (
            1 if _normalize_plate(event.get("plate_text")) else 0,
            _bbox_area(event.get("vehicle_bbox")),
            _to_float(event.get("vehicle_type_conf")) or 0.0,
            _to_float(event.get("vehicle_color_conf") or event.get("color_conf") or event.get("renk_conf")) or 0.0,
            _to_float(event.get("vehicle_conf")) or 0.0,
            int(event.get("ts_ms") or 0),
        )

    return max(selected_track_rows, key=row_score)


def _track_visual_dominance(rows: list[dict[str, Any]]) -> float:
    areas = [_bbox_area(row.get("vehicle_bbox")) for row in rows]
    positive_areas = [area for area in areas if area > 0.0]
    if not positive_areas:
        return 0.0
    clipped_rows = sum(1 for row in rows if _bbox_touches_top_or_left_edge(row.get("vehicle_bbox")))
    unclipped_ratio = 1.0 - (clipped_rows / max(1, len(rows)))
    return float(statistics.median(positive_areas)) * max(0.0, unclipped_ratio)


def _bbox_area(value: Any) -> float:
    if isinstance(value, dict):
        x_min = _to_float(value.get("x_min"))
        y_min = _to_float(value.get("y_min"))
        x_max = _to_float(value.get("x_max"))
        y_max = _to_float(value.get("y_max"))
    elif isinstance(value, (list, tuple)) and len(value) >= 4:
        x_min = _to_float(value[0])
        y_min = _to_float(value[1])
        x_max = _to_float(value[2])
        y_max = _to_float(value[3])
    else:
        return 0.0
    if x_min is None or y_min is None or x_max is None or y_max is None:
        return 0.0
    return max(0.0, x_max - x_min) * max(0.0, y_max - y_min)


def _bbox_touches_top_or_left_edge(value: Any) -> bool:
    if isinstance(value, dict):
        x_min = _to_float(value.get("x_min"))
        y_min = _to_float(value.get("y_min"))
    elif isinstance(value, (list, tuple)) and len(value) >= 2:
        x_min = _to_float(value[0])
        y_min = _to_float(value[1])
    else:
        return False
    return (x_min is not None and x_min <= 1.0) or (y_min is not None and y_min <= 1.0)


def _build_detections(
    events: list[dict[str, Any]],
    *,
    min_event_gap_s: float,
    event_episode_gap_s: float,
) -> list[dict[str, Any]]:
    suppressions_by_track: dict[str, dict[str, list[tuple[int | None, int | None]]]] = {}
    for event in events:
        track_id = str(event.get("track_id") or "")
        for source_label in event.get("suppress_derived_labels") or []:
            suppressions_by_track.setdefault(track_id, {}).setdefault(str(source_label), []).append(
                (
                    _to_int(event.get("suppression_start_ms")),
                    _to_int(event.get("suppression_end_ms")),
                )
            )

    raw: list[dict[str, Any]] = []
    for event in sorted(events, key=lambda item: int(item.get("ts_ms") or 0)):
        seen_in_row: set[tuple[str, str]] = set()
        behavior = str(event.get("behavior_label") or "")
        if behavior in BEHAVIOR_LABELS:
            category, label = BEHAVIOR_LABELS[behavior]
            seen_in_row.add((category, label))
            raw.append(_detection(event, category, label, source_label=behavior, confidence_field="behavior_conf"))
        for source_label in event.get("derived_labels") or []:
            source_label = str(source_label)
            track_id = str(event.get("track_id") or "")
            ts_ms = int(event.get("ts_ms") or 0)
            if any(
                (start_ms is None or ts_ms >= start_ms) and (end_ms is None or ts_ms <= end_ms)
                for start_ms, end_ms in suppressions_by_track.get(track_id, {}).get(source_label, [])
            ):
                continue
            mapped = DERIVED_LABELS.get(source_label)
            if mapped is None:
                continue
            category, label = mapped
            if (category, label) in seen_in_row:
                continue
            seen_in_row.add((category, label))
            raw.append(_detection(event, category, label, source_label=source_label))
    return _collapse_detections(
        raw,
        episode_gap_s=max(float(min_event_gap_s), float(event_episode_gap_s)),
    )


def _detection(
    event: dict[str, Any],
    category: str,
    label: str,
    *,
    source_label: str,
    confidence_field: str | None = None,
) -> dict[str, Any]:
    row = {
        "zaman_saniye": round(float(event.get("ts_ms") or 0) / 1000.0, 3),
        "kategori": category,
        "etiket": label,
        "confidence_score": _label_confidence(event, source_label, confidence_field=confidence_field),
        "_track_id": _physical_track_id(event.get("track_id")),
        "_source_label": source_label,
    }
    episode_ts_ms = _to_int(event.get("episode_ts_ms"))
    if episode_ts_ms is not None:
        row["_episode_zaman_saniye"] = round(float(episode_ts_ms) / 1000.0, 3)
    return row


def _collapse_detections(rows: list[dict[str, Any]], *, episode_gap_s: float) -> list[dict[str, Any]]:
    rows_by_track_label: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for row in rows:
        key = (str(row.get("_track_id", "")), str(row["kategori"]), str(row["etiket"]))
        rows_by_track_label.setdefault(key, []).append(row)

    collapsed: list[dict[str, Any]] = []
    for label_rows in rows_by_track_label.values():
        episode: list[dict[str, Any]] = []
        episode_representatives: list[dict[str, Any]] = []
        for row in sorted(label_rows, key=_episode_time_s):
            time_s = _episode_time_s(row)
            if episode and time_s - _episode_time_s(episode[-1]) > episode_gap_s:
                episode_representatives.append(_episode_representative(episode))
                episode = []
            episode.append(row)
        if episode:
            episode_representatives.append(_episode_representative(episode))
        if episode_representatives:
            collapsed.append(_track_label_representative(episode_representatives))

    ordered = sorted(
        collapsed,
        key=lambda item: (float(item["zaman_saniye"]), str(item["kategori"]), str(item["etiket"])),
    )
    for row in ordered:
        row.pop("_episode_zaman_saniye", None)
        row.pop("_track_id", None)
        row.pop("_source_label", None)
    return ordered


def _episode_time_s(row: dict[str, Any]) -> float:
    return float(row.get("_episode_zaman_saniye", row["zaman_saniye"]))


def _physical_track_id(value: Any) -> str:
    track_id = "" if value is None else str(value)
    for prefix in ("seatbelt:", "passenger:"):
        if track_id.startswith(prefix):
            return track_id[len(prefix) :]
    return track_id


def _track_label_representative(rows: list[dict[str, Any]]) -> dict[str, Any]:
    semantic_rows = [
        row for row in rows if str(row.get("_source_label", "")).startswith("semantic:")
    ]
    candidates = semantic_rows or rows
    ordered = sorted(candidates, key=lambda item: float(item["zaman_saniye"]))
    category = str(ordered[0]["kategori"])
    if category == "sofor_eylemi":
        onset = dict(ordered[0])
        onset["confidence_score"] = max(float(item["confidence_score"]) for item in candidates)
        return onset
    return max(
        candidates,
        key=lambda item: (
            float(item["confidence_score"]),
            -float(item["zaman_saniye"]),
        ),
    )


def _episode_representative(rows: list[dict[str, Any]]) -> dict[str, Any]:
    ordered = sorted(rows, key=lambda item: float(item["zaman_saniye"]))
    if str(ordered[0]["kategori"]) == "nesneler":
        return ordered[len(ordered) // 2]
    if str(ordered[0]["kategori"]) == "sofor_eylemi":
        onset = dict(ordered[0])
        onset["confidence_score"] = max(float(item["confidence_score"]) for item in ordered)
        return onset
    return max(
        ordered,
        key=lambda item: (
            float(item["confidence_score"]),
            -float(item["zaman_saniye"]),
        ),
    )


def _label_confidence(
    event: dict[str, Any],
    source_label: str,
    *,
    confidence_field: str | None,
) -> float:
    if confidence_field is not None:
        direct = _to_float(event.get(confidence_field))
        if direct is not None:
            return _round_confidence(direct)
    derived_confidences = event.get("derived_confidences") or {}
    if isinstance(derived_confidences, dict):
        direct = _to_float(derived_confidences.get(source_label))
        if direct is not None:
            return _round_confidence(direct)
    for field in ("confidence_score", "behavior_conf", "vehicle_conf"):
        direct = _to_float(event.get(field))
        if direct is not None and direct > 0.0:
            return _round_confidence(direct)
    return 0.5


def _video_id(events: list[dict[str, Any]]) -> str:
    for event in events:
        value = event.get("video_or_stream_id")
        if value:
            return str(value)
    raise ValueError("video_id was not provided and events do not include video_or_stream_id")


def _dominant_plate(events: list[dict[str, Any]]) -> tuple[str, float | None]:
    counts: Counter[str] = Counter()
    confidences: dict[str, list[float]] = {}
    for event in events:
        plate = _normalize_plate(event.get("plate_text"))
        if plate is None:
            continue
        counts[plate] += 1
        conf = _to_float(event.get("ocr_conf"))
        if conf is not None:
            confidences.setdefault(plate, []).append(conf)
    if not counts:
        return "", None
    plate, _ = counts.most_common(1)[0]
    return plate, _mean_confidence(confidences.get(plate, []))


def _dominant_track_value(
    events: list[dict[str, Any]],
    *,
    value_keys: tuple[str, ...],
    confidence_keys: tuple[str, ...],
    normalizer: Any,
) -> tuple[str | None, float | None]:
    counts: Counter[str] = Counter()
    confidences: dict[str, list[float]] = {}
    latest_ts: dict[str, int] = {}
    for event in events:
        value = normalizer(_first_present(event, *value_keys))
        if value is None:
            continue
        counts[value] += 1
        latest_ts[value] = max(latest_ts.get(value, 0), int(event.get("ts_ms") or 0))
        confidence = _first_float(event, *confidence_keys)
        if confidence is not None:
            confidences.setdefault(value, []).append(confidence)
    if not counts:
        return None, None
    value = max(
        counts,
        key=lambda item: (
            counts[item],
            _mean_confidence(confidences.get(item, [])),
            latest_ts.get(item, 0),
        ),
    )
    return value, _mean_confidence(confidences.get(value, []))


def _normalize_plate(value: Any) -> str | None:
    if value is None:
        return None
    text = re.sub(r"\s+", "", str(value)).upper()
    if not text or PLATE_RE.fullmatch(text) is None:
        return None
    return text


def _normalize_vehicle_type(value: Any) -> str | None:
    token = _ascii_token(value)
    if not token:
        return None
    if token in VALID_VEHICLE_TYPES:
        return token
    return VEHICLE_TYPE_ALIASES.get(token)


def _normalize_color(value: Any) -> str | None:
    token = _ascii_token(value)
    if not token:
        return None
    if token in VALID_COLORS:
        return token
    return COLOR_ALIASES.get(token)


def _ascii_token(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip().casefold()
    text = text.replace("ı", "i")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[_\-/]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _first_present(row: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = row.get(key)
        if value not in (None, ""):
            return value
    return None


def _first_float(row: dict[str, Any], *keys: str) -> float | None:
    for key in keys:
        value = _to_float(row.get(key))
        if value is not None:
            return value
    return None


def _mean_confidence(values: list[float | None]) -> float:
    valid = [float(value) for value in values if value is not None]
    if not valid:
        return 0.5
    return _round_confidence(statistics.fmean(valid))


def _round_confidence(value: float) -> float:
    return round(max(0.0, min(1.0, float(value))), 4)


def _to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _validate_result(result: dict[str, Any]) -> None:
    vehicle = result.get("arac_bilgisi")
    if not isinstance(vehicle, dict):
        raise ValueError("arac_bilgisi must be an object")
    if vehicle.get("tip") not in VALID_VEHICLE_TYPES:
        raise ValueError(f"invalid vehicle type: {vehicle.get('tip')}")
    if vehicle.get("renk") not in VALID_COLORS:
        raise ValueError(f"invalid vehicle color: {vehicle.get('renk')}")
    confidence = _to_float(vehicle.get("confidence_score"))
    if confidence is None or not 0.0 <= confidence <= 1.0:
        raise ValueError("arac_bilgisi.confidence_score must be between 0 and 1")
    for item in result.get("tespitler") or []:
        category = item.get("kategori")
        label = item.get("etiket")
        if category not in VALID_CATEGORIES:
            raise ValueError(f"invalid category: {category}")
        if label not in VALID_LABELS[str(category)]:
            raise ValueError(f"invalid label for {category}: {label}")
        if not _is_ascii_lower(str(category)) or not _is_ascii_lower(str(label)):
            raise ValueError(f"non-ascii or uppercase label: {category}/{label}")
        confidence = _to_float(item.get("confidence_score"))
        if confidence is None or not 0.0 <= confidence <= 1.0:
            raise ValueError("tespitler[].confidence_score must be between 0 and 1")


def _is_ascii_lower(value: str) -> bool:
    return value == value.lower() and value.isascii()


def main() -> None:
    parser = argparse.ArgumentParser(description="Export TEKNOFEST results.json from a runtime run directory.")
    parser.add_argument("--run-dir", required=True, type=Path, help="Directory containing events.jsonl")
    parser.add_argument("--output", required=True, type=Path, help="Path to write results.json")
    parser.add_argument("--video-id", default=None)
    parser.add_argument("--min-event-gap-s", default=0.5, type=float)
    parser.add_argument("--event-episode-gap-s", default=1.5, type=float)
    args = parser.parse_args()
    export_teknofest_results(
        run_dir=args.run_dir,
        output_path=args.output,
        video_id=args.video_id,
        min_event_gap_s=args.min_event_gap_s,
        event_episode_gap_s=args.event_episode_gap_s,
    )


if __name__ == "__main__":
    main()
