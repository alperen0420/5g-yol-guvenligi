from pipeline.runtime.components import MediaPipeFaceFatigueModel
from pipeline.runtime.fatigue import GREEN, RED, YELLOW, build_fatigue_state, update_fatigue_metrics


class _FakeLandmarker:
    def __init__(self) -> None:
        self.close_calls = 0

    def close(self) -> None:
        self.close_calls += 1


def test_mediapipe_fatigue_model_close_is_idempotent() -> None:
    model = MediaPipeFaceFatigueModel.__new__(MediaPipeFaceFatigueModel)
    landmarker = _FakeLandmarker()
    model.landmarker = landmarker

    model.close()
    model.close()

    assert landmarker.close_calls == 1
    assert model.landmarker is None


def test_eye_closed_mean_and_perclos_window() -> None:
    state = build_fatigue_state(3)
    first = update_fatigue_metrics(
        state,
        face_present=True,
        eye_closed_left=0.8,
        eye_closed_right=0.6,
        eye_closed_threshold=0.55,
        frame_step_ms=100,
        yellow_perclos_threshold=0.2,
        red_perclos_threshold=0.35,
        yellow_closure_ms=400,
        red_closure_ms=800,
    )
    assert round(first.eye_closed_mean, 2) == 0.70
    assert first.perclos_5s == 1.0
    second = update_fatigue_metrics(
        state,
        face_present=True,
        eye_closed_left=0.1,
        eye_closed_right=0.2,
        eye_closed_threshold=0.55,
        frame_step_ms=100,
        yellow_perclos_threshold=0.2,
        red_perclos_threshold=0.35,
        yellow_closure_ms=400,
        red_closure_ms=800,
    )
    assert round(second.perclos_5s, 2) == 0.50


def test_perclos_severity_waits_for_minimum_valid_samples() -> None:
    state = build_fatigue_state(10)
    metrics = None
    for _ in range(3):
        metrics = update_fatigue_metrics(
            state,
            face_present=True,
            eye_closed_left=0.9,
            eye_closed_right=0.9,
            eye_closed_threshold=0.55,
            frame_step_ms=100,
            yellow_perclos_threshold=0.2,
            red_perclos_threshold=0.35,
            yellow_closure_ms=600,
            red_closure_ms=800,
            min_perclos_samples=4,
        )
    assert metrics is not None
    assert metrics.perclos_5s == 1.0
    assert metrics.long_eye_closure_ms == 300
    assert metrics.severity == GREEN


def test_long_eye_closure_can_trigger_before_perclos_sample_gate() -> None:
    state = build_fatigue_state(10)
    metrics = None
    for _ in range(4):
        metrics = update_fatigue_metrics(
            state,
            face_present=True,
            eye_closed_left=0.9,
            eye_closed_right=0.9,
            eye_closed_threshold=0.55,
            frame_step_ms=100,
            yellow_perclos_threshold=0.2,
            red_perclos_threshold=0.35,
            yellow_closure_ms=400,
            red_closure_ms=800,
            min_perclos_samples=99,
        )
    assert metrics is not None
    assert metrics.perclos_5s == 1.0
    assert metrics.long_eye_closure_ms == 400
    assert metrics.severity == YELLOW


def test_long_eye_closure_ms_streak_accumulates() -> None:
    state = build_fatigue_state(10)
    for _ in range(4):
        metrics = update_fatigue_metrics(
            state,
            face_present=True,
            eye_closed_left=0.9,
            eye_closed_right=0.9,
            eye_closed_threshold=0.55,
            frame_step_ms=100,
            yellow_perclos_threshold=0.2,
            red_perclos_threshold=1.1,
            yellow_closure_ms=400,
            red_closure_ms=800,
        )
    assert metrics.long_eye_closure_ms == 400
    assert metrics.severity == YELLOW


def test_face_missing_resets_state() -> None:
    state = build_fatigue_state(10)
    update_fatigue_metrics(
        state,
        face_present=True,
        eye_closed_left=0.9,
        eye_closed_right=0.9,
        eye_closed_threshold=0.55,
        frame_step_ms=100,
        yellow_perclos_threshold=0.2,
        red_perclos_threshold=0.35,
        yellow_closure_ms=400,
        red_closure_ms=800,
    )
    metrics = update_fatigue_metrics(
        state,
        face_present=False,
        eye_closed_left=0.0,
        eye_closed_right=0.0,
        eye_closed_threshold=0.55,
        frame_step_ms=100,
        yellow_perclos_threshold=0.2,
        red_perclos_threshold=0.35,
        yellow_closure_ms=400,
        red_closure_ms=800,
    )
    assert metrics.face_present is False
    assert metrics.perclos_5s == 0.0
    assert metrics.long_eye_closure_ms == 0
    assert metrics.severity == GREEN


def test_severity_mapping_reaches_red() -> None:
    state = build_fatigue_state(10)
    metrics = None
    for _ in range(8):
        metrics = update_fatigue_metrics(
            state,
            face_present=True,
            eye_closed_left=0.9,
            eye_closed_right=0.9,
            eye_closed_threshold=0.55,
            frame_step_ms=100,
            yellow_perclos_threshold=0.2,
            red_perclos_threshold=0.35,
            yellow_closure_ms=400,
            red_closure_ms=800,
        )
    assert metrics is not None
    assert metrics.severity == RED
