from __future__ import annotations

from pathlib import Path

from pipeline.runtime.components import BehaviorResult, OCRResult
from pipeline.runtime.offline_runner import OfflinePipeline
from pipeline.runtime.qod import QodScorer


class _StubDetector:
    def predict(self, _frame):  # noqa: ANN001
        return []


class _StubPlateDetector:
    def predict_vehicle(self, _frame, _bbox):  # noqa: ANN001
        return None


class _StubFaceAnchor:
    def detect_roi(self, _frame, _roi_bbox):  # noqa: ANN001
        return []


class _StubPhoneDetector:
    def predict_roi(self, _frame, _roi_bbox):  # noqa: ANN001
        return []


class _StubSmokingDetector:
    def predict_roi(self, _frame, _roi_bbox):  # noqa: ANN001
        return []


class _StubCabinObjectDetector:
    def predict_roi(self, _frame, _roi_bbox):  # noqa: ANN001
        return []


class _StubBehavior:
    def predict(self, _frames):  # noqa: ANN001
        return BehaviorResult(label="normal", confidence=0.0)


class _StubOCR:
    def predict_plate(self, _frame, _plate_bbox):  # noqa: ANN001
        return OCRResult(text=None, confidence=None, bbox=None)


def _build_pipeline() -> OfflinePipeline:
    return OfflinePipeline(
        vehicle_detector=_StubDetector(),
        plate_detector=_StubPlateDetector(),
        face_anchor_model=_StubFaceAnchor(),
        phone_detector=_StubPhoneDetector(),
        smoking_detector=_StubSmokingDetector(),
        cabin_object_detector=_StubCabinObjectDetector(),
        ocr_model=_StubOCR(),
        qod_scorer=QodScorer("configs/qod.yaml"),
        model_version="v1.2.0",
    )


def test_ocr_consensus_prefers_majority_vote() -> None:
    pipeline = _build_pipeline()
    result, unstable = pipeline._consensus_ocr("1", OCRResult(text="34ABC123", confidence=0.91))
    assert result.text == "34ABC123"
    assert not unstable
    pipeline._consensus_ocr("1", OCRResult(text="34ABC123", confidence=0.88))
    result, unstable = pipeline._consensus_ocr("1", OCRResult(text="34ABC128", confidence=0.82))
    assert result.text == "34ABC123"
    assert unstable


def test_ocr_consensus_rejects_non_plate_like_text() -> None:
    pipeline = _build_pipeline()
    result, unstable = pipeline._consensus_ocr("1", OCRResult(text="HELLO", confidence=0.99))
    assert result.text is None
    assert unstable
