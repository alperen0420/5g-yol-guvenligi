from __future__ import annotations

from collections import Counter
from pathlib import Path

import cv2
import numpy as np

from pipeline.runtime.components import (
    BehaviorResult,
    DriverActionClassificationResult,
    FaceAnchorResult,
    FaceFatigueResult,
    FaceOrientationResult,
    ObjectDetectionResult,
    OCRResult,
    PosePerson,
    VehicleBodyTypeClassifier,
    VehicleBodyTypeResult,
    WeatherClassificationResult,
)
from pipeline.runtime.fatigue import FatigueFrameMetrics, YELLOW, build_fatigue_state, update_fatigue_metrics
from pipeline.runtime.motion_weaving import MotionWeavingResult
import pipeline.runtime.offline_runner as offline_runner
from pipeline.runtime.offline_runner import KinematicMetrics, OfflinePipeline, RuntimeModelCache, run_live_replay_pipeline, run_offline_pipeline, write_annotated_video
from pipeline.runtime.qod import QodScorer
from pipeline.runtime.tracker import Track
from pipeline.schemas import BoundingBox


class FakeVehicleDetector:
    def __init__(self, mode: str) -> None:
        self.index = 0
        self.mode = mode

    def predict(self, frame):  # noqa: ANN001
        height, width = frame.shape[:2]
        if self.mode == "unsafe_weaving":
            centers = [0.22, 0.48, 0.20, 0.52, 0.18, 0.50, 0.22, 0.49, 0.20, 0.51]
            center_x = centers[min(self.index, len(centers) - 1)] * width
        elif self.mode == "stationary":
            center_x = width * 0.75
        else:
            center_x = width * min(0.75, 0.20 + (0.07 * self.index))
        self.index += 1
        vehicle_bbox = BoundingBox(
            x_min=max(0, int(center_x - 80)),
            y_min=100,
            x_max=min(width - 1, int(center_x + 80)),
            y_max=260,
        )
        from pipeline.runtime.components import DetectionResult

        return [DetectionResult(vehicle_bbox=vehicle_bbox, vehicle_conf=0.9, vehicle_label="car")]


class FakeMovingAndParkedVehicleDetector:
    def __init__(self) -> None:
        self.index = 0

    def predict(self, frame):  # noqa: ANN001
        height, width = frame.shape[:2]
        moving_center_x = width * min(0.72, 0.18 + (0.07 * self.index))
        moving_bbox = BoundingBox(
            x_min=max(0, int(moving_center_x - 90)),
            y_min=90,
            x_max=min(width - 1, int(moving_center_x + 90)),
            y_max=270,
        )
        parked_bbox = BoundingBox(
            x_min=max(0, int(width * 0.76) - 70),
            y_min=105,
            x_max=min(width - 1, int(width * 0.76) + 70),
            y_max=235,
        )
        self.index += 1
        from pipeline.runtime.components import DetectionResult

        return [
            DetectionResult(vehicle_bbox=moving_bbox, vehicle_conf=0.92, vehicle_label="car"),
            DetectionResult(vehicle_bbox=parked_bbox, vehicle_conf=0.88, vehicle_label="car"),
        ]


class FakeTwoMovingVehicleDetector:
    def __init__(self) -> None:
        self.index = 0

    def predict(self, frame):  # noqa: ANN001
        height, width = frame.shape[:2]
        first_center_x = width * min(0.70, 0.18 + (0.06 * self.index))
        second_center_x = width * min(0.86, 0.52 + (0.04 * self.index))
        self.index += 1
        from pipeline.runtime.components import DetectionResult

        return [
            DetectionResult(
                vehicle_bbox=BoundingBox(
                    x_min=max(0, int(first_center_x - 90)),
                    y_min=90,
                    x_max=min(width - 1, int(first_center_x + 90)),
                    y_max=270,
                ),
                vehicle_conf=0.92,
                vehicle_label="car",
            ),
            DetectionResult(
                vehicle_bbox=BoundingBox(
                    x_min=max(0, int(second_center_x - 80)),
                    y_min=105,
                    x_max=min(width - 1, int(second_center_x + 80)),
                    y_max=255,
                ),
                vehicle_conf=0.90,
                vehicle_label="motorcycle",
            ),
        ]


class FakeMotorcycleDetector(FakeVehicleDetector):
    def predict(self, frame):  # noqa: ANN001
        detections = super().predict(frame)
        for detection in detections:
            detection.vehicle_label = "motorcycle"
        return detections


class FakePlateDetector:
    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled

    def predict_vehicle(self, _frame, vehicle_bbox):  # noqa: ANN001
        if not self.enabled:
            return None
        return ObjectDetectionResult(
            label="license_plate",
            confidence=0.72,
            bbox=BoundingBox(
                x_min=vehicle_bbox.x_min + 20,
                y_min=vehicle_bbox.y_min + 110,
                x_max=vehicle_bbox.x_min + 85,
                y_max=vehicle_bbox.y_min + 138,
            ),
        )


class FakeFaceAnchorModel:
    def __init__(self, pattern: list[bool] | None = None) -> None:
        self.pattern = pattern or [True]
        self.index = 0

    def detect_roi(self, _frame, roi_bbox):  # noqa: ANN001
        use_face = self.pattern[min(self.index, len(self.pattern) - 1)]
        self.index += 1
        if not use_face or roi_bbox is None:
            return []
        width = roi_bbox.x_max - roi_bbox.x_min
        return [
            FaceAnchorResult(
                bbox=BoundingBox(
                    x_min=roi_bbox.x_min + int(width * 0.62),
                    y_min=roi_bbox.y_min + 12,
                    x_max=min(roi_bbox.x_max, roi_bbox.x_min + int(width * 0.82)),
                    y_max=min(roi_bbox.y_max, roi_bbox.y_min + 52),
                ),
                confidence=0.9,
            )
        ]


class FakeRightmostFaceAnchorModel:
    def detect_roi(self, _frame, roi_bbox):  # noqa: ANN001
        if roi_bbox is None:
            return []
        width = roi_bbox.x_max - roi_bbox.x_min
        return [
            FaceAnchorResult(
                bbox=BoundingBox(
                    x_min=roi_bbox.x_min + int(width * 0.10),
                    y_min=roi_bbox.y_min + 12,
                    x_max=roi_bbox.x_min + int(width * 0.28),
                    y_max=roi_bbox.y_min + 52,
                ),
                confidence=0.82,
            ),
            FaceAnchorResult(
                bbox=BoundingBox(
                    x_min=roi_bbox.x_min + int(width * 0.62),
                    y_min=roi_bbox.y_min + 10,
                    x_max=roi_bbox.x_min + int(width * 0.80),
                    y_max=roi_bbox.y_min + 56,
                ),
                confidence=0.88,
            ),
        ]


class FakeLowFaceAnchorModel:
    def detect_roi(self, _frame, roi_bbox):  # noqa: ANN001
        if roi_bbox is None:
            return []
        return [
            FaceAnchorResult(
                bbox=BoundingBox(
                    x_min=roi_bbox.x_min + 12,
                    y_min=roi_bbox.y_max + 18,
                    x_max=min(roi_bbox.x_max, roi_bbox.x_min + 42),
                    y_max=roi_bbox.y_max + 62,
                ),
                confidence=0.9,
            )
        ]


class FakeLeftFaceAnchorModel:
    def detect_roi(self, _frame, roi_bbox):  # noqa: ANN001
        if roi_bbox is None:
            return []
        width = roi_bbox.x_max - roi_bbox.x_min
        return [
            FaceAnchorResult(
                bbox=BoundingBox(
                    x_min=roi_bbox.x_min + int(width * 0.12),
                    y_min=roi_bbox.y_min + 12,
                    x_max=roi_bbox.x_min + int(width * 0.28),
                    y_max=roi_bbox.y_min + 52,
                ),
                confidence=0.9,
            )
        ]


class FakeRecordingFaceAnchorModel:
    def __init__(self) -> None:
        self.last_roi_bbox = None

    def detect_roi(self, _frame, roi_bbox):  # noqa: ANN001
        self.last_roi_bbox = roi_bbox
        if roi_bbox is None:
            return []
        width = roi_bbox.x_max - roi_bbox.x_min
        return [
            FaceAnchorResult(
                bbox=BoundingBox(
                    x_min=roi_bbox.x_min + int(width * 0.62),
                    y_min=roi_bbox.y_min + 8,
                    x_max=roi_bbox.x_min + int(width * 0.80),
                    y_max=min(roi_bbox.y_max, roi_bbox.y_min + 48),
                ),
                confidence=0.9,
            )
        ]


class FakeJumpingFaceAnchorModel:
    def __init__(self) -> None:
        self.index = 0

    def detect_roi(self, _frame, roi_bbox):  # noqa: ANN001
        if roi_bbox is None:
            return []
        width = roi_bbox.x_max - roi_bbox.x_min
        if self.index == 0:
            boxes = [
                BoundingBox(
                    x_min=roi_bbox.x_min + int(width * 0.62),
                    y_min=roi_bbox.y_min + 12,
                    x_max=roi_bbox.x_min + int(width * 0.80),
                    y_max=roi_bbox.y_min + 52,
                )
            ]
        else:
            boxes = [
                BoundingBox(
                    x_min=roi_bbox.x_min + int(width * 0.08),
                    y_min=roi_bbox.y_min + 10,
                    x_max=roi_bbox.x_min + int(width * 0.24),
                    y_max=roi_bbox.y_min + 50,
                )
            ]
        self.index += 1
        return [FaceAnchorResult(bbox=bbox, confidence=0.9) for bbox in boxes]


class FakeFadingFaceAnchorModel:
    """First call: confident face; later calls: same face at low confidence."""

    def __init__(self) -> None:
        self.index = 0

    def detect_roi(self, _frame, roi_bbox):  # noqa: ANN001
        if roi_bbox is None:
            return []
        width = roi_bbox.x_max - roi_bbox.x_min
        confidence = 0.9 if self.index == 0 else 0.30
        self.index += 1
        return [
            FaceAnchorResult(
                bbox=BoundingBox(
                    x_min=roi_bbox.x_min + int(width * 0.62),
                    y_min=roi_bbox.y_min + 12,
                    x_max=min(roi_bbox.x_max, roi_bbox.x_min + int(width * 0.82)),
                    y_max=min(roi_bbox.y_max, roi_bbox.y_min + 52),
                ),
                confidence=confidence,
            )
        ]


class FakeExitContinuityFaceAnchorModel:
    """First call: face right of center; second call: face shifted left (exit)."""

    def __init__(self) -> None:
        self.index = 0

    def detect_roi(self, _frame, roi_bbox):  # noqa: ANN001
        if roi_bbox is None:
            return []
        boxes = [
            BoundingBox(x_min=502, y_min=105, x_max=539, y_max=145),
            BoundingBox(x_min=470, y_min=105, x_max=505, y_max=145),
        ]
        bbox = boxes[min(self.index, 1)]
        self.index += 1
        return [FaceAnchorResult(bbox=bbox, confidence=0.9)]


def _pose_keypoints(*, wrist_xy, ear_xy=(205.0, 100.0), ear2_xy=(170.0, 100.0)):
    """Build COCO-17 keypoints with right ear/wrist set, others low confidence."""
    kp = np.zeros((17, 3), dtype=float)
    kp[3] = [ear2_xy[0], ear2_xy[1], 0.9]   # left ear
    kp[4] = [ear_xy[0], ear_xy[1], 0.9]     # right ear
    kp[10] = [wrist_xy[0], wrist_xy[1], 0.9]  # right wrist
    return kp


class FakePoseHandToEar:
    """Right wrist next to the right ear -> a calling gesture."""

    def predict_roi(self, _frame, roi_bbox):  # noqa: ANN001
        if roi_bbox is None:
            return []
        kp = _pose_keypoints(wrist_xy=(208.0, 112.0))
        box = BoundingBox(x_min=150, y_min=80, x_max=240, y_max=300)
        return [PosePerson(keypoints=kp, box=box, confidence=0.9)]


class FakePoseHandDown:
    """Right wrist far below the ear (lap) -> not a calling gesture."""

    def predict_roi(self, _frame, roi_bbox):  # noqa: ANN001
        if roi_bbox is None:
            return []
        kp = _pose_keypoints(wrist_xy=(205.0, 260.0))
        box = BoundingBox(x_min=150, y_min=80, x_max=240, y_max=300)
        return [PosePerson(keypoints=kp, box=box, confidence=0.9)]


class FakeLowThreshCigDetector:
    """Returns a cigarette box at a fixed confidence inside any ROI."""

    def __init__(self, confidence: float = 0.5) -> None:
        self.confidence = confidence

    def predict_roi(self, _frame, roi_bbox):  # noqa: ANN001
        if roi_bbox is None:
            return []
        return [
            ObjectDetectionResult(
                label="cigarette",
                confidence=self.confidence,
                bbox=BoundingBox(
                    x_min=roi_bbox.x_min,
                    y_min=roi_bbox.y_min,
                    x_max=min(roi_bbox.x_max, roi_bbox.x_min + 6),
                    y_max=min(roi_bbox.y_max, roi_bbox.y_min + 6),
                ),
            )
        ]


def _pose_person_with_nose():
    kp = np.zeros((17, 3), dtype=float)
    kp[3] = [170.0, 100.0, 0.9]   # left ear
    kp[4] = [205.0, 100.0, 0.9]   # right ear
    kp[0] = [188.0, 108.0, 0.9]   # nose
    return PosePerson(keypoints=kp, box=BoundingBox(x_min=150, y_min=80, x_max=240, y_max=300), confidence=0.9)


def test_smoking_pose_mouth_detects_and_accumulates() -> None:
    pipeline = _build_pipeline(
        pose_estimator=FakePoseHandToEar(),
        pose_cig_detector=FakeLowThreshCigDetector(0.5),
        pose_smoking_settings={"cig_threshold": 0.25, "required_hits": 2, "window_frames": 5},
    )
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    driver = _pose_person_with_nose()
    assert pipeline._smoking_gesture_from_driver(driver, frame) is True
    assert pipeline._update_smoking_pose_evidence("1", True) is False
    assert pipeline._update_smoking_pose_evidence("1", True) is True


def test_smoking_pose_below_threshold_no_hit() -> None:
    pipeline = _build_pipeline(
        pose_estimator=FakePoseHandToEar(),
        pose_cig_detector=FakeLowThreshCigDetector(0.18),
        pose_smoking_settings={"cig_threshold": 0.25, "required_hits": 2, "window_frames": 5},
    )
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    assert pipeline._smoking_gesture_from_driver(_pose_person_with_nose(), frame) is False


def test_smoking_pose_disabled_without_detector() -> None:
    pipeline = _build_pipeline()
    assert pipeline.pose_smoking_enabled is False
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    assert pipeline._smoking_gesture_from_driver(_pose_person_with_nose(), frame) is False


class FakeEdgeExitVehicleDetector:
    def __init__(self) -> None:
        self.index = 0

    def predict(self, frame):  # noqa: ANN001
        height, width = frame.shape[:2]
        centers = [width * 0.82, width * 0.90, width * 0.96, width * 0.98, width * 0.99]
        center_x = centers[min(self.index, len(centers) - 1)]
        self.index += 1
        vehicle_bbox = BoundingBox(
            x_min=max(0, int(center_x - 80)),
            y_min=100,
            x_max=min(width - 1, int(center_x + 80)),
            y_max=260,
        )
        from pipeline.runtime.components import DetectionResult

        return [DetectionResult(vehicle_bbox=vehicle_bbox, vehicle_conf=0.9, vehicle_label="car")]


class FakePhoneDetector:
    def __init__(self, mode: str = "none") -> None:
        self.mode = mode
        self.index = 0

    def predict_roi(self, _frame, roi_bbox):  # noqa: ANN001
        self.index += 1
        if roi_bbox is None or self.mode == "none":
            return []
        if self.mode == "intermittent" and self.index % 2 == 0:
            return []
        return [
            ObjectDetectionResult(
                label="cell phone",
                confidence=0.5,
                bbox=BoundingBox(
                    x_min=roi_bbox.x_min + 10,
                    y_min=roi_bbox.y_min + 20,
                    x_max=min(roi_bbox.x_max, roi_bbox.x_min + 24),
                    y_max=min(roi_bbox.y_max, roi_bbox.y_min + 46),
                ),
            )
        ]


