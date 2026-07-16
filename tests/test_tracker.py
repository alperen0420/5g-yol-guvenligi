from __future__ import annotations

import numpy as np

from pipeline.runtime.components import DetectionResult
from pipeline.runtime.tracker import ByteTrackAdapter, TrackManager, TrackStateSelector
from pipeline.schemas import BoundingBox


def _detection(x_center: int, width: int = 160, confidence: float = 0.9, vehicle_label: str | None = None) -> DetectionResult:
    half_width = width // 2
    return DetectionResult(
        vehicle_bbox=BoundingBox(
            x_min=max(0, x_center - half_width),
            y_min=100,
            x_max=x_center + half_width,
            y_max=260,
        ),
        vehicle_conf=confidence,
        vehicle_label=vehicle_label,
    )


def _track_row(track_id: int, x_center: int, width: int = 160, confidence: float = 0.9) -> list[float]:
    half_width = width // 2
    return [
        float(max(0, x_center - half_width)),
        100.0,
        float(x_center + half_width),
        260.0,
        float(track_id),
        confidence,
    ]


def test_bytetrack_adapter_smoke_update() -> None:
    adapter = ByteTrackAdapter(
        track_high_thresh=0.5,
        track_low_thresh=0.1,
        new_track_thresh=0.6,
        match_thresh=0.8,
        track_buffer=30,
    )
    tracks = adapter.update([_detection(220), _detection(480)], (720, 1280, 3))
    assert tracks.ndim == 2
    assert tracks.shape[1] >= 6


def test_track_state_selector_marks_moving_and_stationary_tracks() -> None:
    selector = TrackStateSelector()
    selection = None
    for center_x in [140, 185, 240, 300, 360, 420]:
        rows = np.array(
            [
                _track_row(1, center_x, confidence=0.92),
                _track_row(2, 720, width=140, confidence=0.88),
            ],
            dtype=np.float32,
        )
        selection = selector.update(rows, (720, 1280, 3))
    assert selection is not None
    assert any(track.track_id == "1" for track in selection.active_tracks)
    assert any(track.track_id == "2" for track in selection.inactive_tracks)


def test_track_state_selector_promotes_vehicle_on_velocity() -> None:
    selector = TrackStateSelector(activation_displacement_px=12, activation_velocity_px=5)
    selection = selector.update(np.array([_track_row(1, 180)], dtype=np.float32), (720, 1280, 3))
    assert not selection.active_tracks
    selection = selector.update(np.array([_track_row(1, 192)], dtype=np.float32), (720, 1280, 3))
    assert any(track.track_id == "1" for track in selection.active_tracks)


def test_track_state_selector_preserves_vehicle_label() -> None:
    selector = TrackStateSelector(activation_displacement_px=12, activation_velocity_px=5)
    rows = np.array([_track_row(1, 180)], dtype=np.float32)
    selection = selector.update(rows, (720, 1280, 3), track_vehicle_labels={"1": "truck"})
    assert selection.visible_tracks[0].vehicle_label == "truck"


def test_track_manager_label_matching_clips_out_of_frame_tracks() -> None:
    rows = np.array([[-4.0, 100.0, 160.0, 260.0, 1.0, 0.90]], dtype=np.float32)
    labels = TrackManager._match_vehicle_labels(rows, [_detection(80, vehicle_label="car")], (720, 1280, 3))
    assert labels == {"1": "car"}


def test_track_state_selector_reacquires_after_lost_ttl() -> None:
    selector = TrackStateSelector(lost_ttl_frames=4)
    selection = selector.update(np.array([_track_row(1, 180)], dtype=np.float32), (720, 1280, 3))
    assert not selection.active_tracks
    selection = selector.update(np.array([_track_row(1, 240)], dtype=np.float32), (720, 1280, 3))
    assert any(track.track_id == "1" for track in selection.active_tracks)

    for _ in range(4):
        selection = selector.update(np.empty((0, 6), dtype=np.float32), (720, 1280, 3))
        assert not selection.visible_tracks

    selection = selector.update(np.array([_track_row(2, 520)], dtype=np.float32), (720, 1280, 3))
    assert not selection.active_tracks
    selection = selector.update(np.array([_track_row(2, 580)], dtype=np.float32), (720, 1280, 3))
    assert any(track.track_id == "2" for track in selection.active_tracks)
