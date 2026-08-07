from pipeline.runtime.components import FaceOrientationResult
from pipeline.runtime.face_orientation import FRONT, LEFT, NO_FACE, RIGHT, aggregate_interval_label, classify_face_orientation, median_orientation


def test_classify_face_orientation_uses_yaw_threshold() -> None:
    assert classify_face_orientation(None, yaw_front_threshold_deg=20.0) == NO_FACE
    assert classify_face_orientation(FaceOrientationResult(pitch=0.0, yaw=5.0, roll=0.0), yaw_front_threshold_deg=20.0) == FRONT
    assert classify_face_orientation(FaceOrientationResult(pitch=0.0, yaw=24.0, roll=0.0), yaw_front_threshold_deg=20.0) == RIGHT
    assert classify_face_orientation(FaceOrientationResult(pitch=0.0, yaw=-28.0, roll=0.0), yaw_front_threshold_deg=20.0) == LEFT


def test_classify_face_orientation_supports_right_side_tolerance() -> None:
    orientation = FaceOrientationResult(pitch=0.0, yaw=34.0, roll=0.0)
    assert classify_face_orientation(
        orientation,
        yaw_front_threshold_deg=30.0,
        yaw_right_extra_threshold_deg=8.0,
    ) == FRONT
    assert classify_face_orientation(
        orientation,
        yaw_front_threshold_deg=30.0,
        yaw_center_bias_deg=5.0,
    ) == FRONT


def test_aggregate_interval_label_prefers_non_missing_majority() -> None:
    assert aggregate_interval_label([]) == NO_FACE
    assert aggregate_interval_label([NO_FACE, NO_FACE]) == NO_FACE
    assert aggregate_interval_label([NO_FACE, LEFT, LEFT]) == LEFT
    assert aggregate_interval_label([RIGHT, FRONT, RIGHT]) == RIGHT


def test_median_orientation_reduces_single_frame_jitter() -> None:
    smoothed = median_orientation(
        [
            FaceOrientationResult(pitch=0.0, yaw=8.0, roll=0.0),
            FaceOrientationResult(pitch=0.0, yaw=42.0, roll=0.0),
            FaceOrientationResult(pitch=0.0, yaw=10.0, roll=0.0),
        ]
    )
    assert smoothed is not None
    assert smoothed.yaw == 10.0