class FakeSmokingDetector:
    def __init__(self, mode: str = "none") -> None:
        self.mode = mode
        self.index = 0

    def predict_roi(self, _frame, roi_bbox):  # noqa: ANN001
        self.index += 1
        if roi_bbox is None or self.mode == "none":
            return []
        if self.mode == "single_then_none" and self.index > 1:
            return []
        return [
            ObjectDetectionResult(
                label="cigarette",
                confidence=0.72,
                bbox=BoundingBox(
                    x_min=roi_bbox.x_min + 4,
                    y_min=roi_bbox.y_min + 4,
                    x_max=min(roi_bbox.x_max, roi_bbox.x_min + 16),
                    y_max=min(roi_bbox.y_max, roi_bbox.y_min + 16),
                ),
            )
        ]


class FakeCabinObjectDetector:
    def __init__(self, mode: str = "none") -> None:
        self.mode = mode

    def predict_roi(self, _frame, roi_bbox, *, score_threshold: float | None = None):  # noqa: ANN001, ARG002
        if roi_bbox is None or self.mode == "none":
            return []
        return [
            ObjectDetectionResult(
                label="cabin:toy",
                confidence=0.42,
                bbox=BoundingBox(
                    x_min=roi_bbox.x_min + 20,
                    y_min=roi_bbox.y_max - 70,
                    x_max=min(roi_bbox.x_max, roi_bbox.x_min + 95),
                    y_max=min(roi_bbox.y_max, roi_bbox.y_max - 20),
                ),
            )
        ]


class FakeHelmetDetector:
    def __init__(self, labels: list[str] | None = None, confidence: float = 0.88) -> None:
        self.labels = labels or ["helmet:absent"]
        self.confidence = confidence
        self.index = 0
        self.calls: list[BoundingBox] = []

    def predict_vehicle(self, _frame, vehicle_bbox):  # noqa: ANN001
        if vehicle_bbox is None:
            return []
        self.calls.append(vehicle_bbox)
        label = self.labels[min(self.index, len(self.labels) - 1)]
        self.index += 1
        return [
            ObjectDetectionResult(
                label=label,
                confidence=self.confidence,
                bbox=BoundingBox(
                    x_min=vehicle_bbox.x_min + 20,
                    y_min=vehicle_bbox.y_min + 20,
                    x_max=min(vehicle_bbox.x_max, vehicle_bbox.x_min + 60),
                    y_max=min(vehicle_bbox.y_max, vehicle_bbox.y_min + 60),
                ),
            )
        ]


class FakeWeatherClassifier:
    def __init__(self, labels: list[str] | None = None, confidence: float = 0.88) -> None:
        self.labels = labels or ["weather:clear"]
        self.confidence = confidence
        self.index = 0
        self.calls = 0

    def predict_frame(self, _frame):  # noqa: ANN001
        self.calls += 1
        label = self.labels[min(self.index, len(self.labels) - 1)]
        self.index += 1
        return WeatherClassificationResult(
            label=label,
            confidence=self.confidence,
            scores={label.removeprefix("weather:"): self.confidence},
        )


class FakeVehicleBodyTypeClassifier:
    def predict_vehicle(self, _frame, _vehicle_bbox, *, coarse_label=None, coarse_confidence=None):  # noqa: ANN001
        return VehicleBodyTypeResult(
            vehicle_type="suv",
            confidence=0.77,
            display_label="SUV",
            model_name="fake-body-type",
        )


class FakeBehaviorModel:
    def __init__(self, label: str, confidence: float) -> None:
        self.label = label
        self.confidence = confidence

    def predict(self, _frames) -> BehaviorResult:  # noqa: ANN001
        return BehaviorResult(label=self.label, confidence=self.confidence)


class FakeNoQodScorer:
    class Decision:
        def __init__(self) -> None:
            self.triggered = False
            self.reason = "none"
            self.state = "off"

    def decide(
        self,
        plate_conf: float | None,
        plate_area_ratio: float | None,
        blur_variance: float,
        behavior_label: str,
        behavior_conf: float,
        ocr_conf: float | None,
        ocr_unstable: bool,
    ):  # noqa: ANN001
        return self.Decision()


class FakeBehaviorSequenceModel:
    def __init__(self, results: list[BehaviorResult]) -> None:
        self.results = results
        self.index = 0

    def predict(self, _frames) -> BehaviorResult:  # noqa: ANN001
        result = self.results[min(self.index, len(self.results) - 1)]
        self.index += 1
        return result


class FakeCountingBehaviorModel:
    def __init__(self) -> None:
        self.calls = 0

    def predict(self, _frames) -> BehaviorResult:  # noqa: ANN001
        self.calls += 1
        return BehaviorResult(label="smoking", confidence=0.9)


class FakeOCRModel:
    def __init__(self) -> None:
        self.calls = 0

    def predict_plate(self, _frame, plate_bbox) -> OCRResult:  # noqa: ANN001
        self.calls += 1
        if plate_bbox is None:
            return OCRResult(text=None, confidence=None, bbox=None)
        if self.calls % 2 == 0:
            return OCRResult(text="34ABC123", confidence=0.92, bbox=plate_bbox)
        return OCRResult(text="34ABC12", confidence=0.40, bbox=plate_bbox)


class StableOCRModel:
    def __init__(self) -> None:
        self.calls = 0

    def predict_plate(self, _frame, plate_bbox) -> OCRResult:  # noqa: ANN001
        self.calls += 1
        if plate_bbox is None:
            return OCRResult(text=None, confidence=None, bbox=None)
        return OCRResult(text="34ABC123", confidence=0.95, bbox=plate_bbox)


class FakeFatigueModel:
    def __init__(self, eye_closed_mean: float = 0.8) -> None:
        self.eye_closed_mean = eye_closed_mean

    def predict_face(self, _frame, face_bbox, *, timestamp_ms: int, region_bbox=None):  # noqa: ANN001
        if face_bbox is None:
            return None
        value = self.eye_closed_mean
        return FaceFatigueResult(
            face_present=True,
            eye_closed_left=value,
            eye_closed_right=value,
            eye_closed_mean=value,
        )


class CountingFatigueModel(FakeFatigueModel):
    def __init__(self, eye_closed_mean: float = 0.8) -> None:
        super().__init__(eye_closed_mean=eye_closed_mean)
        self.calls = 0

    def predict_face(self, _frame, face_bbox, *, timestamp_ms: int, region_bbox=None):  # noqa: ANN001
        self.calls += 1
        return super().predict_face(_frame, face_bbox, timestamp_ms=timestamp_ms, region_bbox=region_bbox)


class CountingPlateDetector(FakePlateDetector):
    def __init__(self) -> None:
        super().__init__(enabled=True)
        self.calls = 0

    def predict_vehicle(self, _frame, vehicle_bbox):  # noqa: ANN001
        self.calls += 1
        return super().predict_vehicle(_frame, vehicle_bbox)


class CountingCabinObjectDetector(FakeCabinObjectDetector):
    def __init__(self, mode: str = "always") -> None:
        super().__init__(mode=mode)
        self.calls = 0

    def predict_roi(self, _frame, roi_bbox):  # noqa: ANN001
        self.calls += 1
        return super().predict_roi(_frame, roi_bbox)


class CountingFaceOrientationModel:
    def __init__(self, yaw: float = 42.0) -> None:
        self.calls = 0
        self.yaw = yaw

    def predict_face(self, _frame, face_bbox, *, region_bbox=None):  # noqa: ANN001
        if face_bbox is None or region_bbox is None:
            return None
        self.calls += 1
        return FaceOrientationResult(pitch=0.0, yaw=self.yaw, roll=0.0)


def _write_video(path: Path, frame_count: int = 24) -> None:
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 12, (640, 360))
    for index in range(frame_count):
        frame = np.zeros((360, 640, 3), dtype=np.uint8)
        cv2.putText(frame, f"frame-{index}", (50, 100), cv2.FONT_HERSHEY_SIMPLEX, 1, (255, 255, 255), 2)
        writer.write(frame)
    writer.release()


def _speed_metric_at(image_x: float, *, speed_kmh: float = 18.0) -> KinematicMetrics:
    return KinematicMetrics(
        valid=True,
        speed_valid=True,
        speed_status="valid",
        calibration_confidence=0.80,
        image_point=(image_x, 200.0),
        image_trail=[],
        world_point_m=(0.0, 0.0),
        heading_deg=None,
        speed_kmh=speed_kmh,
        speed_source="plate_metric",
        trajectory_reason=None,
    )


def _weaving_result(*signals: str) -> MotionWeavingResult:
    return MotionWeavingResult(active=True, signals=signals or ("lateral_oscillation",))


def _build_pipeline(**overrides) -> OfflinePipeline:
    defaults = {
        "vehicle_detector": FakeVehicleDetector("smoking"),
        "plate_detector": FakePlateDetector(),
        "face_anchor_model": FakeFaceAnchorModel(),
        "phone_detector": FakePhoneDetector("none"),
        "smoking_detector": FakeSmokingDetector("always"),
        "cabin_object_detector": FakeCabinObjectDetector("none"),
        "ocr_model": FakeOCRModel(),
        "qod_scorer": QodScorer("configs/qod.yaml"),
        "model_version": "v1.2.0",
        "sample_every_n_frames": 1,
        "fatigue_model": None,
    }
    defaults.update(overrides)
    return OfflinePipeline(**defaults)


def test_offline_pipeline_smoking(tmp_path: Path) -> None:
    video_path = tmp_path / "smoking_sample.mp4"
    _write_video(video_path)
    pipeline = _build_pipeline()
    events, evidence = pipeline.process_video(video_path)
    assert any(event.behavior_label == "smoking" for event in events)
    assert any(event.vehicle_type == "car" for event in events)
    assert len(events) == len(evidence)


def test_offline_pipeline_phone_call_triggers_qod(tmp_path: Path) -> None:
    video_path = tmp_path / "phone_sample.mp4"
    _write_video(video_path)
    pipeline = _build_pipeline(
        vehicle_detector=FakeVehicleDetector("phone"),
        phone_detector=FakePhoneDetector("always"),
    )
    events, evidence = pipeline.process_video(video_path)
    assert any(event.qod_state == "active" for event in events)
    assert any(record.qod_requested_at_ms is not None for record in evidence)
    assert any(record.supporting_objects_pre_qod for record in evidence)


def test_offline_pipeline_filters_parked_background_vehicle(tmp_path: Path) -> None:
    video_path = tmp_path / "video_mixed.mp4"
    _write_video(video_path)
    pipeline = _build_pipeline(
        vehicle_detector=FakeMovingAndParkedVehicleDetector(),
        sample_every_n_frames=1,
    )
    events, evidence = pipeline.process_video(video_path)
    assert events
    detailed_track_ids = {event.track_id for event in events if event.analysis_scope == "detailed"}
    vehicle_only_track_ids = {event.track_id for event in events if event.analysis_scope == "vehicle_only"}
    assert len(detailed_track_ids) == 1
    assert vehicle_only_track_ids
    assert len(events) == len(evidence)


def test_offline_pipeline_reports_stationary_only_vehicles_as_vehicle_only(tmp_path: Path) -> None:
    video_path = tmp_path / "video_stationary.mp4"
    _write_video(video_path)
    pipeline = _build_pipeline(
        vehicle_detector=FakeVehicleDetector("stationary"),
        sample_every_n_frames=1,
    )
    events, evidence = pipeline.process_video(video_path)
    assert events
    assert evidence
    assert {event.analysis_scope for event in events} == {"vehicle_only"}
    assert {record.analysis_scope for record in evidence} == {"vehicle_only"}


def test_offline_pipeline_analyzes_multiple_continuously_moving_vehicles(tmp_path: Path) -> None:
    video_path = tmp_path / "video_two_moving.mp4"
    _write_video(video_path)
    pipeline = _build_pipeline(
        vehicle_detector=FakeTwoMovingVehicleDetector(),
        sample_every_n_frames=1,
        max_analyzed_tracks_per_frame=3,
    )
    events, evidence = pipeline.process_video(video_path)
    detailed_track_ids = {event.track_id for event in events if event.analysis_scope == "detailed"}
    assert len(detailed_track_ids) == 2
    assert {"car", "motorcycle"}.issubset({event.vehicle_type for event in events})
    assert len(events) == len(evidence)


def test_offline_pipeline_emits_refined_vehicle_body_type(tmp_path: Path) -> None:
    video_path = tmp_path / "video_vehicle_type.mp4"
    _write_video(video_path)
    pipeline = _build_pipeline(
        vehicle_detector=FakeVehicleDetector("smoking"),
        vehicle_type_classifier=FakeVehicleBodyTypeClassifier(),
        vehicle_type_run_interval_frames=1,
        sample_every_n_frames=1,
    )

    events, evidence = pipeline.process_video(video_path)

    detailed_events = [event for event in events if event.analysis_scope == "detailed"]
    assert any(
        event.vehicle_label == "car"
        and event.vehicle_type == "suv"
        and event.vehicle_type_label == "SUV"
        and event.vehicle_type_conf == 0.77
        and event.vehicle_type_model == "fake-body-type"
        for event in detailed_events
    )
    assert len(events) == len(evidence)


def test_vehicle_body_type_classifier_collapses_model_labels_to_official_types() -> None:
    cases = {
        "BMW 4 Series Coupe 2020": "sedan",
        "Mazda MX-5 Roadster 2019": "sedan",
        "Volvo V60 Wagon 2021": "hatchback",
        "Chrysler Pacifica Minivan 2022": "minibus",
        "Ford Transit Cargo Van 2020": "panelvan",
        "Mercedes Truck 2020": "kamyon",
    }
    for source, expected in cases.items():
        assert VehicleBodyTypeClassifier._body_type_from_label(source) == expected


def test_offline_pipeline_emits_vehicle_color_fields(tmp_path: Path) -> None:
    video_path = tmp_path / "video_vehicle_color.mp4"
    _write_video(video_path)
    pipeline = _build_pipeline(
        vehicle_detector=FakeVehicleDetector("stationary"),
        sample_every_n_frames=1,
    )

    events, _evidence = pipeline.process_video(video_path)

    assert events
    assert all(event.vehicle_color in {"siyah", "gri", "beyaz"} for event in events)
    assert all(event.vehicle_color_conf is not None for event in events)


def test_offline_pipeline_adds_weather_without_changing_behavior(tmp_path: Path) -> None:
    video_path = tmp_path / "video_weather.mp4"
    _write_video(video_path)
    weather_classifier = FakeWeatherClassifier(["weather:rainy"], confidence=0.91)
    pipeline = _build_pipeline(
        smoking_detector=FakeSmokingDetector("none"),
        weather_classifier=weather_classifier,
        weather_required_hits=1,
        weather_run_interval_frames=1,
        sample_every_n_frames=1,
    )

    events, evidence = pipeline.process_video(video_path)

    assert weather_classifier.calls > 0
    assert any("weather:rainy" in event.derived_labels for event in events)
    assert all(event.behavior_label == "normal" for event in events)
    assert any("weather_classifier" in record.explanation_tags for record in evidence)


def test_offline_pipeline_low_confidence_weather_becomes_unknown(tmp_path: Path) -> None:
    video_path = tmp_path / "video_weather_unknown.mp4"
    _write_video(video_path)
    pipeline = _build_pipeline(
        smoking_detector=FakeSmokingDetector("none"),
        weather_classifier=FakeWeatherClassifier(["weather:snowy"], confidence=0.30),
        weather_score_threshold=0.60,
        weather_required_hits=1,
        weather_run_interval_frames=1,
        sample_every_n_frames=1,
    )

    events, evidence = pipeline.process_video(video_path)

    assert events
    assert any("weather:unknown" in event.derived_labels for event in events)
    assert any("weather:unknown" in record.derived_labels for record in evidence)


def test_vehicle_body_type_scores_use_class_id_label_table(tmp_path: Path) -> None:
    class FakeScores:
        def detach(self):
            return self

        def cpu(self):
            return self

        def tolist(self):
            return [0.30, 0.25, 0.20, 0.05]

    labels_path = tmp_path / "vehicle_body_type_labels.csv"
    labels_path.write_text(
        "\n".join(
            [
                "global_class_id,class_name,make,model,model_year,body_type,source,confidence,raw_source",
                "0,Acura Cl 1997,Acura,Cl,1997,coupe,manual_override,1.00,",
                "1,Ford Edge 2005,Ford,Edge,2005,suv,manual_override,1.00,",
                "2,Chevrolet Cavalier 2006,Chevrolet,Cavalier,2006,sedan,manual_override,1.00,",
                "3,Polaris Slingshot 2015,Polaris,Slingshot,2015,motorcycle,manual_override,1.00,",
            ]
        ),
        encoding="utf-8",
    )
    classifier = VehicleBodyTypeClassifier("unused", enabled=False, body_type_labels_path=labels_path)
    classifier.model = type(
        "Model",
        (),
        {
            "config": type(
                "Config",
                (),
                {
                    "id2label": {
                        0: "Acura Cl 1997",
                        1: "Ford Edge 2005",
                        2: "Chevrolet Cavalier 2006",
                        3: "Polaris Slingshot 2015",
                    }
                },
            )(),
        },
    )()

    body_scores = classifier._body_type_scores(FakeScores())

    assert "coupe" not in body_scores
    assert round(body_scores["suv"], 2) == 0.25
    assert round(body_scores["sedan"], 2) == 0.50
    assert "motorcycle" not in body_scores


