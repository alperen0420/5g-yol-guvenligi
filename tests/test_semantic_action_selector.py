from __future__ import annotations

from pathlib import Path

from pipeline.delivery.semantic_action_selector import (
    SemanticObservation,
    load_semantic_selector_settings,
    semantic_selector_settings,
    select_clip_action_events,
    select_head_action_events,
    select_stable_toy_events,
)


def test_runtime_config_exposes_semantic_selector_settings() -> None:
    config_path = Path(__file__).parents[1] / "configs" / "runtime.yaml"

    settings = load_semantic_selector_settings(config_path)

    assert settings.enabled is True
    assert settings.batch_size == 64
    assert settings.thresholds["smoking_strong"] == 0.90
    assert settings.min_hits["toy"] == 3


def _observation(
    ts_ms: int,
    track_id: str,
    view: str,
    *,
    clip: dict[str, float] | None = None,
    action: dict[str, float] | None = None,
    yaw_deg: float | None = None,
) -> SemanticObservation:
    clip_scores = {
        "water_drinking": 0.01,
        "phone_call": 0.01,
        "smoking": 0.01,
        "looking_back": 0.01,
        "looking_around": 0.01,
        "yawning": 0.01,
        "laptop": 0.01,
        "normal": 0.92,
    }
    clip_scores.update(clip or {})
    return SemanticObservation(
        ts_ms=ts_ms,
        track_id=track_id,
        view=view,
        clip_scores=clip_scores,
        action_scores={"water_drinking": 0.0, "looking_back": 0.0, "normal": 1.0} | (action or {}),
        yaw_deg=yaw_deg,
    )


def test_clip_action_selector_requires_support_and_bridges_back_to_weak_onset() -> None:
    observations = [
        _observation(1000, "2", "upper_vehicle", clip={"yawning": 0.72, "normal": 0.10}),
        _observation(2000, "2", "upper_vehicle", clip={"yawning": 0.91, "normal": 0.04}),
        _observation(2160, "2", "upper_vehicle", clip={"yawning": 0.92, "normal": 0.03}),
        _observation(3000, "2", "upper_vehicle", clip={"yawning": 0.97, "normal": 0.01}),
        # A single high smoke score has no temporal support and must fail closed.
        _observation(5000, "3", "driver_roi", clip={"smoking": 0.96, "normal": 0.01}),
    ]

    events = select_clip_action_events(observations, video_id="video.mp4")

    assert [event["ts_ms"] for event in events] == [1000]
    assert events[0]["episode_ts_ms"] == 3000
    assert all(event["derived_labels"] == ["driver_yawning"] for event in events)


def test_clip_action_selector_promotes_separated_water_smoke_and_laptop_episodes() -> None:
    observations = [
        _observation(1000, "6", "driver_roi", clip={"water_drinking": 0.18, "normal": 0.20}),
        _observation(2500, "6", "driver_roi", clip={"water_drinking": 0.46, "normal": 0.20}),
        _observation(3000, "6", "driver_roi", clip={"water_drinking": 0.90, "normal": 0.02}),
        _observation(3500, "6", "driver_roi", clip={"water_drinking": 0.47, "normal": 0.20}),
        _observation(6000, "8", "driver_roi", clip={"smoking": 0.31, "normal": 0.25}),
        _observation(7200, "8", "driver_roi", clip={"smoking": 0.64, "normal": 0.10}),
        _observation(7500, "8", "driver_roi", clip={"smoking": 0.95, "normal": 0.01}),
        _observation(8000, "8", "driver_roi", clip={"smoking": 0.70, "normal": 0.08}),
        _observation(10000, "12", "upper_vehicle", clip={"laptop": 0.20, "normal": 0.30}),
        _observation(10500, "12", "upper_vehicle", clip={"laptop": 0.44, "normal": 0.16}),
    ]

    events = select_clip_action_events(observations, video_id="video.mp4")
    first_by_label = {}
    for event in events:
        for label in event["derived_labels"]:
            first_by_label.setdefault(label, event["ts_ms"])

    assert first_by_label == {
        "water_drinking": 1000,
        "smoking": 6000,
        "cabin:laptop": 10500,
    }


