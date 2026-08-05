"""Buffered semantic action selector for low-resolution delivery videos."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from pipeline.delivery.track_hints import load_primary_vehicle_track_hints


CLIP_MODEL_PATH = Path.home() / ".cache" / "clip" / "ViT-B-32.pt"
ACTION_MODEL_PATH = (
    Path("artifacts")
    / "models"
    / "driver_action_classifier"
    / "statefarm_mobilenetv3_small"
    / "best.pth"
)
BATCH_SIZE = 64
HEAD_SOURCE_LABELS = ("looking_back", "driver_attention_off_center")
TOY_SOURCE_LABEL = "cabin:toy"
YAW_TAG_RE = re.compile(r"^face_yaw_deg:(-?\d+(?:\.\d+)?)$")

PROMPTS = {
    "water_drinking": [
        "a driver drinking water",
        "a person holding a water bottle to their mouth",
    ],
    "phone_call": [
        "a driver talking on a mobile phone",
        "a person holding a phone to their ear",
    ],
    "smoking": [
        "a driver smoking a cigarette",
        "a person holding a cigarette to their mouth",
    ],
    "looking_back": [
        "a driver turning around and looking behind",
        "a driver looking over their shoulder toward the back seat",
    ],
    "looking_around": [
        "a distracted driver looking sideways away from the road",
        "a driver looking around instead of forward",
    ],
    "yawning": [
        "a tired driver yawning with an open mouth",
        "a person yawning inside a car",
    ],
    "laptop": [
        "an open laptop computer inside a car",
        "a driver using a laptop computer",
    ],
    "normal": [
        "a driver with empty hands looking forward normally",
        "a normal attentive driver inside a car",
    ],
}


@dataclass(frozen=True, slots=True)
class SemanticObservation:
    ts_ms: int
    track_id: str
    view: str
    clip_scores: dict[str, float]
    action_scores: dict[str, float]
    yaw_deg: float | None = None


@dataclass(frozen=True, slots=True)
class _CropSample:
    ts_ms: int
    track_id: str
    view: str
    yaw_deg: float | None


def run_semantic_action_selector(
    *,
    input_path: Path | str,
    app_root: Path | str,
    run_dir: Path | str | None = None,
    batch_size: int = BATCH_SIZE,
) -> list[dict[str, Any]]:
    """Return conservative, temporally confirmed semantic extra events."""

    input_path = Path(input_path)
    app_root = Path(app_root)
    raw_events = _read_jsonl(Path(run_dir) / "events.jsonl") if run_dir is not None else []
    primary_hints = load_primary_vehicle_track_hints(run_dir)
    primary_track_ids = {hint.track_id for hint in primary_hints}
    if not raw_events or not primary_track_ids:
        return []

    toy_events = select_stable_toy_events(
        raw_events,
        video_id=input_path.name,
        primary_track_ids=primary_track_ids,
    )
    action_model_path = app_root / ACTION_MODEL_PATH
    if not CLIP_MODEL_PATH.exists() or not action_model_path.exists():
        return toy_events

    evidence_rows = _read_jsonl(Path(run_dir) / "evidence.jsonl") if run_dir is not None else []
    observations = _scan_observations(
        input_path=input_path,
        raw_events=raw_events,
        evidence_rows=evidence_rows,
        primary_track_ids=primary_track_ids,
        action_model_path=action_model_path,
        batch_size=max(1, int(batch_size)),
    )
    if not observations:
        return toy_events
    return (
        toy_events
        + select_clip_action_events(observations, video_id=input_path.name)
        + select_head_action_events(
            observations,
            video_id=input_path.name,
            primary_track_ids=primary_track_ids,
        )
    )


def select_clip_action_events(
    observations: Iterable[SemanticObservation],
    *,
    video_id: str,
) -> list[dict[str, Any]]:
    """Promote only action classes with separated, confirmed CLIP episodes."""

    rows = list(observations)
    events: list[dict[str, Any]] = []
    specs = (
        ("yawning", "upper_vehicle", "driver_yawning", 0.95, 0.90, 2, 0.70, 2500, None),
        ("water_drinking", "driver_roi", "water_drinking", 0.75, 0.45, 2, 0.15, 4000, None),
        ("smoking", "driver_roi", "smoking", 0.90, 0.62, 2, 0.30, 4000, 2000),
    )
    grouped = _group_observations(rows)
    for (track_id, view), track_rows in grouped.items():
        for (
            label,
            expected_view,
            derived_label,
            strong,
            support,
            min_hits,
            weak,
            lookback_ms,
            max_backfill_ms,
        ) in specs:
            if view != expected_view:
                continue
            confirmations = _confirmed_rows(
                track_rows,
                label=label,
                strong_threshold=strong,
                support_threshold=support,
                min_support_hits=min_hits,
                support_window_ms=1500,
                min_margin=0.30,
            )
            for confirmation in _first_per_episode(confirmations, episode_gap_ms=4000):
                onset = _weak_onset(
                    track_rows,
                    label=label,
                    confirmation_ts_ms=confirmation.ts_ms,
                    threshold=weak,
                    lookback_ms=lookback_ms,
                )
                onset_ts_ms = onset.ts_ms
                if max_backfill_ms is not None:
                    onset_ts_ms = max(onset_ts_ms, confirmation.ts_ms - max_backfill_ms)
                events.extend(
                    _bridge_events(
                        video_id=video_id,
                        track_id=track_id,
                        derived_label=derived_label,
                        onset_ts_ms=onset_ts_ms,
                        confirmation_ts_ms=confirmation.ts_ms,
                        confidence=float(confirmation.clip_scores[label]),
                    )
                )

    for (track_id, view), track_rows in grouped.items():
        if view != "upper_vehicle":
            continue
        confirmations = _confirmed_rows(
            track_rows,
            label="laptop",
            strong_threshold=0.40,
            support_threshold=0.18,
            min_support_hits=2,
            support_window_ms=1500,
            min_margin=0.10,
        )
        for confirmation in _first_per_episode(confirmations, episode_gap_ms=4000):
            events.append(
                _semantic_event(
                    video_id=video_id,
                    track_id=track_id,
                    ts_ms=confirmation.ts_ms,
                    derived_labels=["cabin:laptop"],
                    confidences={"cabin:laptop": confirmation.clip_scores["laptop"]},
                )
            )
    return events


def select_head_action_events(
    observations: Iterable[SemanticObservation],
    *,
    video_id: str,
    primary_track_ids: Iterable[str],
) -> list[dict[str, Any]]:
    """Replace noisy head labels with yaw-gated semantic episode decisions."""

    rows = list(observations)
    grouped = _group_observations(rows)
    events: list[dict[str, Any]] = []
    for track_id in sorted(set(primary_track_ids)):
        upper = grouped.get((track_id, "upper_vehicle"), [])
        driver = grouped.get((track_id, "driver_roi"), [])
        for episode in _yaw_episodes(upper):
            events.append(
                _semantic_event(
                    video_id=video_id,
                    track_id=track_id,
                    ts_ms=episode[0].ts_ms,
                    derived_labels=[],
                    suppress_derived_labels=list(HEAD_SOURCE_LABELS),
                    suppression_start_ms=episode[0].ts_ms - 4000,
                    suppression_end_ms=episode[-1].ts_ms + 1200,
                )
            )
            strong_back = [row for row in episode if row.action_scores.get("looking_back", 0.0) >= 0.70]
            back_joint = any(
                row.clip_scores.get("looking_back", 0.0) >= 0.18
                and row.clip_scores.get("looking_back", 0.0)
                - row.clip_scores.get("looking_around", 0.0)
                >= 0.05
                for row in strong_back
            )
            if len(strong_back) >= 2 and back_joint:
                onset = _first_consecutive_action_pair(
                    upper,
                    label="looking_back",
                    threshold=0.30,
                    start_ms=episode[0].ts_ms - 4000,
                    end_ms=episode[-1].ts_ms,
                )
                if onset is not None:
                    events.append(
                        _semantic_event(
                            video_id=video_id,
                            track_id=track_id,
                            ts_ms=onset.ts_ms,
                            derived_labels=["semantic:looking_back"],
                            confidences={
                                "semantic:looking_back": max(
                                    row.action_scores.get("looking_back", 0.0) for row in strong_back
                                )
                            },
                        )
                    )
                continue

            around_rows = [
                row
                for row in episode
                if row.clip_scores.get("looking_around", 0.0) >= 0.10
                and row.clip_scores.get("looking_around", 0.0)
                >= 1.5 * row.clip_scores.get("looking_back", 0.0)
            ]
            water_max = max(
                (
                    row.clip_scores.get("water_drinking", 0.0)
                    for row in driver
                    if episode[0].ts_ms - 1000 <= row.ts_ms <= episode[-1].ts_ms + 1000
                ),
                default=0.0,
            )
            if around_rows and water_max < 0.55:
                selected = around_rows[0]
                events.append(
                    _semantic_event(
                        video_id=video_id,
                        track_id=track_id,
                        ts_ms=episode[0].ts_ms,
                        derived_labels=["semantic:attention_off_center"],
                        confidences={
                            "semantic:attention_off_center": selected.clip_scores["looking_around"]
                        },
                    )
                )
    return events


def select_stable_toy_events(
    raw_events: Iterable[dict[str, Any]],
    *,
    video_id: str,
    primary_track_ids: Iterable[str],
) -> list[dict[str, Any]]:
    """Require repeated cabin-toy evidence and backfill its confirmation latency."""

    rows = list(raw_events)
    track_ids = set(primary_track_ids)
    events: list[dict[str, Any]] = []
    for track_id in sorted(track_ids):
        detailed = sorted(
            [
                row
                for row in rows
                if str(row.get("track_id")) == track_id and row.get("analysis_scope") == "detailed"
            ],
            key=lambda row: int(row.get("ts_ms") or 0),
        )
        toy_rows = [row for row in detailed if TOY_SOURCE_LABEL in (row.get("derived_labels") or [])]
        for episode in _row_episodes(toy_rows, gap_ms=1500):
            first_ts = int(episode[0].get("ts_ms") or 0)
            last_ts = int(episode[-1].get("ts_ms") or 0)
            events.append(
                _semantic_event(
                    video_id=video_id,
                    track_id=track_id,
                    ts_ms=first_ts,
                    derived_labels=[],
                    suppress_derived_labels=[TOY_SOURCE_LABEL],
                    suppression_start_ms=first_ts,
                    suppression_end_ms=last_ts,
                )
            )
            if len(episode) < 3:
                continue
            if last_ts - first_ts < 320:
                continue
            track_start = int(detailed[0].get("ts_ms") or first_ts)
            onset_ts = max(track_start, first_ts - 2000)
            events.append(
                _semantic_event(
                    video_id=video_id,
                    track_id=track_id,
                    ts_ms=onset_ts,
                    derived_labels=["semantic:cabin:toy"],
                    confidences={"semantic:cabin:toy": 0.60},
                )
            )
    return events


def _scan_observations(
    *,
    input_path: Path,
    raw_events: list[dict[str, Any]],
    evidence_rows: list[dict[str, Any]],
    primary_track_ids: set[str],
    action_model_path: Path,
    batch_size: int,
) -> list[SemanticObservation]:
    import cv2
    from PIL import Image

    scorer = _BatchSemanticScorer(action_model_path)
    evidence_by_id = {str(row.get("event_id")): row for row in evidence_rows}
    detailed = [
        row
        for row in raw_events
        if row.get("analysis_scope") == "detailed" and str(row.get("track_id")) in primary_track_ids
    ]
    cap = cv2.VideoCapture(str(input_path))
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
    if fps <= 0.0:
        cap.release()
        return []
    targets: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for row in detailed:
        frame_index = max(0, int(round(int(row.get("ts_ms") or 0) * fps / 1000.0)))
        targets[frame_index].append(row)

    observations: list[SemanticObservation] = []
    images: list[Any] = []
    samples: list[_CropSample] = []

    def flush() -> None:
        if not images:
            return
        scored = scorer.score(images)
        for sample, (clip_scores, action_scores) in zip(samples, scored, strict=True):
            observations.append(
                SemanticObservation(
                    ts_ms=sample.ts_ms,
                    track_id=sample.track_id,
                    view=sample.view,
                    clip_scores=clip_scores,
                    action_scores=action_scores,
                    yaw_deg=sample.yaw_deg,
                )
            )
        images.clear()
        samples.clear()

    frame_index = -1
    try:
        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            frame_index += 1
            for row in targets.get(frame_index, []):
                evidence = evidence_by_id.get(str(row.get("event_id")), {})
                yaw_deg = _yaw_from_evidence(evidence)
                views = {
                    "driver_roi": _bbox(evidence.get("driver_roi_bbox"), frame.shape),
                    "upper_vehicle": _upper_vehicle_bbox(row.get("vehicle_bbox"), frame.shape),
                }
                for view, bbox in views.items():
                    if bbox is None:
                        continue
                    x_min, y_min, x_max, y_max = bbox
                    crop = frame[y_min:y_max, x_min:x_max]
                    if crop.size == 0:
                        continue
                    images.append(Image.fromarray(cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)))
                    samples.append(
                        _CropSample(
                            ts_ms=int(row.get("ts_ms") or 0),
                            track_id=str(row.get("track_id")),
                            view=view,
                            yaw_deg=yaw_deg,
                        )
                    )
                    if len(images) >= batch_size:
                        flush()
        flush()
    finally:
        cap.release()
    return observations


class _BatchSemanticScorer:
    def __init__(self, action_model_path: Path) -> None:
        import clip
        import torch

        from pipeline.runtime.components import DriverActionClassifierModel

        self.torch = torch
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self.action_model = DriverActionClassifierModel(
            action_model_path,
            class_aliases={
                "driver_drinking": "water_drinking",
                "driver_looking_back": "looking_back",
            },
        )
        self.clip_model, self.clip_processor = clip.load(
            str(CLIP_MODEL_PATH),
            device=str(self.device),
            jit=False,
        )
        self.clip_model.eval()
        self.labels = list(PROMPTS)
        text_features = []
        with torch.no_grad():
            for label in self.labels:
                tokens = clip.tokenize(PROMPTS[label]).to(self.device)
                features = self.clip_model.encode_text(tokens)
                features = features / features.norm(dim=-1, keepdim=True).clamp_min(1e-12)
                mean = features.mean(dim=0)
                text_features.append(mean / mean.norm().clamp_min(1e-12))
        self.text_features = torch.stack(text_features)

    def score(self, images: list[Any]) -> list[tuple[dict[str, float], dict[str, float]]]:
        torch = self.torch
        action_inputs = torch.stack([self.action_model.processor(image) for image in images]).to(self.device)
        clip_inputs = torch.stack([self.clip_processor(image) for image in images]).to(self.device)
        with torch.no_grad():
            action_values = torch.softmax(self.action_model.model(action_inputs), dim=-1).cpu().tolist()
            image_features = self.clip_model.encode_image(clip_inputs)
            image_features = image_features / image_features.norm(dim=-1, keepdim=True).clamp_min(1e-12)
            clip_values = (100.0 * image_features @ self.text_features.T).softmax(dim=-1).cpu().tolist()
        results = []
        for action_scores, clip_scores in zip(action_values, clip_values, strict=True):
            results.append(
                (
                    {label: float(clip_scores[index]) for index, label in enumerate(self.labels)},
                    {
                        self.action_model._canonical_label(label): float(action_scores[index])
                        for index, label in enumerate(self.action_model.classes)
                    },
                )
            )
        return results


def _group_observations(
    observations: Iterable[SemanticObservation],
) -> dict[tuple[str, str], list[SemanticObservation]]:
    grouped: dict[tuple[str, str], list[SemanticObservation]] = defaultdict(list)
    for observation in observations:
        grouped[(observation.track_id, observation.view)].append(observation)
    return {key: sorted(rows, key=lambda row: row.ts_ms) for key, rows in grouped.items()}


def _confirmed_rows(
    rows: list[SemanticObservation],
    *,
    label: str,
    strong_threshold: float,
    support_threshold: float,
    min_support_hits: int,
    support_window_ms: int,
    min_margin: float,
) -> list[SemanticObservation]:
    confirmed = []
    for row in rows:
        score = row.clip_scores.get(label, 0.0)
        runner_up = max((value for key, value in row.clip_scores.items() if key != label), default=0.0)
        if score < strong_threshold or score - runner_up < min_margin:
            continue
        support = sum(
            candidate.clip_scores.get(label, 0.0) >= support_threshold
            and abs(candidate.ts_ms - row.ts_ms) <= support_window_ms
            for candidate in rows
        )
        if support >= min_support_hits:
            confirmed.append(row)
    return confirmed


def _first_per_episode(
    rows: list[SemanticObservation],
    *,
    episode_gap_ms: int,
) -> list[SemanticObservation]:
    selected: list[SemanticObservation] = []
    for row in sorted(rows, key=lambda item: item.ts_ms):
        if not selected or row.ts_ms - selected[-1].ts_ms > episode_gap_ms:
            selected.append(row)
    return selected


def _weak_onset(
    rows: list[SemanticObservation],
    *,
    label: str,
    confirmation_ts_ms: int,
    threshold: float,
    lookback_ms: int,
) -> SemanticObservation:
    candidates = [
        row
        for row in rows
        if confirmation_ts_ms - lookback_ms <= row.ts_ms <= confirmation_ts_ms
        and row.clip_scores.get(label, 0.0) >= threshold
    ]
    return min(candidates, key=lambda row: row.ts_ms) if candidates else min(
        rows,
        key=lambda row: abs(row.ts_ms - confirmation_ts_ms),
    )


def _yaw_episodes(rows: list[SemanticObservation]) -> list[list[SemanticObservation]]:
    candidates = [row for row in rows if row.yaw_deg is not None and abs(row.yaw_deg) >= 60.0]
    episodes: list[list[SemanticObservation]] = []
    for row in candidates:
        sign = 1 if float(row.yaw_deg) >= 0.0 else -1
        previous_sign = 1 if episodes and float(episodes[-1][-1].yaw_deg) >= 0.0 else -1
        if (
            not episodes
            or row.ts_ms - episodes[-1][-1].ts_ms > 1200
            or sign != previous_sign
        ):
            episodes.append([row])
        else:
            episodes[-1].append(row)
    return [episode for episode in episodes if episode[-1].ts_ms - episode[0].ts_ms >= 320]


def _first_consecutive_action_pair(
    rows: list[SemanticObservation],
    *,
    label: str,
    threshold: float,
    start_ms: int,
    end_ms: int,
) -> SemanticObservation | None:
    candidates = [
        row
        for row in rows
        if start_ms <= row.ts_ms <= end_ms and row.action_scores.get(label, 0.0) >= threshold
    ]
    for first, second in zip(candidates, candidates[1:]):
        if second.ts_ms - first.ts_ms <= 500:
            return first
    return None


def _row_episodes(rows: list[dict[str, Any]], *, gap_ms: int) -> list[list[dict[str, Any]]]:
    episodes: list[list[dict[str, Any]]] = []
    for row in sorted(rows, key=lambda item: int(item.get("ts_ms") or 0)):
        ts_ms = int(row.get("ts_ms") or 0)
        if not episodes or ts_ms - int(episodes[-1][-1].get("ts_ms") or 0) > gap_ms:
            episodes.append([row])
        else:
            episodes[-1].append(row)
    return episodes


def _bridge_events(
    *,
    video_id: str,
    track_id: str,
    derived_label: str,
    onset_ts_ms: int,
    confirmation_ts_ms: int,
    confidence: float,
) -> list[dict[str, Any]]:
    return [
        _semantic_event(
            video_id=video_id,
            track_id=track_id,
            ts_ms=onset_ts_ms,
            derived_labels=[derived_label],
            confidences={derived_label: confidence},
            episode_ts_ms=confirmation_ts_ms,
        )
    ]


def _semantic_event(
    *,
    video_id: str,
    track_id: str,
    ts_ms: int,
    derived_labels: list[str],
    confidences: dict[str, float] | None = None,
    suppress_derived_labels: list[str] | None = None,
    suppression_start_ms: int | None = None,
    suppression_end_ms: int | None = None,
    episode_ts_ms: int | None = None,
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "video_or_stream_id": video_id,
        "track_id": track_id,
        "ts_ms": int(ts_ms),
        "analysis_scope": "semantic_action_summary",
        "behavior_label": "normal",
        "behavior_conf": 0.0,
        "derived_labels": list(derived_labels),
        "derived_confidences": {
            label: round(max(0.0, min(1.0, float(value))), 4)
            for label, value in (confidences or {}).items()
        },
    }
    if suppress_derived_labels:
        event["suppress_derived_labels"] = list(suppress_derived_labels)
        if suppression_start_ms is not None:
            event["suppression_start_ms"] = int(suppression_start_ms)
        if suppression_end_ms is not None:
            event["suppression_end_ms"] = int(suppression_end_ms)
    if episode_ts_ms is not None:
        event["episode_ts_ms"] = int(episode_ts_ms)
    return event


def _yaw_from_evidence(row: dict[str, Any]) -> float | None:
    for tag in row.get("explanation_tags") or []:
        match = YAW_TAG_RE.fullmatch(str(tag))
        if match is not None:
            return float(match.group(1))
    return None


def _bbox(value: Any, shape: tuple[int, ...]) -> tuple[int, int, int, int] | None:
    if not isinstance(value, dict):
        return None
    height, width = shape[:2]
    x_min = max(0, min(width - 1, int(value.get("x_min", 0))))
    y_min = max(0, min(height - 1, int(value.get("y_min", 0))))
    x_max = max(x_min + 1, min(width, int(value.get("x_max", 0))))
    y_max = max(y_min + 1, min(height, int(value.get("y_max", 0))))
    return x_min, y_min, x_max, y_max


def _upper_vehicle_bbox(value: Any, shape: tuple[int, ...]) -> tuple[int, int, int, int] | None:
    bbox = _bbox(value, shape)
    if bbox is None:
        return None
    x_min, y_min, x_max, y_max = bbox
    width = x_max - x_min
    height = y_max - y_min
    return (
        x_min + round(width * 0.04),
        y_min + round(height * 0.04),
        x_max - round(width * 0.04),
        y_min + round(height * 0.72),
    )


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [
        value
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and isinstance((value := json.loads(line)), dict)
    ]