def test_vehicle_body_type_uses_coarse_truck_fallback_for_low_confidence() -> None:
    classifier = VehicleBodyTypeClassifier(
        "unused",
        enabled=False,
        coarse_truck_fallback_max_confidence=0.45,
    )

    assert classifier._should_use_coarse_truck_fallback("truck", 0.30)
    assert not classifier._should_use_coarse_truck_fallback("truck", 0.60)
    assert not classifier._should_use_coarse_truck_fallback("car", 0.30)


def test_vehicle_body_type_classifier_keeps_explicit_checkpoint_directory(tmp_path: Path) -> None:
    checkpoint_dir = tmp_path / "jordo23"
    classifier = VehicleBodyTypeClassifier(
        "Jordo23/vehicle-classifier",
        enabled=False,
        checkpoint_dir=checkpoint_dir,
    )

    assert classifier.checkpoint_dir == checkpoint_dir


def test_offline_pipeline_uses_direct_phone_evidence_to_override_classifier(tmp_path: Path) -> None:
    video_path = tmp_path / "video_phone.mp4"
    _write_video(video_path)
    pipeline = _build_pipeline(
        vehicle_detector=FakeVehicleDetector("phone"),
        phone_detector=FakePhoneDetector("always"),
        sample_every_n_frames=1,
    )
    events, evidence = pipeline.process_video(video_path)
    assert any(event.behavior_label == "phone_call" for event in events)
    assert any("phone_call" in event.derived_labels for event in events)
    assert any("direct_cell_phone" in record.explanation_tags for record in evidence)
    assert any("phone_call" in record.derived_labels for record in evidence)


def test_offline_pipeline_uses_local_cigarette_detector_for_smoking(tmp_path: Path) -> None:
    video_path = tmp_path / "video_smoking.mp4"
    _write_video(video_path)
    pipeline = _build_pipeline(
        smoking_detector=FakeSmokingDetector("always"),
        phone_detector=FakePhoneDetector("none"),
        sample_every_n_frames=1,
    )
    events, evidence = pipeline.process_video(video_path)
    assert any(event.behavior_label == "smoking" for event in events)
    assert any("smoking" in event.derived_labels for event in events)
    assert any("direct_cigarette" in record.explanation_tags for record in evidence)
    assert any("smoking" in record.derived_labels for record in evidence)
    assert any(
        any(obj.label == "cigarette" for obj in record.supporting_objects_pre_qod)
        for record in evidence
    )


def test_offline_pipeline_requires_repeated_smoking_hits(tmp_path: Path) -> None:
    video_path = tmp_path / "video_smoking_single_fp.mp4"
    _write_video(video_path)
    pipeline = _build_pipeline(
        smoking_detector=FakeSmokingDetector("single_then_none"),
        phone_detector=FakePhoneDetector("none"),
        smoking_required_hits=2,
        smoking_window_frames=3,
        sample_every_n_frames=1,
    )
    events, evidence = pipeline.process_video(video_path)
    assert events
    assert all(event.behavior_label != "smoking" for event in events)
    assert all("smoking" not in record.derived_labels for record in evidence)


def test_smoking_roi_holds_briefly_when_face_is_missing() -> None:
    pipeline = _build_pipeline(smoking_roi_hold_frames=2)
    vehicle_bbox = BoundingBox(x_min=100, y_min=80, x_max=320, y_max=300)
    face_bbox = BoundingBox(x_min=220, y_min=110, x_max=270, y_max=170)
    frame_shape = (360, 640, 3)

    first_roi, first_tags = pipeline._smoking_search_roi(
        track_id="1",
        face_bbox=face_bbox,
        face_direction=None,
        vehicle_bbox=vehicle_bbox,
        frame_shape=frame_shape,
    )
    assert first_roi is not None
    assert first_tags == []

    second_roi, second_tags = pipeline._smoking_search_roi(
        track_id="1",
        face_bbox=None,
        face_direction=None,
        vehicle_bbox=vehicle_bbox,
        frame_shape=frame_shape,
    )
    assert second_roi is not None
    assert "smoking_roi_held" in second_tags

    third_roi, third_tags = pipeline._smoking_search_roi(
        track_id="1",
        face_bbox=None,
        face_direction=None,
        vehicle_bbox=vehicle_bbox,
        frame_shape=frame_shape,
    )
    assert third_roi is not None
    assert "smoking_roi_held" in third_tags

    fourth_roi, fourth_tags = pipeline._smoking_search_roi(
        track_id="1",
        face_bbox=None,
        face_direction=None,
        vehicle_bbox=vehicle_bbox,
        frame_shape=frame_shape,
    )
    assert fourth_roi is None
    assert fourth_tags == []


def test_offline_pipeline_adds_cabin_supporting_objects_without_changing_behavior(tmp_path: Path) -> None:
    video_path = tmp_path / "video_cabin.mp4"
    _write_video(video_path)
    pipeline = _build_pipeline(
        smoking_detector=FakeSmokingDetector("none"),
        phone_detector=FakePhoneDetector("none"),
        cabin_object_detector=FakeCabinObjectDetector("always"),
        face_anchor_model=FakeFaceAnchorModel([False]),
        sample_every_n_frames=1,
    )
    events, evidence = pipeline.process_video(video_path)
    assert events
    assert all(event.behavior_label == "normal" for event in events)
    assert any("cabin_distraction_present" in event.derived_labels for event in events)
    assert any(
        any(obj.label == "cabin:toy" for obj in record.supporting_objects_pre_qod)
        for record in evidence
    )
    assert any("cabin:toy" in record.derived_labels for record in evidence)


def test_offline_pipeline_runs_helmet_only_for_motorcycle_tracks(tmp_path: Path) -> None:
    video_path = tmp_path / "video_helmet.mp4"
    _write_video(video_path)
    helmet_detector = FakeHelmetDetector(["helmet:absent"])
    pipeline = _build_pipeline(
        vehicle_detector=FakeMotorcycleDetector("smoking"),
        smoking_detector=FakeSmokingDetector("none"),
        phone_detector=FakePhoneDetector("none"),
        helmet_detector=helmet_detector,
        helmet_required_hits=2,
        helmet_window_frames=5,
        helmet_run_interval_frames=1,
        sample_every_n_frames=1,
    )
    events, evidence = pipeline.process_video(video_path)
    assert any("helmet:absent" in event.derived_labels for event in events)
    assert all(event.behavior_label == "normal" for event in events)
    assert helmet_detector.calls
    assert any("helmet_detector" in record.explanation_tags for record in evidence)
    assert any(
        obj.label == "helmet:absent"
        for record in evidence
        for obj in record.supporting_objects_post_qod
    )

    car_helmet_detector = FakeHelmetDetector(["helmet:absent"])
    car_pipeline = _build_pipeline(
        vehicle_detector=FakeVehicleDetector("smoking"),
        smoking_detector=FakeSmokingDetector("none"),
        phone_detector=FakePhoneDetector("none"),
        helmet_detector=car_helmet_detector,
        helmet_run_interval_frames=1,
        sample_every_n_frames=1,
    )
    car_events, _car_evidence = car_pipeline.process_video(video_path)
    assert car_events
    assert car_helmet_detector.calls == []
    assert all("helmet:absent" not in event.derived_labels for event in car_events)


def test_cabin_label_specific_stability_overrides_global_gate() -> None:
    frame = np.zeros((120, 160, 3), dtype=np.uint8)
    vehicle_bbox = BoundingBox(x_min=10, y_min=10, x_max=150, y_max=110)

    strict = _build_pipeline(
        cabin_object_detector=FakeCabinObjectDetector("always"),
        cabin_min_stable_frames=3,
    )
    strict_boxes, strict_records = strict._detect_cabin_supporting_objects(
        track_id="1",
        frame=frame,
        vehicle_bbox=vehicle_bbox,
        face_anchor_bbox=None,
        driver_roi_bbox=None,
        phone_search_roi=None,
        mouth_roi=None,
        phone_boxes=[],
        cigarette_boxes=[],
        seen_label_keys=set(),
    )
    assert strict_boxes == []
    assert strict_records == []

    override = _build_pipeline(
        cabin_object_detector=FakeCabinObjectDetector("always"),
        cabin_min_stable_frames=3,
        cabin_label_min_stable_frames={"cabin:toy": 1},
    )
    boxes, records = override._detect_cabin_supporting_objects(
        track_id="1",
        frame=frame,
        vehicle_bbox=vehicle_bbox,
        face_anchor_bbox=None,
        driver_roi_bbox=None,
        phone_search_roi=None,
        mouth_roi=None,
        phone_boxes=[],
        cigarette_boxes=[],
        seen_label_keys=set(),
    )
    assert [box.label for box in boxes] == ["cabin:toy"]
    assert [record.label for record in records] == ["cabin:toy"]


def test_coco_laptop_signal_uses_the_same_cabin_stability_gate() -> None:
    class FakeLaptopDetector:
        def predict_roi(self, _frame, roi_bbox):  # noqa: ANN001
            return [
                ObjectDetectionResult(
                    label="laptop",
                    confidence=0.42,
                    bbox=BoundingBox(
                        x_min=roi_bbox.x_min + 10,
                        y_min=roi_bbox.y_min + 10,
                        x_max=roi_bbox.x_min + 45,
                        y_max=roi_bbox.y_min + 35,
                    ),
                )
            ]

    frame = np.zeros((120, 160, 3), dtype=np.uint8)
    vehicle_bbox = BoundingBox(x_min=10, y_min=10, x_max=150, y_max=110)
    pipeline = _build_pipeline(
        cabin_object_detector=FakeCabinObjectDetector("none"),
        cabin_coco_detector=FakeLaptopDetector(),
        cabin_min_stable_frames=3,
        cabin_label_min_stable_frames={"cabin:laptop": 2},
    )
    kwargs = {
        "track_id": "1",
        "frame": frame,
        "vehicle_bbox": vehicle_bbox,
        "face_anchor_bbox": None,
        "driver_roi_bbox": None,
        "phone_search_roi": None,
        "mouth_roi": None,
        "phone_boxes": [],
        "cigarette_boxes": [],
        "seen_label_keys": set(),
    }

    first_boxes, _first_records = pipeline._detect_cabin_supporting_objects(**kwargs)
    pipeline._clear_absent_cabin_streaks("1", kwargs["seen_label_keys"])
    second_boxes, second_records = pipeline._detect_cabin_supporting_objects(**kwargs)

    assert first_boxes == []
    assert [box.label for box in second_boxes] == ["cabin:laptop"]
    assert [record.label for record in second_records] == ["cabin:laptop"]


def test_cabin_cache_reprojects_boxes_to_current_vehicle_bbox() -> None:
    pipeline = _build_pipeline()
    previous_vehicle = BoundingBox(x_min=100, y_min=100, x_max=300, y_max=300)
    current_vehicle = BoundingBox(x_min=200, y_min=130, x_max=500, y_max=430)
    original_box = ObjectDetectionResult(
        label="cabin:toy",
        confidence=0.42,
        bbox=BoundingBox(x_min=150, y_min=220, x_max=210, y_max=260),
    )

    cache = pipeline._make_cabin_cache([original_box], previous_vehicle, expires_at_ms=2000)
    boxes, records = pipeline._project_cabin_cache(cache, current_vehicle)

    assert len(boxes) == 1
    assert boxes[0].bbox == BoundingBox(x_min=275, y_min=310, x_max=365, y_max=370)
    assert records[0].bbox == boxes[0].bbox
    assert boxes[0].bbox != original_box.bbox


def test_cabin_cache_rejects_large_vehicle_scale_change() -> None:
    pipeline = _build_pipeline(cabin_cache_max_vehicle_area_ratio=2.0)
    previous_vehicle = BoundingBox(x_min=100, y_min=100, x_max=300, y_max=300)
    much_larger_vehicle = BoundingBox(x_min=100, y_min=100, x_max=520, y_max=520)
    original_box = ObjectDetectionResult(
        label="cabin:toy",
        confidence=0.42,
        bbox=BoundingBox(x_min=150, y_min=220, x_max=210, y_max=260),
    )

    cache = pipeline._make_cabin_cache([original_box], previous_vehicle, expires_at_ms=2000)
    boxes, records = pipeline._project_cabin_cache(cache, much_larger_vehicle)

    assert boxes == []
    assert records == []


def test_offline_pipeline_adds_fatigue_tag_without_changing_behavior(tmp_path: Path) -> None:
    video_path = tmp_path / "video_fatigue.mp4"
    _write_video(video_path)
    pipeline = _build_pipeline(
        smoking_detector=FakeSmokingDetector("none"),
        phone_detector=FakePhoneDetector("none"),
        fatigue_model=FakeFatigueModel(0.9),
        sample_every_n_frames=1,
        fatigue_yellow_perclos_threshold=0.2,
        fatigue_red_perclos_threshold=0.3,
        fatigue_yellow_closure_ms=200,
        fatigue_red_closure_ms=400,
        fatigue_perclos_window_seconds=1.0,
    )
    events, evidence = pipeline.process_video(video_path)
    assert events
    assert all(event.behavior_label == "normal" for event in events)
    assert any(any(tag.startswith("fatigue:") for tag in record.explanation_tags) for record in evidence)
    assert any("driver_eye_fatigue_risk" in record.derived_labels for record in evidence)
    assert pipeline.fatigue_metrics


def test_offline_pipeline_marks_dangerous_driving_from_speed_plus_weaving_only() -> None:
    pipeline = _build_pipeline(dangerous_driving_speed_threshold_kmh=12.0)
    high_confidence_warming_speed = KinematicMetrics(
        valid=True,
        speed_valid=False,
        speed_status="plate_metric_unavailable",
        calibration_confidence=0.90,
        image_point=(0, 0),
        image_trail=[],
        world_point_m=(0.0, 0.0),
        heading_deg=0.0,
        speed_kmh=None,
    )
    labels_without_valid_speed = pipeline._build_derived_labels(
        behavior_label="normal",
        face_orientation_label="sag",
        attention_off_center=False,
        fatigue_metrics=None,
        kinematic_metrics=high_confidence_warming_speed,
        supporting_objects=[],
        weaving_result=_weaving_result(),
    )
    assert "dangerous_driving" not in labels_without_valid_speed
    assert "slalom_motion" in labels_without_valid_speed

    valid_speed = KinematicMetrics(
        valid=True,
        speed_valid=True,
        speed_status="valid",
        calibration_confidence=0.65,
        image_point=(0, 0),
        image_trail=[],
        world_point_m=(0.0, 0.0),
        heading_deg=-18.0,
        speed_kmh=17.8,
        speed_source="plate_metric",
    )
    labels_from_attention_only = pipeline._build_derived_labels(
        behavior_label="normal",
        face_orientation_label="sag",
        attention_off_center=True,
        fatigue_metrics=None,
        kinematic_metrics=valid_speed,
        supporting_objects=[],
    )
    assert "driver_attention_off_center" in labels_from_attention_only
    assert "dangerous_driving" not in labels_from_attention_only

    labels_from_cabin_only = pipeline._build_derived_labels(
        behavior_label="normal",
        face_orientation_label=None,
        attention_off_center=False,
        fatigue_metrics=None,
        kinematic_metrics=valid_speed,
        supporting_objects=[
            ObjectDetectionResult(
                label="cabin:toy",
                confidence=0.42,
                bbox=BoundingBox(x_min=10, y_min=10, x_max=40, y_max=40),
            )
        ],
    )
    assert "cabin_distraction_present" in labels_from_cabin_only
    assert "dangerous_driving" not in labels_from_cabin_only

    labels_with_weaving = pipeline._build_derived_labels(
        behavior_label="normal",
        face_orientation_label="sag",
        attention_off_center=True,
        fatigue_metrics=None,
        kinematic_metrics=valid_speed,
        supporting_objects=[],
        weaving_result=_weaving_result(),
    )
    assert "dangerous_driving" in labels_with_weaving
    assert "slalom_motion" in labels_with_weaving