def test_clip_action_thresholds_can_be_overridden_without_code_changes() -> None:
    observations = [
        _observation(1000, "6", "driver_roi", clip={"water_drinking": 0.50, "normal": 0.20}),
        _observation(1500, "6", "driver_roi", clip={"water_drinking": 0.80, "normal": 0.02}),
    ]
    settings = semantic_selector_settings(
        {"thresholds": {"water_drinking_strong": 0.90}}
    )

    events = select_clip_action_events(
        observations,
        video_id="video.mp4",
        settings=settings,
    )

    assert events == []


def test_head_selector_replaces_raw_family_with_yaw_gated_semantic_labels() -> None:
    observations = [
        _observation(1000, "back-turn", "upper_vehicle", action={"looking_back": 0.39}),
        _observation(1160, "back-turn", "upper_vehicle", action={"looking_back": 0.36}),
        _observation(
            4200,
            "back-turn",
            "upper_vehicle",
            clip={"looking_back": 0.22, "looking_around": 0.08, "normal": 0.20},
            action={"looking_back": 0.72},
            yaw_deg=66.0,
        ),
        _observation(
            4360,
            "back-turn",
            "upper_vehicle",
            clip={"looking_back": 0.20, "looking_around": 0.08, "normal": 0.20},
            action={"looking_back": 0.74},
            yaw_deg=66.0,
        ),
        _observation(4520, "back-turn", "upper_vehicle", action={"looking_back": 0.40}, yaw_deg=66.0),
        _observation(
            8000,
            "side-look",
            "upper_vehicle",
            clip={"looking_back": 0.04, "looking_around": 0.15, "normal": 0.30},
            action={"looking_back": 0.40},
            yaw_deg=70.0,
        ),
        _observation(
            8160,
            "side-look",
            "upper_vehicle",
            clip={"looking_back": 0.05, "looking_around": 0.14, "normal": 0.30},
            action={"looking_back": 0.42},
            yaw_deg=70.0,
        ),
        _observation(
            8320,
            "side-look",
            "upper_vehicle",
            clip={"looking_back": 0.05, "looking_around": 0.13, "normal": 0.30},
            action={"looking_back": 0.44},
            yaw_deg=70.0,
        ),
        _observation(8160, "side-look", "driver_roi", clip={"water_drinking": 0.10, "normal": 0.40}),
    ]

    events = select_head_action_events(
        observations,
        video_id="video.mp4",
        primary_track_ids={"quiet", "back-turn", "side-look"},
    )

    suppression_rows = [event for event in events if event.get("suppress_derived_labels")]
    selected = sorted(
        [event for event in events if event["derived_labels"]],
        key=lambda event: event["ts_ms"],
    )
    assert {event["track_id"] for event in suppression_rows} == {"back-turn", "side-look"}
    assert all("suppression_start_ms" in event and "suppression_end_ms" in event for event in suppression_rows)
    assert [(event["ts_ms"], event["derived_labels"]) for event in selected] == [
        (1000, ["semantic:looking_back"]),
        (8000, ["semantic:attention_off_center"]),
    ]


def test_stable_toy_selector_suppresses_single_hits_and_uses_first_evidence_time() -> None:
    rows = [
        {"track_id": "single", "ts_ms": 1000, "analysis_scope": "detailed", "derived_labels": []},
        {"track_id": "single", "ts_ms": 4200, "analysis_scope": "detailed", "derived_labels": ["cabin:toy"]},
        {"track_id": "stable", "ts_ms": 1000, "analysis_scope": "detailed", "derived_labels": []},
        {"track_id": "stable", "ts_ms": 4680, "analysis_scope": "detailed", "derived_labels": ["cabin:toy"]},
        {"track_id": "stable", "ts_ms": 4840, "analysis_scope": "detailed", "derived_labels": ["cabin:toy"]},
        {"track_id": "stable", "ts_ms": 5000, "analysis_scope": "detailed", "derived_labels": ["cabin:toy"]},
    ]

    events = select_stable_toy_events(
        rows,
        video_id="video.mp4",
        primary_track_ids={"single", "stable"},
    )

    selected = [event for event in events if event["derived_labels"]]
    assert [(event["track_id"], event["ts_ms"], event["derived_labels"]) for event in selected] == [
        ("stable", 4680, ["semantic:cabin:toy"])
    ]
    assert sum(bool(event.get("suppress_derived_labels")) for event in events) == 2