def test_aggregate_safety_risk_is_separate_from_dangerous_driving() -> None:
    pipeline = _build_pipeline(dangerous_driving_speed_threshold_kmh=12.0)
    valid_speed = _speed_metric_at(100.0, speed_kmh=18.0)
    fatigue_metrics = FatigueFrameMetrics(
        face_present=True,
        eye_closed_left=0.7,
        eye_closed_right=0.7,
        eye_closed_mean=0.7,
        is_closed=True,
        perclos_5s=0.8,
        long_eye_closure_ms=900,
        severity=YELLOW,
    )

    attention_labels = pipeline._build_derived_labels(
        behavior_label="normal",
        face_orientation_label="sag",
        attention_off_center=True,
        fatigue_metrics=None,
        kinematic_metrics=valid_speed,
        supporting_objects=[],
    )
    assert "driver_attention_off_center" in attention_labels
    assert "safety_risk" in attention_labels
    assert "dangerous_driving" not in attention_labels

    cabin_labels = pipeline._build_derived_labels(
        behavior_label="normal",
        face_orientation_label=None,
        fatigue_metrics=None,
        kinematic_metrics=valid_speed,
        supporting_objects=[
            ObjectDetectionResult(
                label="cabin:toy",
                confidence=0.42,
                bbox=BoundingBox(x_min=10, y_min=10, x_max=40, y_max=40),
            )
        ],
    )
    assert "cabin_distraction_present" in cabin_labels
    assert "safety_risk" in cabin_labels
    assert "dangerous_driving" not in cabin_labels

    fatigue_labels = pipeline._build_derived_labels(
        behavior_label="normal",
        face_orientation_label=None,
        fatigue_metrics=fatigue_metrics,
        kinematic_metrics=valid_speed,
        supporting_objects=[],
    )
    assert "driver_eye_fatigue_risk" in fatigue_labels
    assert "safety_risk" in fatigue_labels
    assert "dangerous_driving" not in fatigue_labels

    motion_labels = pipeline._build_derived_labels(
        behavior_label="normal",
        face_orientation_label=None,
        fatigue_metrics=None,
        kinematic_metrics=valid_speed,
        supporting_objects=[],
        weaving_result=_weaving_result(),
    )
    assert "dangerous_driving" in motion_labels
    assert "safety_risk" in motion_labels


def test_aggregate_risk_label_can_target_official_umbrella_schema() -> None:
    pipeline = _build_pipeline(aggregate_risk_label="dangerous_driving")

    labels = pipeline._build_derived_labels(
        behavior_label="normal",
        face_orientation_label=None,
        fatigue_metrics=None,
        kinematic_metrics=None,
        supporting_objects=[
            ObjectDetectionResult(
                label="cabin:toy",
                confidence=0.42,
                bbox=BoundingBox(x_min=10, y_min=10, x_max=40, y_max=40),
            )
        ],
    )

    assert "cabin_distraction_present" in labels
    assert "dangerous_driving" in labels
    assert "safety_risk" not in labels


def test_attention_off_center_requires_sustained_yaw() -> None:
    pipeline = _build_pipeline(attention_min_duration_s=0.7)

    assert pipeline._update_attention_off_center("1", "sag", 1000) is False
    assert pipeline._update_attention_off_center("1", "sag", 1500) is False
    assert pipeline._update_attention_off_center("1", "sag", 1700) is True
    assert pipeline._update_attention_off_center("1", "on", 1800) is False
    assert pipeline._update_attention_off_center("1", "sag", 1900) is False


def test_attention_off_center_requires_sufficient_vehicle_scale() -> None:
    pipeline = _build_pipeline(attention_min_vehicle_area_ratio=0.02)

    small_vehicle = BoundingBox(x_min=800, y_min=2300, x_max=1200, y_max=2450)
    large_vehicle = BoundingBox(x_min=1000, y_min=600, x_max=2500, y_max=1700)

    assert not pipeline._attention_vehicle_scale_ok(small_vehicle, (3840, 2160, 3))
    assert pipeline._attention_vehicle_scale_ok(large_vehicle, (3840, 2160, 3))


def test_explanation_tags_add_attention_only_after_sustain_gate() -> None:
    pipeline = _build_pipeline()

    raw_face_tags = pipeline._build_explanation_tags(
        behavior_label="normal",
        qod_reason="none",
        driver_anchor_tags=[],
        face_orientation_label="sag",
        attention_off_center=False,
        fatigue_metrics=None,
        kinematic_metrics=None,
        direct_phone=False,
        direct_cigarette=False,
        inactive_present=False,
    )
    assert "face_dir:sag" in raw_face_tags
    assert "driver_attention_off_center" not in raw_face_tags

    sustained_tags = pipeline._build_explanation_tags(
        behavior_label="normal",
        qod_reason="none",
        driver_anchor_tags=[],
        face_orientation_label="sag",
        attention_off_center=True,
        fatigue_metrics=None,
        kinematic_metrics=None,
        direct_phone=False,
        direct_cigarette=False,
        inactive_present=False,
    )
    assert "driver_attention_off_center" in sustained_tags


def test_dangerous_driving_duration_filter_requires_duration() -> None:
    pipeline = _build_pipeline(dangerous_min_duration_s=0.7)
    labels = ["normal", "dangerous_driving", "speed_kmh:18.0"]
    confirmed_labels = ["normal", "dangerous_driving", "speed_kmh:18.0", "safety_risk"]

    assert pipeline._apply_dangerous_duration_filter("1", labels, 1000) == ["normal", "speed_kmh:18.0"]
    assert pipeline._apply_dangerous_duration_filter("1", labels, 1500) == ["normal", "speed_kmh:18.0"]
    assert pipeline._apply_dangerous_duration_filter("1", labels, 1700) == confirmed_labels
    assert pipeline._apply_dangerous_duration_filter("1", ["normal"], 1800) == ["normal"]
    assert pipeline._apply_dangerous_duration_filter("1", labels, 1900) == ["normal", "speed_kmh:18.0"]


def test_slalom_motion_duration_filter_does_not_require_metric_speed() -> None:
    pipeline = _build_pipeline(dangerous_min_duration_s=0.3)
    labels = ["normal", "slalom_motion"]

    assert pipeline._apply_dangerous_duration_filter("1", labels, 1000) == ["normal"]
    assert pipeline._apply_dangerous_duration_filter("1", labels, 1160) == ["normal"]
    assert pipeline._apply_dangerous_duration_filter("1", labels, 1320) == [
        "normal",
        "slalom_motion",
        "safety_risk",
    ]


def test_object_behavior_suppression_is_temporally_bounded() -> None:
    pipeline = _build_pipeline(object_behavior_dangerous_suppression_s=2.0)
    labels = ["normal", "dangerous_driving", "speed_kmh:18.0"]

    pipeline._mark_recent_object_behavior("1", 1000)

    assert pipeline._apply_recent_object_behavior_suppression("1", labels, 2999) == [
        "normal",
        "speed_kmh:18.0",
    ]
    assert pipeline._apply_recent_object_behavior_suppression("1", labels, 3001) == labels


def test_later_slalom_is_not_erased_by_earlier_phone_or_smoking() -> None:
    pipeline = _build_pipeline(object_behavior_dangerous_suppression_s=2.0)
    labels = ["normal", "dangerous_driving", "speed_kmh:18.0"]

    pipeline._mark_recent_object_behavior("1", 10_000)

    assert pipeline._apply_recent_object_behavior_suppression("1", labels, 109_000) == labels


def test_explanation_tags_mark_weaving_motion() -> None:
    pipeline = _build_pipeline()

    tags = pipeline._build_explanation_tags(
        behavior_label="normal",
        qod_reason="none",
        driver_anchor_tags=[],
        face_orientation_label=None,
        attention_off_center=False,
        fatigue_metrics=None,
        kinematic_metrics=_speed_metric_at(100.0, speed_kmh=18.0),
        direct_phone=False,
        direct_cigarette=False,
        inactive_present=False,
        weaving_result=_weaving_result("rapid_swerving"),
    )

    assert "trajectory:weaving" in tags
    assert "trajectory:weaving:rapid_swerving" in tags


def test_explanation_tags_keep_slalom_motion_separate_from_speed_risk() -> None:
    pipeline = _build_pipeline()

    tags = pipeline._build_explanation_tags(
        behavior_label="normal",
        qod_reason="none",
        driver_anchor_tags=[],
        face_orientation_label=None,
        attention_off_center=False,
        fatigue_metrics=None,
        kinematic_metrics=_speed_metric_at(100.0, speed_kmh=8.0),
        direct_phone=False,
        direct_cigarette=False,
        inactive_present=False,
        weaving_result=_weaving_result(),
    )

    assert "trajectory:weaving" in tags
    assert "trajectory:weaving_speed_risk" not in tags


def test_build_derived_labels_emits_phone_and_smoking_together() -> None:
    pipeline = _build_pipeline()
    # phone_call is the single primary behavior chosen by _final_behavior, but
    # smoking was independently confirmed (pose mouth-ROI cigarette); both must
    # land in derived_labels because the two violations can co-occur.
    labels = pipeline._build_derived_labels(
        behavior_label="phone_call",
        face_orientation_label=None,
        fatigue_metrics=None,
        kinematic_metrics=None,
        supporting_objects=[],
        also_smoking=True,
    )
    assert "phone_call" in labels
    assert "smoking" in labels

    # without the flag only the single primary behavior is present at the
    # atomic layer; safety_risk is the separate aggregate layer.
    labels_phone_only = pipeline._build_derived_labels(
        behavior_label="phone_call",
        face_orientation_label=None,
        fatigue_metrics=None,
        kinematic_metrics=None,
        supporting_objects=[],
    )
    assert labels_phone_only == ["phone_call", "safety_risk"]


def test_build_derived_labels_emits_driver_action_classifier_labels() -> None:
    pipeline = _build_pipeline()

    labels = pipeline._build_derived_labels(
        behavior_label="normal",
        face_orientation_label=None,
        fatigue_metrics=None,
        kinematic_metrics=None,
        supporting_objects=[],
        driver_action_labels=["looking_back", "water_drinking"],
        driver_yawn_label="driver_yawning",
    )

    assert "looking_back" in labels
    assert "water_drinking" in labels
    assert "driver_yawning" in labels
    assert "safety_risk" in labels


def test_drinking_object_requires_bottle_near_face() -> None:
    pipeline = _build_pipeline()
    face = BoundingBox(x_min=100, y_min=80, x_max=140, y_max=130)
    near_bottle = ObjectDetectionResult(
        label="cabin:bottle",
        confidence=0.72,
        bbox=BoundingBox(x_min=118, y_min=95, x_max=150, y_max=140),
    )
    far_bottle = ObjectDetectionResult(
        label="cabin:bottle",
        confidence=0.90,
        bbox=BoundingBox(x_min=300, y_min=220, x_max=350, y_max=280),
    )
    phone = ObjectDetectionResult(
        label="cell phone",
        confidence=0.99,
        bbox=BoundingBox(x_min=118, y_min=95, x_max=150, y_max=140),
    )

    assert pipeline._drinking_object_near_face([near_bottle], face) == ("water_drinking", 0.72)
    assert pipeline._drinking_object_near_face([far_bottle], face) is None
    assert pipeline._drinking_object_near_face([phone], face) is None


def test_drinking_object_uses_label_specific_precision_thresholds() -> None:
    pipeline = _build_pipeline()
    face = BoundingBox(x_min=100, y_min=80, x_max=140, y_max=130)
    near_face = BoundingBox(x_min=118, y_min=95, x_max=150, y_max=140)

    low_conf_hand_held = ObjectDetectionResult(
        label="hand holding bottle",
        confidence=0.28,
        bbox=near_face,
    )
    high_conf_hand_held = ObjectDetectionResult(
        label="hand holding bottle",
        confidence=0.78,
        bbox=near_face,
    )
    explicit_drinking_bottle = ObjectDetectionResult(
        label="drinking bottle",
        confidence=0.28,
        bbox=near_face,
    )
    weak_cup = ObjectDetectionResult(
        label="cup",
        confidence=0.30,
        bbox=near_face,
    )

    assert pipeline._drinking_object_near_face([low_conf_hand_held], face) is None
    assert pipeline._drinking_object_near_face([high_conf_hand_held], face) == ("water_drinking", 0.78)
    assert pipeline._drinking_object_near_face([explicit_drinking_bottle], face) == ("water_drinking", 0.28)
    assert pipeline._drinking_object_near_face([weak_cup], face) is None


def test_drinking_candidate_floor_is_only_a_semantic_verifier_gate() -> None:
    pipeline = _build_pipeline()
    face = BoundingBox(x_min=100, y_min=80, x_max=140, y_max=130)
    weak_candidate = ObjectDetectionResult(
        label="hand holding bottle",
        confidence=0.02,
        bbox=BoundingBox(x_min=118, y_min=95, x_max=150, y_max=140),
    )
    candidate = pipeline._drinking_object_near_face(
        [weak_candidate],
        face,
        min_confidence=0.015,
    )
    semantic_water = DriverActionClassificationResult(
        label="water_drinking",
        confidence=0.82,
        scores={"water_drinking": 0.82, "normal": 0.18},
    )
    semantic_phone = DriverActionClassificationResult(
        label="phone_call",
        confidence=0.88,
        scores={"phone_call": 0.88, "water_drinking": 0.12},
    )

    assert candidate == ("water_drinking", 0.02)
    assert pipeline._confirmed_drinking_action(candidate, None) is None
    assert pipeline._confirmed_drinking_action(None, semantic_water) is None
    assert pipeline._confirmed_drinking_action(candidate, semantic_phone) is None
    confirmed = pipeline._confirmed_drinking_action(candidate, semantic_water)
    assert confirmed is not None
    assert confirmed.label == "water_drinking"
    assert confirmed.confidence == 0.82


def test_semantic_action_verifier_gates_phone_and_smoking_candidates() -> None:
    verifier = object()
    pipeline = _build_pipeline(semantic_action_verifier=verifier)
    semantic_phone = DriverActionClassificationResult(
        label="phone_call",
        confidence=0.91,
        scores={"phone_call": 0.91, "smoking": 0.09},
    )
    semantic_smoking = DriverActionClassificationResult(
        label="smoking",
        confidence=0.78,
        scores={"phone_call": 0.12, "smoking": 0.78},
    )

    assert pipeline._semantic_action_confirmed(semantic_phone, "phone_call")
    assert not pipeline._semantic_action_confirmed(semantic_phone, "smoking")
    assert pipeline._semantic_action_confirmed(semantic_smoking, "smoking")
    assert not pipeline._semantic_action_confirmed(None, "phone_call")


def test_action_candidates_remain_backward_compatible_without_semantic_verifier() -> None:
    pipeline = _build_pipeline(semantic_action_verifier=None)

    assert pipeline._semantic_action_confirmed(None, "phone_call")
    assert pipeline._semantic_action_confirmed(None, "smoking")


def test_looking_back_requires_sustained_high_absolute_yaw_orientation() -> None:
    pipeline = _build_pipeline(
        looking_back_min_yaw_deg=70.0,
        looking_back_min_duration_s=1.0,
    )

    assert pipeline._update_looking_back_from_face_orientation(
        "1",
        "sag",
        FaceOrientationResult(pitch=0.0, yaw=72.0, roll=0.0),
        0,
    ) is None
    assert pipeline._update_looking_back_from_face_orientation(
        "1",
        "sag",
        FaceOrientationResult(pitch=0.0, yaw=72.0, roll=0.0),
        500,
    ) is None
    assert pipeline._update_looking_back_from_face_orientation(
        "1",
        "sag",
        FaceOrientationResult(pitch=0.0, yaw=72.0, roll=0.0),
        1000,
    ) == ("looking_back", 0.8)
    assert pipeline._update_looking_back_from_face_orientation(
        "1",
        "sag",
        FaceOrientationResult(pitch=0.0, yaw=69.0, roll=0.0),
        1100,
    ) is None
    assert pipeline._update_looking_back_from_face_orientation(
        "1",
        "sol",
        FaceOrientationResult(pitch=0.0, yaw=-75.0, roll=0.0),
        2200,
    ) is None
    assert pipeline._update_looking_back_from_face_orientation(
        "1",
        "sol",
        FaceOrientationResult(pitch=0.0, yaw=-75.0, roll=0.0),
        3200,
    ) == ("looking_back", 0.8333)


def test_looking_back_window_tolerates_one_noisy_yaw_sample() -> None:
    pipeline = _build_pipeline(
        looking_back_min_yaw_deg=70.0,
        looking_back_min_duration_s=1.0,
    )

    for timestamp_ms, yaw in [(0, 76.0), (300, 64.0), (600, 78.0)]:
        assert pipeline._update_looking_back_from_face_orientation(
            "1",
            "sag",
            FaceOrientationResult(pitch=0.0, yaw=yaw, roll=0.0),
            timestamp_ms,
        ) is None
    assert pipeline._update_looking_back_from_face_orientation(
        "1",
        "sag",
        FaceOrientationResult(pitch=0.0, yaw=80.0, roll=0.0),
        1000,
    ) == ("looking_back", 0.8556)


def test_short_but_sustained_rear_glance_uses_configured_duration() -> None:
    pipeline = _build_pipeline(
        looking_back_min_yaw_deg=70.0,
        looking_back_min_duration_s=0.7,
    )

    assert pipeline._update_looking_back_from_face_orientation(
        "1",
        "sol",
        FaceOrientationResult(pitch=0.0, yaw=-82.0, roll=0.0),
        0,
    ) is None
    assert pipeline._update_looking_back_from_face_orientation(
        "1",
        "sol",
        FaceOrientationResult(pitch=0.0, yaw=-84.0, roll=0.0),
        720,
    ) == ("looking_back", 0.9222)


def test_looking_back_requires_scale_eligible_vehicle() -> None:
    pipeline = _build_pipeline(
        looking_back_min_yaw_deg=70.0,
        looking_back_min_duration_s=0.0,
        attention_min_vehicle_area_ratio=0.02,
    )

    assert pipeline._update_looking_back_from_face_orientation(
        "small",
        "sag",
        FaceOrientationResult(pitch=0.0, yaw=87.0, roll=0.0),
        1000,
        vehicle_bbox=BoundingBox(x_min=10, y_min=10, x_max=50, y_max=50),
        frame_shape=(1080, 1920, 3),
    ) is None
    assert pipeline._update_looking_back_from_face_orientation(
        "large",
        "sag",
        FaceOrientationResult(pitch=0.0, yaw=87.0, roll=0.0),
        1000,
        vehicle_bbox=BoundingBox(x_min=100, y_min=100, x_max=700, y_max=600),
        frame_shape=(1080, 1920, 3),
    ) == ("looking_back", 0.9667)


def test_fatigue_metrics_mark_yawning_from_mouth_open_score() -> None:
    state = build_fatigue_state(window_frames=3)

    metrics = update_fatigue_metrics(
        state,
        face_present=True,
        eye_closed_left=0.0,
        eye_closed_right=0.0,
        eye_closed_threshold=0.62,
        frame_step_ms=100,
        yellow_perclos_threshold=0.30,
        red_perclos_threshold=0.35,
        yellow_closure_ms=600,
        red_closure_ms=800,
        mouth_open_score=0.42,
        yawning_mouth_open_threshold=0.35,
    )

    assert metrics.mouth_open_score == 0.42
    assert metrics.is_yawning is True


def test_phone_primary_suppresses_attention_support_label() -> None:
    pipeline = _build_pipeline()

    phone_labels = pipeline._build_derived_labels(
        behavior_label="phone_call",
        face_orientation_label="sag",
        attention_off_center=True,
        fatigue_metrics=None,
        kinematic_metrics=None,
        supporting_objects=[],
    )
    assert "phone_call" in phone_labels
    assert "driver_attention_off_center" not in phone_labels

    smoking_labels = pipeline._build_derived_labels(
        behavior_label="smoking",
        face_orientation_label="sag",
        attention_off_center=True,
        fatigue_metrics=None,
        kinematic_metrics=None,
        supporting_objects=[],
    )
    assert "smoking" in smoking_labels
    assert "driver_attention_off_center" in smoking_labels

    looking_back_labels = pipeline._build_derived_labels(
        behavior_label="normal",
        face_orientation_label="sol",
        attention_off_center=True,
        fatigue_metrics=None,
        kinematic_metrics=None,
        supporting_objects=[],
        driver_action_labels=["looking_back"],
    )
    assert "looking_back" in looking_back_labels
    assert "driver_attention_off_center" not in looking_back_labels

    water_labels = pipeline._build_derived_labels(
        behavior_label="normal",
        face_orientation_label="sag",
        attention_off_center=True,
        fatigue_metrics=None,
        kinematic_metrics=None,
        supporting_objects=[],
        driver_action_labels=["water_drinking"],
    )
    assert "water_drinking" in water_labels
    assert "driver_attention_off_center" not in water_labels


def test_phone_primary_suppresses_attention_explanation_tag() -> None:
    pipeline = _build_pipeline()

    tags = pipeline._build_explanation_tags(
        behavior_label="phone_call",
        qod_reason="none",
        driver_anchor_tags=[],
        face_orientation_label="sag",
        attention_off_center=True,
        fatigue_metrics=None,
        kinematic_metrics=None,
        direct_phone=True,
        direct_cigarette=False,
        inactive_present=False,
    )

    assert "face_dir:sag" in tags
    assert "direct_cell_phone" in tags
    assert "driver_attention_off_center" not in tags


def test_offline_pipeline_stays_normal_without_cigarette(tmp_path: Path) -> None:
    video_path = tmp_path / "video_no_smoking.mp4"
    _write_video(video_path)
    pipeline = _build_pipeline(
        smoking_detector=FakeSmokingDetector("none"),
        phone_detector=FakePhoneDetector("none"),
        sample_every_n_frames=1,
    )
    events, _evidence = pipeline.process_video(video_path)
    assert events
    assert all(event.behavior_label != "smoking" for event in events)


def test_offline_pipeline_drops_driver_anchor_without_fresh_face(tmp_path: Path) -> None:
    video_path = tmp_path / "video_anchor_drop.mp4"
    _write_video(video_path)
    pipeline = _build_pipeline(
        face_anchor_model=FakeFaceAnchorModel([True, False, False, False]),
        phone_detector=FakePhoneDetector("always"),
        sample_every_n_frames=1,
    )
    events, evidence = pipeline.process_video(video_path)
    assert events
    detailed_pairs = [
        (event, record)
        for event, record in zip(events, evidence, strict=False)
        if event.analysis_scope == "detailed"
    ]
    assert detailed_pairs
    assert detailed_pairs[0][1].driver_roi_bbox is not None
    assert any(record.driver_roi_bbox is None for _event, record in detailed_pairs[1:])
    assert any(event.behavior_label == "normal" for event, record in detailed_pairs[1:] if record.driver_roi_bbox is None)


def test_offline_pipeline_selects_rightmost_face_as_driver() -> None:
    pipeline = _build_pipeline(face_anchor_model=FakeRightmostFaceAnchorModel())
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    vehicle_bbox = BoundingBox(x_min=120, y_min=90, x_max=320, y_max=270)
    driver_roi_bbox, face_bbox, _face_conf, tags, _visible_ratio = pipeline._resolve_driver_anchor("1", frame, vehicle_bbox)
    assert driver_roi_bbox is not None
    assert face_bbox is not None
    assert "driver_face_selected_rightmost" in tags
    assert face_bbox.x_min >= 120 + int((320 - 120) * 0.58)


def test_offline_pipeline_rejects_single_left_face_without_history() -> None:
    pipeline = _build_pipeline(face_anchor_model=FakeLeftFaceAnchorModel())
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    vehicle_bbox = BoundingBox(x_min=120, y_min=90, x_max=320, y_max=270)
    driver_roi_bbox, face_bbox, _face_conf, tags, _visible_ratio = pipeline._resolve_driver_anchor("1", frame, vehicle_bbox)
    assert driver_roi_bbox is None
    assert face_bbox is None
    assert "driver_face_rejected_wrong_side" in tags


def test_offline_pipeline_searches_faces_in_upper_vehicle_band() -> None:
    face_model = FakeRecordingFaceAnchorModel()
    pipeline = _build_pipeline(face_anchor_model=face_model)
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    vehicle_bbox = BoundingBox(x_min=120, y_min=90, x_max=320, y_max=270)
    driver_roi_bbox, face_bbox, _face_conf, _tags, _visible_ratio = pipeline._resolve_driver_anchor("1", frame, vehicle_bbox)
    assert driver_roi_bbox is not None
    assert face_bbox is not None
    assert face_model.last_roi_bbox is not None
    assert face_model.last_roi_bbox.y_min >= vehicle_bbox.y_min
    assert face_model.last_roi_bbox.y_max < vehicle_bbox.y_max
    assert face_model.last_roi_bbox.x_min > vehicle_bbox.x_min
    assert face_model.last_roi_bbox.x_max < vehicle_bbox.x_max


def test_offline_pipeline_rejects_large_face_jump() -> None:
    pipeline = _build_pipeline(face_anchor_model=FakeJumpingFaceAnchorModel())
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    vehicle_bbox = BoundingBox(x_min=120, y_min=90, x_max=320, y_max=270)
    first_driver_roi_bbox, first_face_bbox, _first_face_conf, first_tags, _ = pipeline._resolve_driver_anchor("1", frame, vehicle_bbox)
    second_driver_roi_bbox, second_face_bbox, _second_face_conf, second_tags, _ = pipeline._resolve_driver_anchor("1", frame, vehicle_bbox)
    assert first_driver_roi_bbox is not None
    assert first_face_bbox is not None
    assert "driver_face_selected_single" in first_tags
    assert second_driver_roi_bbox is not None
    assert second_face_bbox == first_face_bbox
    assert "driver_face_selected_single" in second_tags


def test_offline_pipeline_keeps_face_near_edge_when_iou_gate_would_reject_all() -> None:
    pipeline = _build_pipeline(face_anchor_model=FakeFaceAnchorModel([True, True]))
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    centered_bbox = BoundingBox(x_min=120, y_min=90, x_max=320, y_max=270)
    first_roi, first_face, _conf, _tags, _ratio = pipeline._resolve_driver_anchor("1", frame, centered_bbox)
    assert first_roi is not None
    assert first_face is not None
    exiting_bbox = BoundingBox(x_min=400, y_min=90, x_max=640, y_max=270)
    second_roi, second_face, _conf2, tags, _ratio2 = pipeline._resolve_driver_anchor("1", frame, exiting_bbox)
    assert second_roi is not None
    assert second_face is not None
    assert "driver_face_edge_iou_fallback" in tags


def test_phone_pose_gesture_detects_hand_to_ear_and_accumulates() -> None:
    pipeline = _build_pipeline(
        pose_estimator=FakePoseHandToEar(),
        pose_phone_settings={
            "wrist_ear_ratio": 0.85,
            "raised_margin": 1.0,
            "same_side_only": True,
            "required_hits": 2,
            "window_frames": 12,
        },
    )
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    vehicle_bbox = BoundingBox(x_min=120, y_min=70, x_max=320, y_max=320)
    hit = pipeline._phone_pose_hit(frame, vehicle_bbox, None)
    assert hit is True
    assert pipeline._update_phone_pose_evidence("1", hit) is False  # 1 hit < required 2
    assert pipeline._update_phone_pose_evidence("1", pipeline._phone_pose_hit(frame, vehicle_bbox, None)) is True


def test_phone_pose_gesture_ignores_hand_down() -> None:
    pipeline = _build_pipeline(
        pose_estimator=FakePoseHandDown(),
        pose_phone_settings={"wrist_ear_ratio": 0.85, "raised_margin": 1.0, "same_side_only": True},
    )
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    vehicle_bbox = BoundingBox(x_min=120, y_min=70, x_max=320, y_max=320)
    assert pipeline._phone_pose_hit(frame, vehicle_bbox, None) is False


def test_phone_pose_disabled_without_estimator() -> None:
    pipeline = _build_pipeline()
    assert pipeline.pose_phone_enabled is False
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    vehicle_bbox = BoundingBox(x_min=120, y_min=70, x_max=320, y_max=320)
    assert pipeline._phone_pose_hit(frame, vehicle_bbox, None) is False


def test_offline_pipeline_rescues_low_confidence_face_with_continuity() -> None:
    pipeline = _build_pipeline(face_anchor_model=FakeFadingFaceAnchorModel())
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    vehicle_bbox = BoundingBox(x_min=120, y_min=90, x_max=320, y_max=270)
    first_roi, first_face, _conf, _tags, _ratio = pipeline._resolve_driver_anchor("1", frame, vehicle_bbox)
    assert first_roi is not None
    assert first_face is not None
    second_roi, second_face, second_conf, tags, _ratio2 = pipeline._resolve_driver_anchor("1", frame, vehicle_bbox)
    assert second_roi is not None
    assert second_face is not None
    assert second_conf == 0.30
    assert "driver_face_rescued_low_confidence" in tags


def test_offline_pipeline_skips_rescue_without_previous_face() -> None:
    pipeline = _build_pipeline(face_anchor_model=FakeFadingFaceAnchorModel())
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    vehicle_bbox = BoundingBox(x_min=120, y_min=90, x_max=320, y_max=270)
    pipeline.face_anchor_model.index = 1
    roi, face, _conf, tags, _ratio = pipeline._resolve_driver_anchor("1", frame, vehicle_bbox)
    assert roi is None
    assert face is None
    assert "driver_face_rescued_low_confidence" not in tags


def test_offline_pipeline_keeps_single_face_via_edge_continuity() -> None:
    pipeline = _build_pipeline(face_anchor_model=FakeExitContinuityFaceAnchorModel())
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    first_roi, first_face, _conf, _tags, _ratio = pipeline._resolve_driver_anchor(
        "1", frame, BoundingBox(x_min=380, y_min=90, x_max=580, y_max=270)
    )
    assert first_roi is not None
    assert first_face is not None
    second_roi, second_face, _conf2, tags, _ratio2 = pipeline._resolve_driver_anchor(
        "1", frame, BoundingBox(x_min=440, y_min=90, x_max=640, y_max=270)
    )
    assert second_roi is not None
    assert second_face is not None
    assert "driver_face_selected_edge_continuity" in tags


def test_offline_pipeline_anchor_validity_trusts_confident_face_on_low_visibility() -> None:
    pipeline = _build_pipeline()
    roi = BoundingBox(x_min=10, y_min=10, x_max=50, y_max=50)
    assert pipeline._anchor_validity(roi, 1.0, None) == (True, None)
    valid, tag = pipeline._anchor_validity(roi, 0.7, 0.9)
    assert valid
    assert tag == "driver_face_low_visibility_override"
    valid, tag = pipeline._anchor_validity(roi, 0.7, 0.3)
    assert not valid
    assert tag is None
    assert pipeline._anchor_validity(None, 1.0, 0.9) == (False, None)


def test_offline_pipeline_rejects_low_face_anchor(tmp_path: Path) -> None:
    video_path = tmp_path / "video_low_face.mp4"
    _write_video(video_path)
    pipeline = _build_pipeline(
        face_anchor_model=FakeLowFaceAnchorModel(),
        sample_every_n_frames=1,
    )
    events, evidence = pipeline.process_video(video_path)
    assert events
    assert all(record.driver_roi_bbox is None for record in evidence)
    assert any("driver_face_rejected_low_position" in record.explanation_tags for record in evidence)


def test_offline_pipeline_drops_anchor_when_vehicle_exits_frame(tmp_path: Path) -> None:
    video_path = tmp_path / "video_exit_anchor.mp4"
    _write_video(video_path)
    pipeline = _build_pipeline(
        vehicle_detector=FakeEdgeExitVehicleDetector(),
        face_anchor_model=FakeFaceAnchorModel([True, False, False, False]),
        sample_every_n_frames=1,
    )
    events, evidence = pipeline.process_video(video_path)
    assert events
    assert any("driver_face_dropped_low_visibility" in record.explanation_tags for record in evidence)


def test_offline_pipeline_runs_supporting_models_on_reduced_cadence(tmp_path: Path) -> None:
    video_path = tmp_path / "video_supporting_cadence.mp4"
    _write_video(video_path, frame_count=18)
    face_orientation_model = CountingFaceOrientationModel()
    fatigue_model = CountingFatigueModel(0.4)
    pipeline = _build_pipeline(
        smoking_detector=FakeSmokingDetector("none"),
        phone_detector=FakePhoneDetector("none"),
        plate_detector=FakePlateDetector(enabled=False),
        qod_scorer=FakeNoQodScorer(),
        face_orientation_model=face_orientation_model,
        fatigue_model=fatigue_model,
        sample_every_n_frames=1,
        face_orientation_interval_frames=4,
        fatigue_interval_frames=3,
        new_track_boost_seconds=0.0,
        support_promotion_seconds=0.0,
    )
    events, evidence = pipeline.process_video(video_path)
    assert events
    assert face_orientation_model.calls < len(events)
    assert fatigue_model.calls < len(events)
    assert any("face_dir:sag" in record.explanation_tags for record in evidence)


def test_offline_pipeline_plate_lock_reduces_plate_and_ocr_calls(tmp_path: Path) -> None:
    video_path = tmp_path / "video_plate_lock.mp4"
    _write_video(video_path, frame_count=18)
    plate_detector = CountingPlateDetector()
    ocr_model = StableOCRModel()
    pipeline = _build_pipeline(
        smoking_detector=FakeSmokingDetector("none"),
        phone_detector=FakePhoneDetector("none"),
        qod_scorer=FakeNoQodScorer(),
        plate_detector=plate_detector,
        ocr_model=ocr_model,
        sample_every_n_frames=1,
        ocr_stride=1,
        plate_lock_window_frames=4,
        plate_lock_min_same_text_count=3,
        plate_lock_min_avg_confidence=0.85,
        plate_lock_min_bbox_iou=0.6,
        locked_plate_interval_frames=2,
        locked_ocr_interval_frames=4,
    )
    events, _evidence = pipeline.process_video(video_path)
    assert events
    assert plate_detector.calls < len(events)
    assert ocr_model.calls < len(events)
    assert any(event.plate_text == "34ABC123" for event in events)


def test_plate_metric_speed_keeps_detector_geometry_fresh_after_ocr_lock() -> None:
    pipeline = _build_pipeline()
    state = pipeline._plate_state("1")
    state.locked = True
    state.last_plate_bbox = BoundingBox(x_min=10, y_min=10, x_max=80, y_max=30)
    pipeline.locked_plate_interval_frames = 10

    assert pipeline._should_run_plate_detector(track_id="1", sample_count=2) is False

    pipeline.plate_metric_estimator = object()
    pipeline.plate_metric_accept_speed = True

    assert pipeline._should_run_plate_detector(track_id="1", sample_count=2) is True


def test_offline_pipeline_cabin_cache_reuses_labels_between_inference_steps(tmp_path: Path) -> None:
    video_path = tmp_path / "video_cabin_cache.mp4"
    _write_video(video_path, frame_count=18)
    cabin_detector = CountingCabinObjectDetector("always")
    pipeline = _build_pipeline(
        smoking_detector=FakeSmokingDetector("none"),
        phone_detector=FakePhoneDetector("none"),
        plate_detector=FakePlateDetector(enabled=False),
        qod_scorer=FakeNoQodScorer(),
        cabin_object_detector=cabin_detector,
        face_anchor_model=FakeFaceAnchorModel([False]),
        sample_every_n_frames=1,
        cabin_interval_frames=4,
        cabin_cache_ttl_seconds=5.0,
        new_track_boost_seconds=0.0,
        support_promotion_seconds=0.0,
    )
    events, evidence = pipeline.process_video(video_path)
    frames_with_cabin = sum(
        1
        for record in evidence
        if any(obj.label == "cabin:toy" for obj in record.supporting_objects_pre_qod)
    )
    assert events
    assert cabin_detector.calls < len(events)
    assert frames_with_cabin > cabin_detector.calls


def test_offline_pipeline_promotes_supporting_cadence_after_qod(tmp_path: Path) -> None:
    video_path = tmp_path / "video_support_promotion.mp4"
    _write_video(video_path, frame_count=18)
    baseline_orientation_model = CountingFaceOrientationModel()
    baseline_pipeline = _build_pipeline(
        smoking_detector=FakeSmokingDetector("none"),
        phone_detector=FakePhoneDetector("none"),
        plate_detector=FakePlateDetector(enabled=False),
        qod_scorer=FakeNoQodScorer(),
        face_orientation_model=baseline_orientation_model,
        sample_every_n_frames=1,
        face_orientation_interval_frames=6,
        face_orientation_promotion_interval_frames=2,
        new_track_boost_seconds=0.0,
        support_promotion_seconds=1.5,
    )
    baseline_pipeline.process_video(video_path)

    promoted_orientation_model = CountingFaceOrientationModel()
    promoted_pipeline = _build_pipeline(
        smoking_detector=FakeSmokingDetector("none"),
        phone_detector=FakePhoneDetector("always"),
        face_orientation_model=promoted_orientation_model,
        sample_every_n_frames=1,
        face_orientation_interval_frames=6,
        face_orientation_promotion_interval_frames=2,
        new_track_boost_seconds=0.0,
        support_promotion_seconds=1.5,
    )
    promoted_pipeline.process_video(video_path)

    assert promoted_pipeline.support_promotion_until
    assert promoted_orientation_model.calls > baseline_orientation_model.calls


def test_pipeline_suppresses_plate_metric_speed_above_configured_sanity_limit() -> None:
    class FakePlateMetricEstimator:
        enabled = True

        def update(self, *_args, **_kwargs):  # noqa: ANN002, ANN003
            return type("Result", (), {"speed_kmh": 42.0, "speed_kmh_max": 45.0})()

    pipeline = _build_pipeline(max_valid_speed_kmh=30.0)
    pipeline.plate_metric_estimator = FakePlateMetricEstimator()
    pipeline.plate_metric_accept_speed = True
    base_metrics = KinematicMetrics(
        valid=True,
        speed_valid=False,
        speed_status="plate_metric_unavailable",
        calibration_confidence=0.85,
        image_point=(10, 20),
        image_trail=[(10, 20)],
        world_point_m=(0.0, 5.0),
        heading_deg=0.0,
        speed_kmh=None,
        trajectory_reason=None,
    )
    metrics = pipeline._apply_plate_metric_speed(
        track_id="1",
        timestamp_ms=1000,
        plate_bbox=BoundingBox(x_min=3, y_min=12, x_max=12, y_max=16),
        source_frame=np.zeros((64, 64, 3), dtype=np.uint8),
        base_metrics=base_metrics,
    )

    assert metrics.valid is True
    assert metrics.speed_valid is False
    assert metrics.speed_status == "plate_metric_unavailable"
    assert metrics.speed_kmh is None
    assert metrics.speed_source is None


def test_plate_metric_uses_default_fov_when_auto_focal_is_rejected() -> None:
    pipeline = _build_pipeline(
        scene_calibration=offline_runner.SceneCalibration(
            ready=False,
            confidence=0.0,
            reason="no_scene_calibration",
            sampled_frames=0,
            track_point_count=0,
            stripe_count=0,
            focal_estimate={
                "accepted": False,
                "focal_px": None,
                "frame_width_px": 1280,
                "reason": "not_enough_line_families",
            },
        ),
        plate_metric_config={
            "enabled": True,
            "focal_px": None,
            "default_horizontal_fov_deg": 45.0,
            "auto_focal": {"enabled": True},
        },
    )

    assert pipeline.plate_metric_estimator is not None
    assert pipeline.plate_metric_estimator.enabled is True
    expected = (1280.0 * 0.5) / np.tan(np.deg2rad(45.0) * 0.5)
    assert pipeline.plate_metric_estimator._effective_focal(1280) == expected


def test_plate_metric_auto_focal_overrides_default_fov_when_accepted() -> None:
    pipeline = _build_pipeline(
        scene_calibration=offline_runner.SceneCalibration(
            ready=False,
            confidence=0.0,
            reason="no_scene_calibration",
            sampled_frames=0,
            track_point_count=0,
            stripe_count=0,
            focal_estimate={
                "accepted": True,
                "focal_px": 1100.0,
                "frame_width_px": 1280,
                "reason": "ok",
            },
        ),
        plate_metric_config={
            "enabled": True,
            "focal_px": None,
            "default_horizontal_fov_deg": 45.0,
            "auto_focal": {"enabled": True},
        },
    )

    assert pipeline.plate_metric_estimator is not None
    assert pipeline.plate_metric_estimator.focal_source == "auto_vp"
    assert pipeline.plate_metric_estimator._effective_focal(1280) == 1100.0


def test_plate_metric_uses_motorcycle_plate_width_from_vehicle_label() -> None:
    class FakePlateMetricEstimator:
        enabled = True

        def __init__(self) -> None:
            self.plate_widths: list[float | None] = []

        def update(self, *_args, **kwargs):  # noqa: ANN002, ANN003
            self.plate_widths.append(kwargs.get("plate_width_m"))
            return type("Result", (), {"speed_kmh": 10.0, "speed_kmh_max": 10.0})()

    estimator = FakePlateMetricEstimator()
    pipeline = _build_pipeline(max_valid_speed_kmh=30.0)
    pipeline.plate_metric_estimator = estimator
    pipeline.plate_metric_accept_speed = True
    pipeline.plate_metric_default_plate_width_m = 0.520
    pipeline.plate_metric_width_m_by_vehicle = {"motorcycle": 0.240}

    base_metrics = KinematicMetrics(
        valid=True,
        speed_valid=False,
        speed_status="plate_metric_unavailable",
        calibration_confidence=0.85,
        image_point=(10, 20),
        image_trail=[(10, 20)],
        world_point_m=(0.0, 5.0),
        heading_deg=0.0,
        speed_kmh=None,
        trajectory_reason=None,
    )
    metrics = pipeline._apply_plate_metric_speed(
        track_id="1",
        timestamp_ms=1000,
        plate_bbox=BoundingBox(x_min=3, y_min=12, x_max=80, y_max=30),
        source_frame=np.zeros((64, 128, 3), dtype=np.uint8),
        base_metrics=base_metrics,
        vehicle_label="motorcycle",
    )

    assert metrics.speed_valid is True
    assert estimator.plate_widths == [0.240]


def test_pipeline_suppresses_plate_metric_single_frame_spike_against_recent_track_speed() -> None:
    class FakePlateMetricEstimator:
        enabled = True

        def __init__(self) -> None:
            self.index = 0

        def update(self, *_args, **_kwargs):  # noqa: ANN002, ANN003
            values = [1.1, 1.2, 1.1, 1.2, 7.4]
            speed = values[min(self.index, len(values) - 1)]
            self.index += 1
            return type("Result", (), {"speed_kmh": speed, "speed_kmh_max": speed})()

    pipeline = _build_pipeline(max_valid_speed_kmh=30.0)
    pipeline.plate_metric_estimator = FakePlateMetricEstimator()
    pipeline.plate_metric_accept_speed = True
    metrics = None
    for timestamp_ms in [1000, 1100, 1200, 1300, 1400]:
        base_metrics = KinematicMetrics(
            valid=True,
            speed_valid=False,
            speed_status="plate_metric_unavailable",
            calibration_confidence=0.85,
            image_point=(10, 20),
            image_trail=[(10, 20)],
            world_point_m=(0.0, 5.0),
            heading_deg=0.0,
            speed_kmh=None,
            trajectory_reason=None,
        )
        metrics = pipeline._apply_plate_metric_speed(
            track_id="1",
            timestamp_ms=timestamp_ms,
            plate_bbox=BoundingBox(x_min=3, y_min=12, x_max=80, y_max=30),
            source_frame=np.zeros((64, 128, 3), dtype=np.uint8),
            base_metrics=base_metrics,
        )

    assert metrics is not None
    assert metrics.speed_valid is False
    assert metrics.speed_status == "plate_metric_spike"
    assert metrics.speed_kmh is None
    assert metrics.speed_source is None


def test_pipeline_suppresses_plate_metric_step_spike_before_it_seeds_history() -> None:
    class FakePlateMetricEstimator:
        enabled = True

        def __init__(self) -> None:
            self.index = 0

        def update(self, *_args, **_kwargs):  # noqa: ANN002, ANN003
            values = [7.5, 11.0, 8.7, 9.7, 14.6, 23.1]
            speed = values[min(self.index, len(values) - 1)]
            self.index += 1
            return type("Result", (), {"speed_kmh": speed, "speed_kmh_max": speed})()

    pipeline = _build_pipeline(max_valid_speed_kmh=60.0)
    pipeline.plate_metric_estimator = FakePlateMetricEstimator()
    pipeline.plate_metric_accept_speed = True
    metrics = None
    for timestamp_ms in [1000, 1100, 1200, 1300, 1400, 1500]:
        base_metrics = KinematicMetrics(
            valid=True,
            speed_valid=False,
            speed_status="plate_metric_unavailable",
            calibration_confidence=0.85,
            image_point=(10, 20),
            image_trail=[(10, 20)],
            world_point_m=(0.0, 5.0),
            heading_deg=0.0,
            speed_kmh=None,
            trajectory_reason=None,
        )
        metrics = pipeline._apply_plate_metric_speed(
            track_id="1",
            timestamp_ms=timestamp_ms,
            plate_bbox=BoundingBox(x_min=3, y_min=12, x_max=80, y_max=30),
            source_frame=np.zeros((64, 128, 3), dtype=np.uint8),
            base_metrics=base_metrics,
        )

    assert metrics is not None
    assert metrics.speed_valid is False
    assert metrics.speed_status == "plate_metric_spike"
    assert metrics.speed_kmh is None
    assert metrics.speed_source is None


def test_plate_metric_continuity_decays_last_valid_speed_when_plate_temporarily_unavailable() -> None:
    class FakePlateMetricEstimator:
        enabled = True

        def __init__(self) -> None:
            self.calls = 0

        def update(self, *_args, **_kwargs):  # noqa: ANN002, ANN003
            self.calls += 1
            if self.calls == 1:
                return type("Result", (), {"speed_kmh": 10.0, "speed_kmh_max": 10.0})()
            return None

    pipeline = _build_pipeline(max_valid_speed_kmh=30.0)
    pipeline.plate_metric_estimator = FakePlateMetricEstimator()
    pipeline.plate_metric_accept_speed = True
    pipeline.plate_metric_reuse_ttl_ms = 800.0
    pipeline.plate_metric_hold_ttl_ms = 5000.0
    pipeline.plate_metric_hold_decay_ms = 2000.0

    first_metrics = KinematicMetrics(
        valid=True,
        speed_valid=False,
        speed_status="plate_metric_unavailable",
        calibration_confidence=0.85,
        image_point=(10, 20),
        image_trail=[(10, 20)],
        world_point_m=(0.0, 5.0),
        heading_deg=0.0,
        speed_kmh=None,
        trajectory_reason=None,
    )
    first = pipeline._apply_plate_metric_speed(
        track_id="1",
        timestamp_ms=1000,
        plate_bbox=BoundingBox(x_min=3, y_min=12, x_max=80, y_max=30),
        source_frame=np.zeros((64, 128, 3), dtype=np.uint8),
        base_metrics=first_metrics,
    )
    assert first.speed_valid is True
    assert first.speed_kmh == 10.0
    assert first.speed_source == "plate_metric"

    held_metrics = KinematicMetrics(
        valid=True,
        speed_valid=False,
        speed_status="plate_metric_unavailable",
        calibration_confidence=0.85,
        image_point=(10, 20),
        image_trail=[(10, 20)],
        world_point_m=(0.0, 5.0),
        heading_deg=0.0,
        speed_kmh=None,
        trajectory_reason=None,
    )
    held = pipeline._apply_plate_metric_speed(
        track_id="1",
        timestamp_ms=3000,
        plate_bbox=None,
        source_frame=np.zeros((64, 128, 3), dtype=np.uint8),
        base_metrics=held_metrics,
    )
    assert held.speed_valid is True
    assert held.speed_source == "plate_metric_hold"
    assert held.speed_status == "valid"
    assert held.speed_kmh == 4.0

    expired_metrics = KinematicMetrics(
        valid=True,
        speed_valid=False,
        speed_status="plate_metric_unavailable",
        calibration_confidence=0.85,
        image_point=(10, 20),
        image_trail=[(10, 20)],
        world_point_m=(0.0, 5.0),
        heading_deg=0.0,
        speed_kmh=None,
        trajectory_reason=None,
    )
    expired = pipeline._apply_plate_metric_speed(
        track_id="1",
        timestamp_ms=7000,
        plate_bbox=None,
        source_frame=np.zeros((64, 128, 3), dtype=np.uint8),
        base_metrics=expired_metrics,
    )
    assert expired.speed_valid is False
    assert expired.speed_status == "plate_metric_unavailable"
    assert expired.speed_kmh is None
    assert expired.speed_source is None


class FakeRoadPlaneCalibration:
    def __init__(self, *, confidence: float = 0.9) -> None:
        self.ready = True
        self.confidence = confidence
        self.track_longitudinal_min_m = None
        self.track_longitudinal_max_m = None
        self.track_lateral_min_m = None
        self.track_lateral_max_m = None

    def project_ground_point(self, image_point: tuple[float, float]) -> tuple[float, float]:
        return (float(image_point[0]) * 0.1, float(image_point[1]) * 0.1)


def test_road_plane_track_speed_fills_when_plate_metric_unavailable() -> None:
    pipeline = _build_pipeline()
    pipeline.scene_calibration = FakeRoadPlaneCalibration(confidence=0.9)

    metrics = None
    for timestamp_ms, y_max in [(1000, 100), (1300, 107), (1600, 114)]:
        base_metrics = pipeline._predict_kinematics(
            track_id="1",
            vehicle_bbox=BoundingBox(x_min=10, y_min=40, x_max=50, y_max=y_max),
            timestamp_ms=timestamp_ms,
        )
        metrics = pipeline._apply_road_plane_track_speed(track_id="1", base_metrics=base_metrics)

    assert metrics is not None
    assert metrics.speed_valid is True
    assert metrics.speed_status == "valid"
    assert metrics.speed_source == "road_plane_track"
    assert metrics.speed_kmh is not None
    assert abs(metrics.speed_kmh - 8.4) < 0.2


def test_road_plane_track_speed_waits_and_stays_off_after_plate_metric_seen() -> None:
    pipeline = _build_pipeline()
    pipeline.scene_calibration = FakeRoadPlaneCalibration(confidence=0.9)
    pipeline.road_plane_fallback_after_no_plate_ms = 1200.0

    metrics = None
    for timestamp_ms, y_max in [(1000, 100), (1300, 107), (1600, 114)]:
        base_metrics = pipeline._predict_kinematics(
            track_id="1",
            vehicle_bbox=BoundingBox(x_min=10, y_min=40, x_max=50, y_max=y_max),
            timestamp_ms=timestamp_ms,
        )
        metrics = pipeline._apply_road_plane_track_speed(track_id="1", base_metrics=base_metrics)

    assert metrics is not None
    assert metrics.speed_valid is False
    assert metrics.speed_status == "road_plane_waiting_for_plate"

    pipeline._plate_metric_seen_tracks.add("1")
    for timestamp_ms, y_max in [(2300, 121), (2600, 128), (2900, 135)]:
        base_metrics = pipeline._predict_kinematics(
            track_id="1",
            vehicle_bbox=BoundingBox(x_min=10, y_min=40, x_max=50, y_max=y_max),
            timestamp_ms=timestamp_ms,
        )
        metrics = pipeline._apply_road_plane_track_speed(track_id="1", base_metrics=base_metrics)

    assert metrics is not None
    assert metrics.speed_valid is False
    assert metrics.speed_status == "plate_metric_preferred"
    assert metrics.speed_kmh is None
    assert metrics.speed_source is None


def test_road_plane_track_speed_stays_off_after_plate_observed_even_without_valid_speed() -> None:
    pipeline = _build_pipeline()
    pipeline.scene_calibration = FakeRoadPlaneCalibration(confidence=0.9)
    pipeline.road_plane_fallback_after_no_plate_ms = 0.0
    pipeline._plate_observed_tracks.add("1")

    metrics = None
    for timestamp_ms, y_max in [(1000, 100), (1300, 107), (1600, 114)]:
        base_metrics = pipeline._predict_kinematics(
            track_id="1",
            vehicle_bbox=BoundingBox(x_min=10, y_min=40, x_max=50, y_max=y_max),
            timestamp_ms=timestamp_ms,
        )
        metrics = pipeline._apply_road_plane_track_speed(track_id="1", base_metrics=base_metrics)

    assert metrics is not None
    assert metrics.speed_valid is False
    assert metrics.speed_status == "plate_metric_preferred"
    assert metrics.speed_kmh is None
    assert metrics.speed_source is None


def test_road_plane_track_speed_fails_closed_on_low_calibration_confidence() -> None:
    pipeline = _build_pipeline()
    pipeline.scene_calibration = FakeRoadPlaneCalibration(confidence=0.2)

    metrics = None
    for timestamp_ms, y_max in [(1000, 100), (1300, 107), (1600, 114)]:
        base_metrics = pipeline._predict_kinematics(
            track_id="1",
            vehicle_bbox=BoundingBox(x_min=10, y_min=40, x_max=50, y_max=y_max),
            timestamp_ms=timestamp_ms,
        )
        metrics = pipeline._apply_road_plane_track_speed(track_id="1", base_metrics=base_metrics)

    assert metrics is not None
    assert metrics.speed_valid is False
    assert metrics.speed_status == "road_plane_low_calibration"
    assert metrics.speed_kmh is None
    assert metrics.speed_source is None


def test_road_plane_track_speed_fails_closed_when_vehicle_is_edge_clipped() -> None:
    pipeline = _build_pipeline()
    pipeline.scene_calibration = FakeRoadPlaneCalibration(confidence=0.9)

    metrics = None
    for timestamp_ms, x_min in [(1000, 20), (1300, 10), (1600, 0)]:
        base_metrics = pipeline._predict_kinematics(
            track_id="1",
            vehicle_bbox=BoundingBox(x_min=x_min, y_min=40, x_max=80, y_max=120),
            timestamp_ms=timestamp_ms,
        )
        metrics = pipeline._apply_road_plane_track_speed(track_id="1", base_metrics=base_metrics)

    assert metrics is not None
    assert metrics.speed_valid is False
    assert metrics.speed_status == "suppressed_exiting_frame"
    assert metrics.speed_kmh is None
    assert metrics.speed_source is None


def test_side_profile_metric_speed_fills_for_plate_missing_side_pass() -> None:
    pipeline = _build_pipeline(max_valid_speed_kmh=30.0)
    pipeline.side_profile_metric_enabled = True
    pipeline.side_profile_min_observations = 3
    pipeline.side_profile_min_duration_ms = 250.0
    pipeline.side_profile_window_ms = 1500.0
    pipeline.side_profile_min_displacement_car_lengths = 0.30
    pipeline.side_profile_vehicle_lengths_m = {"car": 4.5}
    pipeline.side_profile_background_gray = np.zeros((360, 640), dtype=np.uint8)

    metrics = None
    side_pass_boxes = [
        (1000, BoundingBox(x_min=180, y_min=140, x_max=225, y_max=190), BoundingBox(x_min=150, y_min=120, x_max=250, y_max=200)),
        (1500, BoundingBox(x_min=220, y_min=140, x_max=265, y_max=190), BoundingBox(x_min=190, y_min=120, x_max=290, y_max=200)),
        (2000, BoundingBox(x_min=260, y_min=140, x_max=305, y_max=190), BoundingBox(x_min=230, y_min=120, x_max=330, y_max=200)),
    ]
    for timestamp_ms, bbox, motion_bbox in side_pass_boxes:
        frame = np.zeros((360, 640, 3), dtype=np.uint8)
        frame[motion_bbox.y_min:motion_bbox.y_max, motion_bbox.x_min:motion_bbox.x_max] = 255
        base_metrics = KinematicMetrics(
            valid=False,
            speed_valid=False,
            speed_status="suppressed_low_calibration",
            calibration_confidence=0.0,
            image_point=((bbox.x_min + bbox.x_max) // 2, bbox.y_max),
            image_trail=[],
            world_point_m=None,
            heading_deg=None,
            speed_kmh=None,
            trajectory_reason="low_calibration",
        )
        metrics = pipeline._apply_side_profile_metric_speed(
            track_id="1",
            timestamp_ms=timestamp_ms,
            vehicle_bbox=bbox,
            base_metrics=base_metrics,
            vehicle_label="car",
            frame_shape=frame.shape,
            source_frame=frame,
        )

    assert metrics is not None
    assert metrics.speed_valid is True
    assert metrics.speed_status == "valid"
    assert metrics.speed_source == "side_profile_metric"
    assert metrics.speed_kmh is not None
    assert abs(metrics.speed_kmh - 12.96) < 0.2


def test_side_profile_metric_speed_stays_off_after_plate_observed() -> None:
    pipeline = _build_pipeline()
    pipeline.side_profile_metric_enabled = True
    pipeline._plate_observed_tracks.add("1")

    bbox = BoundingBox(x_min=100, y_min=80, x_max=360, y_max=220)
    base_metrics = KinematicMetrics(
        valid=False,
        speed_valid=False,
        speed_status="suppressed_low_calibration",
        calibration_confidence=0.0,
        image_point=(230, 220),
        image_trail=[],
        world_point_m=None,
        heading_deg=None,
        speed_kmh=None,
        trajectory_reason="low_calibration",
    )

    metrics = pipeline._apply_side_profile_metric_speed(
        track_id="1",
        timestamp_ms=1000,
        vehicle_bbox=bbox,
        base_metrics=base_metrics,
        vehicle_label="car",
        frame_shape=(360, 640, 3),
    )

    assert metrics.speed_valid is False
    assert metrics.speed_status == "plate_metric_preferred"
    assert metrics.speed_kmh is None
    assert metrics.speed_source is None


def test_side_profile_metric_speed_fails_closed_for_non_side_profile() -> None:
    pipeline = _build_pipeline()
    pipeline.side_profile_metric_enabled = True
    pipeline.side_profile_min_observations = 3
    pipeline.side_profile_window_ms = 1500.0
    pipeline.side_profile_background_gray = np.zeros((720, 1280), dtype=np.uint8)

    metrics = None
    front_like_boxes = [
        (1000, BoundingBox(x_min=280, y_min=120, x_max=390, y_max=320)),
        (1150, BoundingBox(x_min=285, y_min=115, x_max=405, y_max=340)),
        (1300, BoundingBox(x_min=290, y_min=110, x_max=420, y_max=365)),
    ]
    for timestamp_ms, bbox in front_like_boxes:
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        frame[max(0, bbox.y_min - 20):min(frame.shape[0], bbox.y_max + 20), max(0, bbox.x_min - 50):min(frame.shape[1], bbox.x_max + 80)] = 255
        base_metrics = KinematicMetrics(
            valid=False,
            speed_valid=False,
            speed_status="suppressed_low_calibration",
            calibration_confidence=0.0,
            image_point=((bbox.x_min + bbox.x_max) // 2, bbox.y_max),
            image_trail=[],
            world_point_m=None,
            heading_deg=None,
            speed_kmh=None,
            trajectory_reason="low_calibration",
        )
        metrics = pipeline._apply_side_profile_metric_speed(
            track_id="1",
            timestamp_ms=timestamp_ms,
            vehicle_bbox=bbox,
            base_metrics=base_metrics,
            vehicle_label="car",
            frame_shape=frame.shape,
            source_frame=frame,
        )

    assert metrics is not None
    assert metrics.speed_valid is False
    assert metrics.speed_status == "side_profile_not_side_view"
    assert metrics.speed_kmh is None
    assert metrics.speed_source is None


def test_draw_annotation_hides_low_calibration_hud_when_metric_speed_is_valid(monkeypatch) -> None:
    pipeline = _build_pipeline()
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    track = Track(
        track_id="1",
        bbox=BoundingBox(x_min=100, y_min=120, x_max=340, y_max=240),
        center_x=220.0,
        center_y=180.0,
        state="active_moving",
        vehicle_label="car",
    )
    metrics = KinematicMetrics(
        valid=False,
        speed_valid=True,
        speed_status="valid",
        calibration_confidence=0.0,
        image_point=(220, 240),
        image_trail=[(340, 240), (220, 240), (100, 240)],
        world_point_m=None,
        heading_deg=None,
        speed_kmh=63.8,
        speed_source="side_profile_metric",
        trajectory_reason="low_calibration",
    )
    drawn_text: list[str] = []
    original_put_text = cv2.putText

    def recording_put_text(image, text, *args, **kwargs):  # noqa: ANN001
        drawn_text.append(str(text))
        return original_put_text(image, text, *args, **kwargs)

    monkeypatch.setattr(cv2, "putText", recording_put_text)

    pipeline._draw_annotation(
        frame,
        visible_tracks=[track],
        frame_events={},
        driver_roi_by_track={},
        face_anchor_by_track={},
        face_anchor_conf_by_track={},
        plate_conf_by_track={},
        supporting_objects_by_track={},
        explanation_tags_by_track={},
        kinematics_by_track={"1": metrics},
    )

    assert any("side_profile_metric" in text for text in drawn_text)
    assert "speed:suppressed_low_calibration" not in drawn_text


def test_run_offline_pipeline_writes_outputs_without_model_weights(monkeypatch, tmp_path: Path) -> None:  # noqa: ANN001
    video_path = tmp_path / "video.mp4"
    _write_video(video_path)
    output_dir = tmp_path / "output"

    class FakeBundle:
        def __init__(self) -> None:
            self.config = offline_runner.load_yaml(Path("configs/runtime.yaml"))

        def __getattr__(self, _name: str):  # noqa: ANN202
            return None

    class FakeModelCache:
        def get_bundle(self, _config_path: Path) -> FakeBundle:
            return FakeBundle()

    class FakePipeline:
        def __init__(self, **kwargs) -> None:  # noqa: ANN003
            self.scene_calibration = kwargs["scene_calibration"]
            self.fatigue_metrics: list[dict[str, object]] = []
            self.trajectory_metrics: list[dict[str, object]] = []
            self.speed_metrics: list[dict[str, object]] = []
            self.annotated_frames: list[np.ndarray] = []
            self.annotated_fps = 10.0

        def process_video(self, *_args, **_kwargs):  # noqa: ANN002, ANN003, ANN201
            return [], []

    def fake_write_annotated_video(path: Path, *_args, **_kwargs) -> None:  # noqa: ANN002, ANN003
        path.write_bytes(b"")

    monkeypatch.setattr(offline_runner, "OfflinePipeline", FakePipeline)
    monkeypatch.setattr(offline_runner, "write_annotated_video", fake_write_annotated_video)
    run_offline_pipeline(
        video_path,
        Path("configs/runtime.yaml"),
        output_dir,
        model_cache=FakeModelCache(),
        calibration_mode="none",
    )
    assert (output_dir / "events.jsonl").exists()
    assert (output_dir / "evidence.jsonl").exists()
    assert (output_dir / "annotated.mp4").exists()
    assert (output_dir / "fatigue_metrics.jsonl").exists()
    assert (output_dir / "scene_geometry.json").exists()
    assert (output_dir / "trajectory_metrics.jsonl").exists()
    assert (output_dir / "speed_metrics.jsonl").exists()


def test_runtime_model_cache_reuses_heavy_models_and_scene_calibration(monkeypatch, tmp_path: Path) -> None:
    calls = Counter()
    pipelines: list[object] = []

    class FakeCalibration:
        def to_dict(self) -> dict[str, object]:
            return {"ready": True, "confidence": 0.9, "reason": "test"}

    class FakeQodScorer:
        def __init__(self, _config_path: str) -> None:
            calls["QodScorer"] += 1

    class FakeModel:
        def __init__(self, *args, **kwargs) -> None:  # noqa: ANN002, ANN003
            calls[type(self).__name__] += 1

    class FakePipeline:
        def __init__(self, **kwargs) -> None:  # noqa: ANN003
            self.kwargs = kwargs
            self.scene_calibration = kwargs["scene_calibration"]
            self.fatigue_metrics = []
            self.trajectory_metrics = []
            self.speed_metrics = []
            self.annotated_frames = []
            pipelines.append(self)

        def process_video(self, *_args, **_kwargs):  # noqa: ANN002, ANN003
            return [], []

    def fake_config(_path: Path) -> dict[str, object]:
        model_path = tmp_path / "model.pt"
        model_path.write_bytes(b"model")
        return {
            "version": "test",
            "tracker_backend": "bytetrack",
            "ocr_backend": "paddleocr_onnx",
            "qod_config": "qod.yaml",
            "pipeline": {
                "sample_every_n_frames": 4,
                "max_analyzed_tracks_per_frame": 1,
                "ocr_stride": 1,
                "low_quality": {"width": 320, "height": 180},
                "high_quality": {"width": 640, "height": 360},
            },
            "vehicle_detector": {"model_path": str(model_path), "score_threshold": 0.1, "class_names": ["car"], "image_size": 320},
            "plate_detector": {"model_path": str(model_path), "score_threshold": 0.1, "image_size": 320},
            "driver_anchor": {
                "model_path": str(model_path),
                "min_confidence": 0.1,
                "image_size": 320,
                "hold_frames": 1,
                "min_vehicle_visible_ratio": 0.0,
                "face_search_top_offset_ratio": 0.0,
                "face_search_height_ratio": 0.5,
                "face_search_side_margin_ratio": 0.0,
                "min_face_area_ratio": 0.0,
                "max_face_center_y_ratio": 1.0,
                "exit_edge_margin_ratio": 0.0,
                "exit_previous_iou_min": 0.0,
                "min_single_face_right_ratio": 0.0,
                "previous_face_keep_iou_min": 0.0,
                "max_face_jump_x_ratio": 1.0,
                "max_face_jump_y_ratio": 1.0,
                "selection_weights": {"right_bias": 0.0, "previous_iou": 0.0, "face_size": 0.0, "upper_position": 0.0},
                "action_zone": {"width_multiplier": 1.0, "height_multiplier": 1.0, "vertical_shift": 0.0},
            },
            "face_orientation": {"face_expand_ratio": 0.2, "yaw_front_threshold_deg": 30.0},
            "fatigue": {
                "model_path": str(model_path),
                "face_expand_ratio": 0.2,
                "min_face_detection_confidence": 0.1,
                "min_face_presence_confidence": 0.1,
                "min_tracking_confidence": 0.1,
                "eye_closed_threshold": 0.5,
                "perclos_window_seconds": 1.0,
                "yellow_perclos_threshold": 0.3,
                "red_perclos_threshold": 0.5,
                "yellow_closure_ms": 600,
                "red_closure_ms": 800,
            },
            "scene_geometry": {"calibration_bootstrap_frames": 2, "min_calibration_confidence": 0.1},
            "kinematics": {
                "trajectory_history_frames": 3,
                "speed_window_frames": 3,
                "contact_point_window_frames": 3,
            },
            "supporting_schedule": {
                "face_orientation_interval_frames": 6,
                "face_orientation_promotion_interval_frames": 2,
                "fatigue_interval_frames": 3,
                "fatigue_promotion_interval_frames": 1,
                "cabin_interval_frames": 8,
                "cabin_promotion_interval_frames": 4,
                "support_promotion_seconds": 1.5,
                "new_track_boost_seconds": 1.0,
                "cabin_cache_ttl_seconds": 0.6,
                "cabin_cache_max_vehicle_area_ratio": 2.25,
            },
            "plate_schedule": {
                "lock_window_frames": 4,
                "lock_min_same_text_count": 3,
                "lock_min_avg_confidence": 0.85,
                "lock_min_bbox_iou": 0.6,
                "unlock_min_confidence": 0.7,
                "locked_plate_interval_frames": 2,
                "locked_ocr_interval_frames": 4,
            },
            "phone_detector": {"model_path": str(model_path), "score_threshold": 0.1, "image_size": 320, "class_name": "cell phone", "required_hits": 1, "window_frames": 1},
            "smoking_detector": {"model_path": str(model_path), "score_threshold": 0.1, "image_size": 320, "required_hits": 1, "window_frames": 1, "roi_hold_frames": 0},
            "cabin_object_detector": {"model_path": str(model_path), "prompts": ["toy"], "score_threshold": 0.1, "image_size": 320, "exclusion_iou_threshold": 0.1},
            "ocr_consensus": {
                "allowlist": "",
                "min_text_length": 1,
                "max_text_length": 12,
                "min_confidence": 0.1,
                "bbox_expand_ratio": 0.1,
                "clahe_clip_limit": 2.0,
                "bilateral_diameter": 3,
                "upscale_factor": 1.0,
                "det_model_path": str(model_path),
                "rec_model_path": str(model_path),
                "rec_char_dict_path": str(model_path),
                "window_frames": 3,
            },
            "tracker": {
                "track_high_thresh": 0.5,
                "track_low_thresh": 0.1,
                "new_track_thresh": 0.6,
                "match_thresh": 0.8,
                "track_buffer": 30,
                "max_candidates_per_frame": 1,
                "min_vehicle_area_ratio": 0.0,
                "motion_window_frames": 3,
                "activation_displacement_px": 1.0,
                "activation_velocity_px": 1.0,
                "stationary_displacement_px": 1.0,
                "warmup_hits": 1,
                "lost_ttl_frames": 3,
                "active_hold_stationary_frames": 3,
                "weights": {"motion": 1.0},
            },
            "debug": {"enabled": False, "overlay": {"draw_driver_roi": False, "draw_inset": False}},
            "derived_label_rules": {"dangerous_driving_speed_threshold_kmh": 12.0},
        }

    monkeypatch.setattr(offline_runner, "load_project_env", lambda _root: None)
    monkeypatch.setattr(offline_runner, "load_yaml", fake_config)
    monkeypatch.setattr(offline_runner, "QodScorer", FakeQodScorer)
    monkeypatch.setattr(offline_runner, "DetectorModel", type("DetectorModel", (FakeModel,), {}))
    monkeypatch.setattr(offline_runner, "PlateDetectorModel", type("PlateDetectorModel", (FakeModel,), {}))
    monkeypatch.setattr(offline_runner, "FaceAnchorModel", type("FaceAnchorModel", (FakeModel,), {}))
    monkeypatch.setattr(offline_runner, "PhoneDetectorModel", type("PhoneDetectorModel", (FakeModel,), {}))
    monkeypatch.setattr(offline_runner, "LocalSmokingDetectorModel", type("LocalSmokingDetectorModel", (FakeModel,), {}))
    monkeypatch.setattr(offline_runner, "YoloWorldCabinObjectModel", type("YoloWorldCabinObjectModel", (FakeModel,), {}))
    monkeypatch.setattr(offline_runner, "SixDRepNetFaceOrientationModel", type("SixDRepNetFaceOrientationModel", (FakeModel,), {}))
    monkeypatch.setattr(offline_runner, "MediaPipeFaceFatigueModel", type("MediaPipeFaceFatigueModel", (FakeModel,), {}))
    monkeypatch.setattr(offline_runner, "PaddleOCROnnxModel", type("PaddleOCROnnxModel", (FakeModel,), {}))
    monkeypatch.setattr(offline_runner, "bootstrap_scene_calibration", lambda **_kwargs: calls.update({"bootstrap": 1}) or FakeCalibration())
    monkeypatch.setattr(offline_runner, "OfflinePipeline", FakePipeline)

    video_path = tmp_path / "video.mp4"
    video_path.write_bytes(b"video")
    cache = RuntimeModelCache(project_root=tmp_path, config_path=Path("runtime.yaml"))

    run_offline_pipeline(video_path, Path("runtime.yaml"), tmp_path / "out1", model_cache=cache, write_annotated=False)
    run_offline_pipeline(video_path, Path("runtime.yaml"), tmp_path / "out2", model_cache=cache, write_annotated=False)

    assert calls["DetectorModel"] == 1
    assert calls["PlateDetectorModel"] == 1
    assert calls["PaddleOCROnnxModel"] == 1
    assert calls["MediaPipeFaceFatigueModel"] == 1
    assert calls["bootstrap"] == 1
    assert len(pipelines) == 2
    assert pipelines[0] is not pipelines[1]
    assert pipelines[0].kwargs["vehicle_detector"] is pipelines[1].kwargs["vehicle_detector"]
    assert pipelines[0].kwargs["scene_calibration"] is pipelines[1].kwargs["scene_calibration"]


def test_live_replay_does_not_block_on_scene_calibration(monkeypatch, tmp_path: Path) -> None:
    calls = Counter()
    pipelines: list[object] = []

    class FakeQodScorer:
        def __init__(self, _config_path: str) -> None:
            pass

    class FakeModel:
        def __init__(self, *args, **kwargs) -> None:  # noqa: ANN002, ANN003
            pass

    class FakePipeline:
        def __init__(self, **kwargs) -> None:  # noqa: ANN003
            self.kwargs = kwargs
            self.scene_calibration = kwargs["scene_calibration"]
            self.fatigue_metrics = []
            self.trajectory_metrics = []
            self.speed_metrics = []
            self.annotated_frames = []
            pipelines.append(self)

        def process_video(self, *_args, **_kwargs):  # noqa: ANN002, ANN003
            return [], []

    base_test = test_runtime_model_cache_reuses_heavy_models_and_scene_calibration
    # Reuse the rich fake config from the blocking cache test by patching the same
    # constructors through a tiny local setup.
    model_path = tmp_path / "model.pt"
    model_path.write_bytes(b"model")

    def fake_config(_path: Path) -> dict[str, object]:
        config_path = Path("configs/runtime.yaml")
        config = offline_runner.load_yaml.__wrapped__(config_path) if hasattr(offline_runner.load_yaml, "__wrapped__") else None
        if config is not None:
            return config
        return {
            "version": "test",
            "tracker_backend": "bytetrack",
            "ocr_backend": "paddleocr_onnx",
            "qod_config": "qod.yaml",
            "pipeline": {"sample_every_n_frames": 4, "max_analyzed_tracks_per_frame": 1, "ocr_stride": 1, "low_quality": {"width": 320, "height": 180}, "high_quality": {"width": 640, "height": 360}},
            "vehicle_detector": {"model_path": str(model_path), "score_threshold": 0.1, "class_names": ["car"], "image_size": 320},
            "plate_detector": {"model_path": str(model_path), "score_threshold": 0.1, "image_size": 320},
            "driver_anchor": {"model_path": str(model_path), "min_confidence": 0.1, "image_size": 320, "hold_frames": 1, "min_vehicle_visible_ratio": 0.0, "face_search_top_offset_ratio": 0.0, "face_search_height_ratio": 0.5, "face_search_side_margin_ratio": 0.0, "min_face_area_ratio": 0.0, "max_face_center_y_ratio": 1.0, "exit_edge_margin_ratio": 0.0, "exit_previous_iou_min": 0.0, "min_single_face_right_ratio": 0.0, "previous_face_keep_iou_min": 0.0, "max_face_jump_x_ratio": 1.0, "max_face_jump_y_ratio": 1.0, "selection_weights": {"right_bias": 0.0, "previous_iou": 0.0, "face_size": 0.0, "upper_position": 0.0}, "action_zone": {"width_multiplier": 1.0, "height_multiplier": 1.0, "vertical_shift": 0.0}},
            "face_orientation": {"face_expand_ratio": 0.2, "yaw_front_threshold_deg": 30.0},
            "fatigue": {"model_path": str(model_path), "face_expand_ratio": 0.2, "min_face_detection_confidence": 0.1, "min_face_presence_confidence": 0.1, "min_tracking_confidence": 0.1, "eye_closed_threshold": 0.5, "perclos_window_seconds": 1.0, "yellow_perclos_threshold": 0.3, "red_perclos_threshold": 0.5, "yellow_closure_ms": 600, "red_closure_ms": 800},
            "scene_geometry": {"calibration_bootstrap_frames": 2, "min_calibration_confidence": 0.1},
            "kinematics": {"trajectory_history_frames": 3, "speed_window_frames": 3, "contact_point_window_frames": 3},
            "supporting_schedule": {"face_orientation_interval_frames": 6, "face_orientation_promotion_interval_frames": 2, "fatigue_interval_frames": 3, "fatigue_promotion_interval_frames": 1, "cabin_interval_frames": 8, "cabin_promotion_interval_frames": 4, "support_promotion_seconds": 1.5, "new_track_boost_seconds": 1.0, "cabin_cache_ttl_seconds": 0.6, "cabin_cache_max_vehicle_area_ratio": 2.25},
            "plate_schedule": {"lock_window_frames": 4, "lock_min_same_text_count": 3, "lock_min_avg_confidence": 0.85, "lock_min_bbox_iou": 0.6, "unlock_min_confidence": 0.7, "locked_plate_interval_frames": 2, "locked_ocr_interval_frames": 4},
            "phone_detector": {"model_path": str(model_path), "score_threshold": 0.1, "image_size": 320, "class_name": "cell phone", "required_hits": 1, "window_frames": 1},
            "smoking_detector": {"model_path": str(model_path), "score_threshold": 0.1, "image_size": 320, "required_hits": 1, "window_frames": 1, "roi_hold_frames": 0},
            "cabin_object_detector": {"model_path": str(model_path), "prompts": ["toy"], "score_threshold": 0.1, "image_size": 320, "exclusion_iou_threshold": 0.1},
            "ocr_consensus": {"allowlist": "", "min_text_length": 1, "max_text_length": 12, "min_confidence": 0.1, "bbox_expand_ratio": 0.1, "clahe_clip_limit": 2.0, "bilateral_diameter": 3, "upscale_factor": 1.0, "det_model_path": str(model_path), "rec_model_path": str(model_path), "rec_char_dict_path": str(model_path), "window_frames": 3},
            "tracker": {"track_high_thresh": 0.5, "track_low_thresh": 0.1, "new_track_thresh": 0.6, "match_thresh": 0.8, "track_buffer": 30, "max_candidates_per_frame": 1, "min_vehicle_area_ratio": 0.0, "motion_window_frames": 3, "activation_displacement_px": 1.0, "activation_velocity_px": 1.0, "stationary_displacement_px": 1.0, "warmup_hits": 1, "lost_ttl_frames": 3, "active_hold_stationary_frames": 3, "weights": {"motion": 1.0}},
            "debug": {"enabled": False, "overlay": {"draw_driver_roi": False, "draw_inset": False}},
            "derived_label_rules": {"dangerous_driving_speed_threshold_kmh": 12.0},
        }

    monkeypatch.setattr(offline_runner, "load_project_env", lambda _root: None)
    monkeypatch.setattr(offline_runner, "load_yaml", fake_config)
    monkeypatch.setattr(offline_runner, "QodScorer", FakeQodScorer)
    for name in ["DetectorModel", "PlateDetectorModel", "FaceAnchorModel", "PhoneDetectorModel", "LocalSmokingDetectorModel", "YoloWorldCabinObjectModel", "SixDRepNetFaceOrientationModel", "MediaPipeFaceFatigueModel", "PaddleOCROnnxModel"]:
        monkeypatch.setattr(offline_runner, name, type(name, (FakeModel,), {}))
    monkeypatch.setattr(offline_runner, "bootstrap_scene_calibration", lambda **_kwargs: calls.update({"bootstrap": 1}))
    monkeypatch.setattr(offline_runner, "OfflinePipeline", FakePipeline)

    video_path = tmp_path / "video.mp4"
    video_path.write_bytes(b"video")
    run_live_replay_pipeline(video_path, Path("runtime.yaml"), tmp_path / "live-out", model_cache=RuntimeModelCache(project_root=tmp_path, config_path=Path("runtime.yaml")))

    assert calls["bootstrap"] == 0
    assert pipelines
    assert pipelines[0].kwargs["scene_calibration"].ready is False
    assert pipelines[0].kwargs["scene_calibration"].reason == "calibration_warming_up"
    assert pipelines[0].kwargs["enable_async_scene_calibration"] is True


def test_live_async_scene_calibration_installs_without_blocking_hot_path(monkeypatch, tmp_path: Path) -> None:
    class FakeLiveCalibration:
        ready = True
        confidence = 0.92
        reason = "ok"
        sampled_frames = 2
        track_point_count = 2
        stripe_count = 2
        track_lateral_min_m = None
        track_lateral_max_m = None
        track_longitudinal_min_m = 0.0
        track_longitudinal_max_m = 9.0
        stripe_direction = None
        frame_shape = (360, 640)

        def to_dict(self) -> dict[str, object]:
            return {"ready": self.ready, "confidence": self.confidence, "reason": self.reason}

        def project_ground_point(self, image_point: tuple[float, float]) -> tuple[float, float]:
            return (0.0, float(image_point[1]) / 10.0)

    class FakeLiveBootstrap:
        instances: list["FakeLiveBootstrap"] = []

        def __init__(self, *, calibration_bootstrap_frames: int, vehicle_mask_expand_px: int = 40) -> None:
            self.calibration_bootstrap_frames = calibration_bootstrap_frames
            self.vehicle_mask_expand_px = vehicle_mask_expand_px
            self.sampled_frames = 0
            FakeLiveBootstrap.instances.append(self)

        def add_sample(self, _frame, visible_tracks) -> None:  # noqa: ANN001
            assert visible_tracks
            self.sampled_frames += 1

        def finalize(self, *, min_calibration_confidence: float, use_globustvp: bool = True):  # noqa: ANN001
            assert min_calibration_confidence == 0.1
            assert use_globustvp is False
            return FakeLiveCalibration()

    monkeypatch.setattr(offline_runner, "SceneGeometryBootstrapV2", FakeLiveBootstrap)

    video_path = tmp_path / "live.mp4"
    _write_video(video_path, frame_count=12)
    pipeline = _build_pipeline(
        smoking_detector=FakeSmokingDetector("none"),
        phone_detector=FakePhoneDetector("none"),
        qod_scorer=FakeNoQodScorer(),
        debug_enabled=False,
        enable_async_scene_calibration=True,
        async_scene_calibration_bootstrap_frames=2,
        async_scene_min_calibration_confidence=0.1,
        sample_every_n_frames=1,
    )
    pipeline.process_video(video_path)
    if pipeline._async_scene_worker is not None:
        pipeline._async_scene_worker.join(timeout=1.0)
    pipeline._poll_async_scene_calibration()

    assert len(FakeLiveBootstrap.instances) >= 2
    assert FakeLiveBootstrap.instances[0].sampled_frames >= 2
    assert pipeline.scene_calibration.ready is True
    assert pipeline.async_scene_calibration_enabled is False
    assert pipeline.pending_contact_history
    assert pipeline.kinematics_state


def test_write_annotated_video_creates_mp4(tmp_path: Path) -> None:
    frames = [np.zeros((360, 640, 3), dtype=np.uint8) for _ in range(3)]
    output_path = tmp_path / "annotated.mp4"
    write_annotated_video(output_path, frames, fps=12)
    assert output_path.exists()
    assert output_path.stat().st_size > 0
