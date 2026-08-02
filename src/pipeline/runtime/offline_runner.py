"""Offline video runner."""

from __future__ import annotations

import json
import math
import os
import statistics
import threading
import time
import uuid
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Any, Literal

import cv2
import numpy as np

from pipeline.config import load_yaml
from pipeline.exceptions import ModelArtifactError
from pipeline.env import load_project_env
from pipeline.runtime.cabin_objects import build_cabin_exclusion_regions
from pipeline.runtime.cabin_objects import filter_cabin_object_detections
from pipeline.runtime.cabin_objects import normalize_cabin_label
from pipeline.runtime.components import (
    BehaviorResult,
    ClipSemanticActionVerifierModel,
    DetectorModel,
    DriverActionClassificationResult,
    DriverActionClassifierModel,
    FaceAnchorModel,
    FaceOrientationResult,
    MediaPipeFaceFatigueModel,
    FaceAnchorResult,
    HelmetDetectorModel,
    LocalSmokingDetectorModel,
    ObjectDetectionResult,
    PaddleOCROnnxModel,
    PhoneDetectorModel,
    PlateDetectorModel,
    OCRResult,
    PoseEstimatorModel,
    PosePerson,
    RoiObjectDetectorModel,
    SixDRepNetFaceOrientationModel,
    VehicleBodyTypeClassifier,
    VehicleBodyTypeResult,
    WeatherClassificationResult,
    WeatherClassifierModel,
    YoloWorldCabinObjectModel,
)
from pipeline.runtime.fatigue import FatigueFrameMetrics, build_fatigue_state, update_fatigue_metrics, GREEN, YELLOW, RED
from pipeline.runtime.face_orientation import classify_face_orientation, median_orientation
from pipeline.runtime.qod import QodScorer
from pipeline.runtime.motion_weaving import MotionWeavingConfig, MotionWeavingResult, MotionWeavingState
from pipeline.runtime.scene_geometry_v2 import (
    SceneCalibrationV2 as SceneCalibration,
    SceneGeometryBootstrapV2,
    bootstrap_scene_calibration_v2 as bootstrap_scene_calibration,
)
from pipeline.runtime.plate_metric_speed import (
    PlateMetricSpeedEstimator,
    PlateMetricSpeedResult,
)
from pipeline.runtime.tracker import Track, TrackManager
from pipeline.runtime.cigarette_roi import clip_bbox_to_region, make_mouth_roi
from pipeline.runtime.vehicle_color import estimate_vehicle_color
from pipeline.runtime.vehicle_color import VehicleColorClassifierModel
from pipeline.schemas import BoundingBox
from pipeline.schemas import EventRecord, EvidenceRecord, SupportingObjectRecord
from pipeline.utils.hashing import sha256_frame
from pipeline.utils.jsonl import write_jsonl

QOD_REASON_PRIORITY = {
    "phone_call:borderline_behavior": 0,
    "smoking:borderline_behavior": 1,
    "ocr_instability": 2,
    "small_plate": 3,
    "low_plate_conf": 4,
    "high_blur": 5,
}

DEFAULT_AGGREGATE_RISK_SOURCES = (
    "phone_call",
    "smoking",
    "cabin_distraction_present",
    "driver_attention_off_center",
    "driver_eye_fatigue_risk",
    "looking_back",
    "water_drinking",
    "driver_yawning",
    "helmet:absent",
    "slalom_motion",
    "dangerous_driving",
)
DRINKING_OBJECT_LABELS = {"cabin:bottle", "cabin:cup", "cabin:can"}
DRINKING_OBJECT_MIN_CONFIDENCE_BY_RAW_LABEL = {
    "water bottle": 0.20,
    "plastic bottle": 0.20,
    "transparent bottle": 0.20,
    "drinking bottle": 0.20,
    "bottle": 0.35,
    "hand holding bottle": 0.65,
    "cup": 0.40,
    "can": 0.40,
}
PLATE_QOD_REASONS = {"low_plate_conf", "small_plate", "ocr_instability"}


@dataclass(slots=True)
class DriverAnchorState:
    face_bbox: BoundingBox | None = None
    face_confidence: float | None = None
    driver_roi_bbox: BoundingBox | None = None
    missing_frames: int = 0
    smoking_roi_bbox: BoundingBox | None = None
    smoking_missing_frames: int = 0


@dataclass(slots=True)
class PlateObservation:
    text: str | None
    confidence: float | None
    bbox: BoundingBox | None


@dataclass(slots=True)
class PlateRuntimeState:
    locked: bool = False
    observations: deque[PlateObservation] = field(default_factory=lambda: deque(maxlen=4))
    last_plate_bbox: BoundingBox | None = None
    last_plate_conf: float | None = None
    last_ocr_result: OCRResult | None = None


@dataclass(slots=True)
class KinematicMetrics:
    valid: bool
    speed_valid: bool
    speed_status: str
    calibration_confidence: float
    image_point: tuple[int, int]
    image_trail: list[tuple[int, int]]
    world_point_m: tuple[float, float] | None
    heading_deg: float | None
    speed_kmh: float | None
    speed_kmh_max: float | None = None
    speed_source: str | None = None
    trajectory_reason: str | None = None


@dataclass(slots=True)
class TrackKinematicsState:
    image_history: deque[tuple[int, tuple[float, float]]] = field(default_factory=deque)
    world_history: deque[tuple[int, tuple[float, float]]] = field(default_factory=deque)
    heading_deg: float | None = None


def build_track_kinematics_state(
    *,
    trajectory_history_frames: int,
    speed_window_frames: int | None = None,
    contact_point_window_frames: int | None = None,
) -> TrackKinematicsState:
    del speed_window_frames, contact_point_window_frames
    return TrackKinematicsState(
        image_history=deque(maxlen=max(2, int(trajectory_history_frames))),
        world_history=deque(maxlen=max(2, int(trajectory_history_frames))),
    )


def clear_track_kinematics_state(state: TrackKinematicsState) -> None:
    state.image_history.clear()
    state.world_history.clear()
    state.heading_deg = None


@dataclass(slots=True)
class CabinCacheState:
    objects: list["CabinCacheObject"] = field(default_factory=list)
    expires_at_ms: int = 0
    source_vehicle_area: float = 0.0


@dataclass(slots=True)
class CabinCacheObject:
    label: str
    confidence: float
    rel_x_min: float
    rel_y_min: float
    rel_x_max: float
    rel_y_max: float


@dataclass(slots=True)
class RuntimeModelBundle:
    config: dict[str, Any]
    config_signature: str
    qod_scorer: QodScorer
    vehicle_detector: Any
    vehicle_type_classifier: Any
    vehicle_color_classifier: Any
    plate_detector: Any
    face_anchor_model: Any
    phone_detector: Any
    smoking_detector: Any
    cabin_object_detector: Any
    face_orientation_model: Any
    fatigue_model: Any
    driver_action_classifier: Any
    semantic_action_verifier: Any
    cabin_coco_detector: Any
    ocr_model: Any
    pose_estimator: Any = None
    pose_cig_detector: Any = None
    helmet_detector: Any = None
    weather_classifier: Any = None


class RuntimeModelCache:
    """Caches heavyweight model/session objects while keeping per-run pipeline state fresh."""

    def __init__(self, *, project_root: Path | None = None, config_path: Path | None = None) -> None:
        self.project_root = (project_root or Path.cwd()).resolve()
        self.config_path = config_path
        self._lock = threading.RLock()
        self._bundle: RuntimeModelBundle | None = None
        self._scene_calibrations: dict[tuple[str, str], SceneCalibration] = {}

    def get_bundle(self, config_path: Path | None = None) -> RuntimeModelBundle:
        resolved_config = _resolve_runtime_config_path(self.project_root, config_path or self.config_path)
        signature = _config_signature(resolved_config)
        with self._lock:
            if self._bundle is not None and self._bundle.config_signature == signature:
                return self._bundle
            load_project_env(self.project_root)
            config = load_yaml(resolved_config)
            _validate_runtime_config(config)
            self._bundle = _build_runtime_model_bundle(config, self.project_root, signature)
            self._scene_calibrations.clear()
            return self._bundle

    def get_scene_calibration(self, input_path: Path, bundle: RuntimeModelBundle) -> SceneCalibration:
        source_key = _source_signature(input_path)
        cache_key = (bundle.config_signature, source_key)
        with self._lock:
            cached = self._scene_calibrations.get(cache_key)
            if cached is not None:
                return cached
            config = bundle.config
            scene_geometry_config = config["scene_geometry"]
            tracker_config = config["tracker"]
            calibration = bootstrap_scene_calibration(
                input_path=input_path,
                vehicle_detector=bundle.vehicle_detector,
                tracker_config=tracker_config,
                sample_every_n_frames=int(config["pipeline"]["sample_every_n_frames"]),
                calibration_bootstrap_frames=int(scene_geometry_config["calibration_bootstrap_frames"]),
                low_quality_width=int(config["pipeline"]["low_quality"]["width"]),
                low_quality_height=int(config["pipeline"]["low_quality"]["height"]),
                min_calibration_confidence=float(scene_geometry_config["min_calibration_confidence"]),
            )
            self._scene_calibrations[cache_key] = calibration
            return calibration

    def warmup_sources(self, sources: list[Path], config_path: Path | None = None) -> dict[str, Any]:
        started = time.perf_counter()
        bundle = self.get_bundle(config_path)
        warmed: list[str] = []
        for source in sources:
            if source.exists():
                self.get_scene_calibration(source, bundle)
                warmed.append(str(source))
        return {
            "status": "ready",
            "warmed_sources": warmed,
            "elapsed_ms": int(round((time.perf_counter() - started) * 1000.0)),
        }

    def warmup_models(self, config_path: Path | None = None) -> dict[str, Any]:
        started = time.perf_counter()
        self.get_bundle(config_path)
        return {
            "status": "models_ready",
            "elapsed_ms": int(round((time.perf_counter() - started) * 1000.0)),
        }


def _resolve_runtime_config_path(project_root: Path, config_path: Path | None) -> Path:
    path = config_path or Path("configs/runtime.yaml")
    if not path.is_absolute():
        path = project_root / path
    return path.resolve()


def _config_signature(config_path: Path) -> str:
    if not config_path.exists():
        return str(config_path)
    stat = config_path.stat()
    return f"{config_path}:{stat.st_mtime_ns}:{stat.st_size}"


def _source_signature(input_path: Path) -> str:
    resolved = input_path.resolve()
    if not resolved.exists():
        return str(resolved)
    stat = resolved.stat()
    return f"{resolved}:{stat.st_mtime_ns}:{stat.st_size}"


def _resolve_runtime_path(project_root: Path, value: Any) -> Path:
    raw_value = str(value)
    clip_prefix = "{CLIP_CACHE}/"
    if raw_value.startswith(clip_prefix):
        return Path.home() / ".cache" / "clip" / raw_value[len(clip_prefix):]
    path = Path(raw_value)
    if not path.is_absolute():
        path = project_root / path
    return path


def _validate_runtime_config(config: dict[str, Any]) -> None:
    if str(config.get("tracker_backend")) != "bytetrack":
        msg = f"Canonical tracker backend 'bytetrack' olmali: {config.get('tracker_backend')}"
        raise ModelArtifactError(msg)
    if str(config.get("ocr_backend")) != "paddleocr_onnx":
        msg = f"Canonical OCR backend 'paddleocr_onnx' olmali: {config.get('ocr_backend')}"
        raise ModelArtifactError(msg)


def _empty_scene_calibration(reason: str = "calibration_warming_up") -> SceneCalibration:
    return SceneCalibration(
        ready=False,
        confidence=0.0,
        reason=reason,
        sampled_frames=0,
        track_point_count=0,
        stripe_count=0,
    )


def _build_runtime_model_bundle(config: dict[str, Any], project_root: Path, signature: str) -> RuntimeModelBundle:
    vehicle_config = config["vehicle_detector"]
    vehicle_type_config = config.get("vehicle_type_classifier") or {}
    vehicle_color_config = config.get("vehicle_color_classifier") or {}
    plate_config = config["plate_detector"]
    driver_anchor_config = config["driver_anchor"]
    face_orientation_config = config["face_orientation"]
    fatigue_config = config["fatigue"]
    driver_action_config = config.get("driver_action_classifier") or {}
    semantic_action_config = config.get("semantic_action_verifier") or {}
    phone_config = config["phone_detector"]
    smoking_config = config["smoking_detector"]
    cabin_object_config = config["cabin_object_detector"]
    cabin_coco_config = config.get("cabin_coco_detector") or {}
    weather_config = config.get("weather_classifier") or {}
    ocr_config = config["ocr_consensus"]

    plate_model_path = _resolve_runtime_path(project_root, plate_config["model_path"])
    anchor_model_path = _resolve_runtime_path(project_root, driver_anchor_config["model_path"])
    fatigue_model_path = _resolve_runtime_path(project_root, fatigue_config["model_path"])
    ocr_det_model_path = _resolve_runtime_path(project_root, ocr_config["det_model_path"])
    ocr_rec_model_path = _resolve_runtime_path(project_root, ocr_config["rec_model_path"])
    ocr_dict_path = _resolve_runtime_path(project_root, ocr_config["rec_char_dict_path"])
    smoking_model_path = _resolve_runtime_path(project_root, smoking_config["model_path"])
    if not smoking_model_path.exists():
        msg = f"Smoking detector modeli bulunamadi: {smoking_model_path}"
        raise ModelArtifactError(msg)
    cabin_model_path = _resolve_runtime_path(project_root, cabin_object_config["model_path"])
    body_type_labels_path = vehicle_type_config.get("body_type_labels_path")
    resolved_body_type_labels_path = (
        _resolve_runtime_path(project_root, body_type_labels_path)
        if body_type_labels_path
        else None
    )
    vehicle_type_checkpoint_dir = vehicle_type_config.get("checkpoint_dir")
    resolved_vehicle_type_checkpoint_dir = (
        _resolve_runtime_path(project_root, vehicle_type_checkpoint_dir)
        if vehicle_type_checkpoint_dir
        else None
    )

    return RuntimeModelBundle(
        config=config,
        config_signature=signature,
        qod_scorer=QodScorer(str(config["qod_config"])),
        vehicle_detector=DetectorModel(
            model_path=str(vehicle_config["model_path"]),
            score_threshold=float(vehicle_config["score_threshold"]),
            class_names=list(vehicle_config["class_names"]),
            image_size=int(vehicle_config["image_size"]),
        ),
        vehicle_type_classifier=VehicleBodyTypeClassifier(
            model_id=str(vehicle_type_config.get("model_id", "Jordo23/vehicle-classifier")),
            enabled=bool(vehicle_type_config.get("enabled", False)),
            classify_vehicle_labels={
                str(name).strip().lower()
                for name in vehicle_type_config.get("classify_vehicle_labels", ["car", "truck"])
                if str(name).strip()
            },
            min_confidence=float(vehicle_type_config.get("min_confidence", 0.05)),
            checkpoint_dir=resolved_vehicle_type_checkpoint_dir,
            body_type_labels_path=resolved_body_type_labels_path,
            coarse_truck_fallback_max_confidence=float(
                vehicle_type_config.get("coarse_truck_fallback_max_confidence", 0.0)
            ),
        ),
        vehicle_color_classifier=_build_vehicle_color_classifier(vehicle_color_config, project_root),
        plate_detector=PlateDetectorModel(
            model_path=plate_model_path,
            score_threshold=float(plate_config["score_threshold"]),
            image_size=int(plate_config["image_size"]),
        ),
        face_anchor_model=FaceAnchorModel(
            model_path=anchor_model_path,
            # The wrapper reports candidates down to the rescue floor; the
            # pipeline applies the primary min_confidence itself and only
            # accepts sub-primary candidates with motion continuity.
            min_confidence=min(
                float(driver_anchor_config["min_confidence"]),
                float(driver_anchor_config.get("rescue_min_confidence", driver_anchor_config["min_confidence"])),
            ),
            image_size=int(driver_anchor_config["image_size"]),
        ),
        phone_detector=PhoneDetectorModel(
            model_path=str(phone_config["model_path"]),
            score_threshold=float(phone_config["score_threshold"]),
            image_size=int(phone_config["image_size"]),
            class_name=str(phone_config["class_name"]),
        ),
        smoking_detector=LocalSmokingDetectorModel(
            model_path=smoking_model_path,
            score_threshold=float(smoking_config["score_threshold"]),
            image_size=int(smoking_config["image_size"]),
        ),
        cabin_object_detector=YoloWorldCabinObjectModel(
            model_path=cabin_model_path,
            prompts=[str(item) for item in cabin_object_config["prompts"]],
            score_threshold=float(cabin_object_config["score_threshold"]),
            image_size=int(cabin_object_config["image_size"]),
        ),
        face_orientation_model=SixDRepNetFaceOrientationModel(
            face_expand_ratio=float(face_orientation_config["face_expand_ratio"]),
            model_path=(
                _resolve_runtime_path(project_root, face_orientation_config["model_path"])
                if face_orientation_config.get("model_path")
                else None
            ),
        ),
        fatigue_model=MediaPipeFaceFatigueModel(
            model_path=fatigue_model_path,
            face_expand_ratio=float(fatigue_config["face_expand_ratio"]),
            min_face_detection_confidence=float(fatigue_config["min_face_detection_confidence"]),
            min_face_presence_confidence=float(fatigue_config["min_face_presence_confidence"]),
            min_tracking_confidence=float(fatigue_config["min_tracking_confidence"]),
        ),
        driver_action_classifier=_build_driver_action_classifier(driver_action_config, project_root),
        semantic_action_verifier=_build_semantic_action_verifier(semantic_action_config, project_root),
        cabin_coco_detector=_build_cabin_coco_detector(cabin_coco_config, project_root),
        ocr_model=PaddleOCROnnxModel(
            allowlist=str(ocr_config["allowlist"]),
            min_text_length=int(ocr_config["min_text_length"]),
            max_text_length=int(ocr_config["max_text_length"]),
            min_confidence=float(ocr_config["min_confidence"]),
            bbox_expand_ratio=float(ocr_config["bbox_expand_ratio"]),
            clahe_clip_limit=float(ocr_config["clahe_clip_limit"]),
            bilateral_diameter=int(ocr_config["bilateral_diameter"]),
            upscale_factor=float(ocr_config["upscale_factor"]),
            det_model_path=ocr_det_model_path,
            rec_model_path=ocr_rec_model_path,
            rec_char_dict_path=ocr_dict_path,
        ),
        pose_estimator=_build_pose_estimator(config, project_root),
        pose_cig_detector=_build_pose_cig_detector(config, smoking_config, project_root, smoking_model_path),
        helmet_detector=_build_helmet_detector(config, project_root),
        weather_classifier=_build_weather_classifier(weather_config, project_root),
    )


def _build_pose_estimator(config: dict[str, Any], project_root: Path) -> Any:
    pose_config = config.get("pose_estimator")
    if not pose_config or not pose_config.get("enabled", False):
        return None
    pose_model_path = _resolve_runtime_path(project_root, pose_config["model_path"])
    if not pose_model_path.exists():
        msg = f"Pose modeli bulunamadi: {pose_model_path}"
        raise ModelArtifactError(msg)
    return PoseEstimatorModel(
        model_path=pose_model_path,
        score_threshold=float(pose_config.get("score_threshold", 0.25)),
        image_size=int(pose_config.get("image_size", 640)),
    )


def _build_pose_cig_detector(config: dict[str, Any], smoking_config: dict[str, Any], project_root: Path, smoking_model_path: Path) -> Any:
    """Second cigarette-detector instance at a LOW threshold for the pose-

    anchored mouth ROI. Kept separate from the main smoking detector so the
    existing face-anchor smoking path keeps its higher threshold.
    """
    pose_config = config.get("pose_estimator") or {}
    smoking_pose = pose_config.get("smoking") or {}
    if not pose_config.get("enabled", False) or not smoking_pose.get("enabled", False):
        return None
    return LocalSmokingDetectorModel(
        model_path=smoking_model_path,
        score_threshold=float(smoking_pose.get("detector_threshold", 0.12)),
        image_size=int(smoking_config["image_size"]),
    )


def _build_helmet_detector(config: dict[str, Any], project_root: Path) -> Any:
    helmet_config = config.get("helmet_detector") or {}
    if not helmet_config.get("enabled", False):
        return None
    model_path = _resolve_runtime_path(project_root, helmet_config["model_path"])
    if not model_path.exists():
        msg = f"Helmet detector modeli bulunamadi: {model_path}"
        raise ModelArtifactError(msg)
    return HelmetDetectorModel(
        model_path=model_path,
        score_threshold=float(helmet_config.get("score_threshold", 0.35)),
        image_size=int(helmet_config.get("image_size", 640)),
        present_class_names=[
            str(name)
            for name in helmet_config.get("present_class_names", ["helmet"])
        ],
        absent_class_names=[
            str(name)
            for name in helmet_config.get("absent_class_names", ["no_helmet", "no helmet"])
        ],
    )


def _build_weather_classifier(weather_config: dict[str, Any], project_root: Path) -> Any:
    if not weather_config.get("enabled", False):
        return None
    model_path = _resolve_runtime_path(project_root, weather_config["model_path"])
    if not model_path.exists():
        msg = f"Weather classifier modeli bulunamadi: {model_path}"
        raise ModelArtifactError(msg)
    return WeatherClassifierModel(
        model_path=model_path,
        score_threshold=float(weather_config.get("score_threshold", 0.60)),
        image_size=int(weather_config.get("image_size", 224)),
        class_names=[
            str(name)
            for name in weather_config.get("class_names", ["clear", "rainy", "snowy"])
        ],
        class_aliases={
            str(source): str(target)
            for source, target in dict(weather_config.get("class_aliases", {})).items()
        },
    )


def _build_vehicle_color_classifier(vehicle_color_config: dict[str, Any], project_root: Path) -> Any:
    if not vehicle_color_config.get("enabled", False):
        return None
    model_path = _resolve_runtime_path(project_root, vehicle_color_config["model_path"])
    return VehicleColorClassifierModel(
        model_path=model_path,
        image_size=int(vehicle_color_config.get("image_size", 224)),
        min_confidence=float(vehicle_color_config.get("min_confidence", 0.05)),
    )


def _build_driver_action_classifier(action_config: dict[str, Any], project_root: Path) -> Any:
    if not action_config.get("enabled", False):
        return None
    model_path = _resolve_runtime_path(project_root, action_config["model_path"])
    return DriverActionClassifierModel(
        model_path=model_path,
        class_aliases={
            str(source): str(target)
            for source, target in dict(action_config.get("class_aliases", {})).items()
        },
        score_thresholds={
            str(label): float(value)
            for label, value in dict(action_config.get("score_thresholds", {})).items()
        },
    )


def _build_semantic_action_verifier(action_config: dict[str, Any], project_root: Path) -> Any:
    if not action_config.get("enabled", False):
        return None
    model_path = _resolve_runtime_path(project_root, action_config["model_path"])
    return ClipSemanticActionVerifierModel(
        model_path=model_path,
        prompts={
            str(label): [str(prompt) for prompt in prompts]
            for label, prompts in dict(action_config.get("prompts", {})).items()
        },
        score_thresholds={
            str(label): float(value)
            for label, value in dict(action_config.get("score_thresholds", {})).items()
        },
        min_margin=float(action_config.get("min_margin", 0.10)),
    )


def _build_cabin_coco_detector(detector_config: dict[str, Any], project_root: Path) -> Any:
    if not detector_config.get("enabled", False):
        return None
    model_path = _resolve_runtime_path(project_root, detector_config["model_path"])
    return RoiObjectDetectorModel(
        model_path=model_path,
        score_threshold=float(detector_config.get("score_threshold", 0.10)),
        class_names={
            str(name).strip().lower()
            for name in detector_config.get("class_names", ["laptop"])
            if str(name).strip()
        },
        image_size=int(detector_config.get("image_size", 960)),
    )


class OfflinePipeline:
    def __init__(
        self,
        vehicle_detector,  # noqa: ANN001
        plate_detector,  # noqa: ANN001
        face_anchor_model,  # noqa: ANN001
        phone_detector,  # noqa: ANN001
        smoking_detector,  # noqa: ANN001
        cabin_object_detector,  # noqa: ANN001
        ocr_model,  # noqa: ANN001
        qod_scorer: QodScorer,
        model_version: str,
        vehicle_type_classifier=None,  # noqa: ANN001
        vehicle_color_classifier=None,  # noqa: ANN001
        vehicle_type_run_interval_frames: int = 8,
        face_orientation_model=None,  # noqa: ANN001
        fatigue_model=None,  # noqa: ANN001
        driver_action_classifier=None,  # noqa: ANN001
        semantic_action_verifier=None,  # noqa: ANN001
        cabin_coco_detector=None,  # noqa: ANN001
        pose_estimator=None,  # noqa: ANN001
        pose_phone_settings: dict[str, Any] | None = None,
        pose_cig_detector=None,  # noqa: ANN001
        pose_smoking_settings: dict[str, Any] | None = None,
        helmet_detector=None,  # noqa: ANN001
        weather_classifier=None,  # noqa: ANN001
        scene_calibration: SceneCalibration | None = None,
        sample_every_n_frames: int = 3,
        max_analyzed_tracks_per_frame: int = 3,
        ocr_stride: int = 2,
        low_quality_width: int = 1280,
        low_quality_height: int = 720,
        high_quality_width: int = 1920,
        high_quality_height: int = 1080,
        draw_driver_roi: bool = True,
        draw_debug_inset: bool = True,
        debug_enabled: bool = True,
        track_high_thresh: float = 0.5,
        track_low_thresh: float = 0.1,
        new_track_thresh: float = 0.6,
        match_thresh: float = 0.8,
        track_buffer: int = 30,
        max_candidates_per_frame: int = 5,
        min_vehicle_area_ratio: float = 0.004,
        motion_window_frames: int = 8,
        activation_displacement_px: float = 12.0,
        activation_velocity_px: float = 5.0,
        stationary_displacement_px: float = 4.0,
        warmup_hits: int = 1,
        lost_ttl_frames: int = 8,
        active_hold_stationary_frames: int = 10,
        tracker_weights: dict[str, float] | None = None,
        anchor_hold_frames: int = 1,
        face_search_top_offset_ratio: float = 0.02,
        face_search_height_ratio: float = 0.56,
        face_search_side_margin_ratio: float = 0.04,
        min_face_area_ratio: float = 0.0012,
        max_face_center_y_ratio: float = 0.62,
        anchor_exit_edge_margin_ratio: float = 0.03,
        anchor_exit_previous_iou_min: float = 0.10,
        min_single_face_right_ratio: float = 0.54,
        previous_face_keep_iou_min: float = 0.18,
        max_face_jump_x_ratio: float = 0.18,
        max_face_jump_y_ratio: float = 0.16,
        face_right_bias_weight: float = 0.50,
        face_previous_iou_weight: float = 0.32,
        face_size_weight: float = 0.10,
        face_upper_weight: float = 0.08,
        driver_roi_width_multiplier: float = 2.2,
        driver_roi_height_multiplier: float = 2.8,
        driver_roi_vertical_shift: float = 0.20,
        phone_required_hits: int = 2,
        phone_window_frames: int = 3,
        phone_confidence_threshold: float = 0.35,
        smoking_required_hits: int = 2,
        smoking_window_frames: int = 3,
        smoking_roi_hold_frames: int = 2,
        face_orientation_interval_frames: int = 6,
        face_orientation_promotion_interval_frames: int = 2,
        fatigue_interval_frames: int = 3,
        fatigue_promotion_interval_frames: int = 1,
        driver_action_interval_frames: int = 3,
        driver_action_window_frames: int = 5,
        driver_action_required_hits: int = 2,
        driver_yawn_window_frames: int = 5,
        driver_yawn_required_hits: int = 2,
        cabin_interval_frames: int = 8,
        cabin_promotion_interval_frames: int = 4,
        support_promotion_seconds: float = 1.5,
        new_track_boost_seconds: float = 1.0,
        cabin_cache_ttl_seconds: float = 2.0,
        cabin_cache_max_vehicle_area_ratio: float = 2.25,
        plate_lock_window_frames: int = 4,
        plate_lock_min_same_text_count: int = 3,
        plate_lock_min_avg_confidence: float = 0.85,
        plate_lock_min_bbox_iou: float = 0.6,
        plate_unlock_min_confidence: float = 0.70,
        locked_plate_interval_frames: int = 2,
        locked_ocr_interval_frames: int = 4,
        cabin_disabled_labels: set[str] | None = None,
        cabin_exclusion_iou_threshold: float = 0.15,
        cabin_min_stable_frames: int = 1,
        cabin_label_min_stable_frames: dict[str, int] | None = None,
        cabin_max_box_area_ratio: float | None = None,
        cabin_max_box_width_ratio: float | None = None,
        cabin_max_box_height_ratio: float | None = None,
        helmet_score_threshold: float = 0.35,
        helmet_required_hits: int = 2,
        helmet_window_frames: int = 5,
        helmet_run_interval_frames: int = 3,
        helmet_vehicle_class_names: set[str] | None = None,
        weather_score_threshold: float = 0.60,
        weather_required_hits: int = 2,
        weather_window_frames: int = 5,
        weather_run_interval_frames: int = 12,
        face_orientation_yaw_front_threshold: float = 30.0,
        face_orientation_yaw_center_bias: float = 0.0,
        face_orientation_yaw_right_extra_threshold: float = 0.0,
        face_orientation_smoothing_frames: int = 2,
        attention_min_duration_s: float = 0.7,
        attention_min_vehicle_area_ratio: float = 0.0,
        looking_back_min_yaw_deg: float = 70.0,
        looking_back_min_duration_s: float = 1.0,
        fatigue_eye_closed_threshold: float = 0.55,
        fatigue_perclos_window_seconds: float = 5.0,
        fatigue_yellow_perclos_threshold: float = 0.30,
        fatigue_red_perclos_threshold: float = 0.35,
        fatigue_yellow_closure_ms: int = 600,
        fatigue_red_closure_ms: int = 800,
        fatigue_min_perclos_samples: int = 1,
        fatigue_timestamp_offset_ms: int = 0,
        fatigue_yawning_mouth_open_threshold: float = 0.30,
        drinking_object_score_threshold: float = 0.08,
        drinking_candidate_score_threshold: float = 0.015,
        trajectory_history_frames: int = 24,
        speed_window_frames: int = 6,
        contact_point_window_frames: int = 3,
        max_valid_speed_kmh: float | None = None,
        road_plane_speed_enabled: bool = True,
        road_plane_min_calibration_confidence: float = 0.70,
        road_plane_min_observations: int = 3,
        road_plane_window_s: float = 0.9,
        road_plane_min_duration_s: float = 0.3,
        road_plane_min_displacement_m: float = 0.25,
        road_plane_max_segment_ratio: float = 2.5,
        road_plane_max_speed_kmh: float | None = None,
        road_plane_fallback_after_no_plate_ms: float = 0.0,
        side_profile_metric_config: dict[str, Any] | None = None,
        dangerous_driving_speed_threshold_kmh: float = 12.0,
        dangerous_min_duration_s: float = 0.7,
        object_behavior_dangerous_suppression_s: float = 2.0,
        aggregate_risk_label: str | None = "safety_risk",
        aggregate_risk_sources: list[str] | tuple[str, ...] | set[str] | None = None,
        weaving_config: dict[str, Any] | None = None,
        plate_metric_config: dict[str, Any] | None = None,
        enable_async_scene_calibration: bool = False,
        async_scene_calibration_bootstrap_frames: int = 12,
        async_scene_max_calibration_bootstrap_frames: int = 60,
        async_scene_min_calibration_confidence: float = 0.50,
        async_scene_max_attempts: int = 4,
        ocr_consensus_window_frames: int = 7,
        min_vehicle_visible_ratio: float = 0.85,
        exit_face_min_confidence: float = 0.50,
        face_primary_min_confidence: float = 0.35,
    ) -> None:
        self.vehicle_detector = vehicle_detector
        self.plate_detector = plate_detector
        self.face_anchor_model = face_anchor_model
        self.phone_detector = phone_detector
        self.smoking_detector = smoking_detector
        self.cabin_object_detector = cabin_object_detector
        self.vehicle_type_classifier = vehicle_type_classifier
        self.vehicle_color_classifier = vehicle_color_classifier
        self.vehicle_type_run_interval_frames = max(1, int(vehicle_type_run_interval_frames))
        self.face_orientation_model = face_orientation_model
        self.fatigue_model = fatigue_model
        self.driver_action_classifier = driver_action_classifier
        self.semantic_action_verifier = semantic_action_verifier
        self.cabin_coco_detector = cabin_coco_detector
        self.pose_estimator = pose_estimator
        self.pose_cig_detector = pose_cig_detector
        self.helmet_detector = helmet_detector
        self.weather_classifier = weather_classifier
        pose_phone = pose_phone_settings or {}
        pose_smoking = pose_smoking_settings or {}
        self.pose_smoking_enabled = pose_cig_detector is not None and bool(pose_smoking.get("enabled", True))
        self.pose_smoking_cig_threshold = float(pose_smoking.get("cig_threshold", 0.25))
        self.pose_smoking_required_hits = int(pose_smoking.get("required_hits", 4))
        self.pose_smoking_window_frames = max(1, int(pose_smoking.get("window_frames", 5)))
        self.pose_smoking_mouth_scale = float(pose_smoking.get("mouth_box_scale", 0.7))
        self.pose_smoking_mouth_down = float(pose_smoking.get("mouth_down_shift", 0.25))
        self.pose_phone_enabled = pose_estimator is not None and bool(pose_phone.get("enabled", True))
        self.pose_phone_wrist_ear_ratio = float(pose_phone.get("wrist_ear_ratio", 0.85))
        self.pose_phone_raised_margin = float(pose_phone.get("raised_margin", 1.0))
        self.pose_phone_same_side_only = bool(pose_phone.get("same_side_only", True))
        self.pose_phone_ear_nose_margin = float(pose_phone.get("ear_nose_margin", 0.85))
        self.pose_phone_min_nose_ratio = float(pose_phone.get("min_nose_ratio", 0.5))
        self.pose_phone_required_hits = int(pose_phone.get("required_hits", 2))
        self.pose_phone_window_frames = max(1, int(pose_phone.get("window_frames", 6)))
        self.pose_phone_cabin_height_ratio = float(pose_phone.get("cabin_height_ratio", 0.80))
        self.pose_phone_min_keypoint_conf = float(pose_phone.get("min_keypoint_conf", 0.25))
        self.scene_calibration = scene_calibration or SceneCalibration(
            ready=False,
            confidence=0.0,
            reason="no_scene_calibration",
            sampled_frames=0,
            track_point_count=0,
            stripe_count=0,
        )
        self.ocr_model = ocr_model
        self.qod_scorer = qod_scorer
        self.model_version = model_version
        self.sample_every_n_frames = sample_every_n_frames
        self.max_analyzed_tracks_per_frame = max_analyzed_tracks_per_frame
        self.ocr_stride = ocr_stride
        self.low_quality_width = low_quality_width
        self.low_quality_height = low_quality_height
        self.high_quality_width = high_quality_width
        self.high_quality_height = high_quality_height
        self.draw_driver_roi = draw_driver_roi
        self.draw_debug_inset = draw_debug_inset
        self.debug_enabled = debug_enabled
        self.tracker = TrackManager(
            track_high_thresh=track_high_thresh,
            track_low_thresh=track_low_thresh,
            new_track_thresh=new_track_thresh,
            match_thresh=match_thresh,
            track_buffer=track_buffer,
            max_candidates_per_frame=max_candidates_per_frame,
            min_vehicle_area_ratio=min_vehicle_area_ratio,
            motion_window_frames=motion_window_frames,
            activation_displacement_px=activation_displacement_px,
            activation_velocity_px=activation_velocity_px,
            stationary_displacement_px=stationary_displacement_px,
            warmup_hits=warmup_hits,
            lost_ttl_frames=lost_ttl_frames,
            active_hold_stationary_frames=active_hold_stationary_frames,
            weights=tracker_weights,
        )
        self.anchor_hold_frames = anchor_hold_frames
        self.face_search_top_offset_ratio = face_search_top_offset_ratio
        self.face_search_height_ratio = face_search_height_ratio
        self.face_search_side_margin_ratio = face_search_side_margin_ratio
        self.min_face_area_ratio = min_face_area_ratio
        self.max_face_center_y_ratio = max_face_center_y_ratio
        self.anchor_exit_edge_margin_ratio = anchor_exit_edge_margin_ratio
        self.anchor_exit_previous_iou_min = anchor_exit_previous_iou_min
        self.min_single_face_right_ratio = min_single_face_right_ratio
        self.previous_face_keep_iou_min = previous_face_keep_iou_min
        self.max_face_jump_x_ratio = max_face_jump_x_ratio
        self.max_face_jump_y_ratio = max_face_jump_y_ratio
        self.face_right_bias_weight = face_right_bias_weight
        self.face_previous_iou_weight = face_previous_iou_weight
        self.face_size_weight = face_size_weight
        self.face_upper_weight = face_upper_weight
        self.driver_roi_width_multiplier = driver_roi_width_multiplier
        self.driver_roi_height_multiplier = driver_roi_height_multiplier
        self.driver_roi_vertical_shift = driver_roi_vertical_shift
        self.phone_required_hits = phone_required_hits
        self.phone_window_frames = phone_window_frames
        self.phone_confidence_threshold = phone_confidence_threshold
        self.smoking_required_hits = max(1, int(smoking_required_hits))
        self.smoking_window_frames = max(1, int(smoking_window_frames))
        self.smoking_roi_hold_frames = max(0, int(smoking_roi_hold_frames))
        self.face_orientation_interval_frames = max(1, int(face_orientation_interval_frames))
        self.face_orientation_promotion_interval_frames = max(1, int(face_orientation_promotion_interval_frames))
        self.fatigue_interval_frames = max(1, int(fatigue_interval_frames))
        self.fatigue_promotion_interval_frames = max(1, int(fatigue_promotion_interval_frames))
        self.driver_action_interval_frames = max(1, int(driver_action_interval_frames))
        self.driver_action_window_frames = max(1, int(driver_action_window_frames))
        self.driver_action_required_hits = max(1, int(driver_action_required_hits))
        self.driver_yawn_window_frames = max(1, int(driver_yawn_window_frames))
        self.driver_yawn_required_hits = max(1, int(driver_yawn_required_hits))
        self.cabin_interval_frames = max(1, int(cabin_interval_frames))
        self.cabin_promotion_interval_frames = max(1, int(cabin_promotion_interval_frames))
        self.support_promotion_seconds = float(support_promotion_seconds)
        self.new_track_boost_seconds = float(new_track_boost_seconds)
        self.cabin_cache_ttl_seconds = float(cabin_cache_ttl_seconds)
        self.cabin_cache_max_vehicle_area_ratio = max(1.0, float(cabin_cache_max_vehicle_area_ratio))
        self.plate_lock_window_frames = max(1, int(plate_lock_window_frames))
        self.plate_lock_min_same_text_count = max(1, int(plate_lock_min_same_text_count))
        self.plate_lock_min_avg_confidence = float(plate_lock_min_avg_confidence)
        self.plate_lock_min_bbox_iou = float(plate_lock_min_bbox_iou)
        self.plate_unlock_min_confidence = float(plate_unlock_min_confidence)
        self.locked_plate_interval_frames = max(1, int(locked_plate_interval_frames))
        self.locked_ocr_interval_frames = max(1, int(locked_ocr_interval_frames))
        self.cabin_disabled_labels = cabin_disabled_labels or set()
        self.cabin_exclusion_iou_threshold = cabin_exclusion_iou_threshold
        self.cabin_min_stable_frames = max(1, int(cabin_min_stable_frames))
        self.cabin_label_min_stable_frames = {
            str(label): max(1, int(frames))
            for label, frames in (cabin_label_min_stable_frames or {}).items()
        }
        self.cabin_max_box_area_ratio = cabin_max_box_area_ratio
        self.cabin_max_box_width_ratio = cabin_max_box_width_ratio
        self.cabin_max_box_height_ratio = cabin_max_box_height_ratio
        self.helmet_enabled = helmet_detector is not None
        self.helmet_score_threshold = float(helmet_score_threshold)
        self.helmet_required_hits = max(1, int(helmet_required_hits))
        self.helmet_window_frames = max(1, int(helmet_window_frames))
        self.helmet_run_interval_frames = max(1, int(helmet_run_interval_frames))
        self.helmet_vehicle_class_names = {
            str(label).strip().lower()
            for label in (helmet_vehicle_class_names or {"motorcycle"})
            if str(label).strip()
        }
        self.weather_enabled = weather_classifier is not None
        self.weather_score_threshold = float(weather_score_threshold)
        self.weather_required_hits = max(1, int(weather_required_hits))
        self.weather_window_frames = max(1, int(weather_window_frames))
        self.weather_run_interval_frames = max(1, int(weather_run_interval_frames))
        self.face_orientation_yaw_front_threshold = face_orientation_yaw_front_threshold
        self.face_orientation_yaw_center_bias = face_orientation_yaw_center_bias
        self.face_orientation_yaw_right_extra_threshold = face_orientation_yaw_right_extra_threshold
        self.face_orientation_smoothing_frames = max(1, int(face_orientation_smoothing_frames))
        self.attention_sustain_ms = float(attention_min_duration_s) * 1000.0
        self.attention_min_vehicle_area_ratio = max(0.0, float(attention_min_vehicle_area_ratio))
        self.looking_back_min_yaw_deg = max(0.0, float(looking_back_min_yaw_deg))
        self.looking_back_sustain_ms = max(0.0, float(looking_back_min_duration_s) * 1000.0)
        self.fatigue_eye_closed_threshold = fatigue_eye_closed_threshold
        self.fatigue_perclos_window_seconds = fatigue_perclos_window_seconds
        self.fatigue_yellow_perclos_threshold = fatigue_yellow_perclos_threshold
        self.fatigue_red_perclos_threshold = fatigue_red_perclos_threshold
        self.fatigue_yellow_closure_ms = fatigue_yellow_closure_ms
        self.fatigue_red_closure_ms = fatigue_red_closure_ms
        self.fatigue_min_perclos_samples = max(1, int(fatigue_min_perclos_samples))
        self.fatigue_timestamp_offset_ms = fatigue_timestamp_offset_ms
        self.fatigue_yawning_mouth_open_threshold = max(0.0, float(fatigue_yawning_mouth_open_threshold))
        self.drinking_object_score_threshold = max(0.0, float(drinking_object_score_threshold))
        self.drinking_candidate_score_threshold = max(0.0, float(drinking_candidate_score_threshold))
        self.trajectory_history_frames = max(2, int(trajectory_history_frames))
        self.speed_window_frames = max(1, int(speed_window_frames))
        self.contact_point_window_frames = max(1, int(contact_point_window_frames))
        self.max_valid_speed_kmh = None if max_valid_speed_kmh is None else float(max_valid_speed_kmh)
        self.road_plane_speed_enabled = bool(road_plane_speed_enabled)
        self.road_plane_min_calibration_confidence = float(road_plane_min_calibration_confidence)
        self.road_plane_min_observations = max(2, int(road_plane_min_observations))
        self.road_plane_window_ms = max(1.0, float(road_plane_window_s) * 1000.0)
        self.road_plane_min_duration_ms = max(1.0, float(road_plane_min_duration_s) * 1000.0)
        self.road_plane_min_displacement_m = max(0.0, float(road_plane_min_displacement_m))
        self.road_plane_max_segment_ratio = max(1.0, float(road_plane_max_segment_ratio))
        self.road_plane_max_speed_kmh = (
            None
            if road_plane_max_speed_kmh is None
            else float(road_plane_max_speed_kmh)
        )
        self.road_plane_fallback_after_no_plate_ms = max(0.0, float(road_plane_fallback_after_no_plate_ms))
        side_profile_settings = dict(side_profile_metric_config or {})
        self.side_profile_metric_enabled = bool(side_profile_settings.get("enabled", False))
        self.side_profile_min_observations = max(2, int(side_profile_settings.get("min_observations", 3)))
        self.side_profile_window_ms = max(1.0, float(side_profile_settings.get("window_s", 0.9)) * 1000.0)
        self.side_profile_min_duration_ms = max(1.0, float(side_profile_settings.get("min_duration_s", 0.25)) * 1000.0)
        self.side_profile_min_displacement_car_lengths = max(
            0.0,
            float(side_profile_settings.get("min_displacement_car_lengths", 0.30)),
        )
        self.side_profile_min_aspect_ratio = max(0.1, float(side_profile_settings.get("min_aspect_ratio", 1.15)))
        self.side_profile_min_horizontal_motion_ratio = max(
            1.0,
            float(side_profile_settings.get("min_horizontal_motion_ratio", 4.0)),
        )
        self.side_profile_max_bottom_drift_ratio = max(
            0.0,
            float(side_profile_settings.get("max_bottom_drift_ratio", 0.08)),
        )
        self.side_profile_max_height_cv = max(0.0, float(side_profile_settings.get("max_height_cv", 0.18)))
        self.side_profile_max_width_cv = max(0.0, float(side_profile_settings.get("max_width_cv", 0.25)))
        self.side_profile_max_segment_ratio = max(1.0, float(side_profile_settings.get("max_segment_ratio", 2.2)))
        self.side_profile_background_samples = max(0, int(side_profile_settings.get("background_samples", 16)))
        self.side_profile_motion_threshold = max(1, int(side_profile_settings.get("motion_threshold", 22)))
        self.side_profile_roi_expand_x = max(0.0, float(side_profile_settings.get("roi_expand_x", 0.9)))
        self.side_profile_roi_expand_y = max(0.0, float(side_profile_settings.get("roi_expand_y", 0.25)))
        self.side_profile_min_motion_area = max(1, int(side_profile_settings.get("min_motion_area", 1000)))
        self.side_profile_min_motion_width_ratio = max(
            1.0,
            float(side_profile_settings.get("min_motion_width_ratio", 1.15)),
        )
        self.side_profile_max_speed_kmh = (
            None
            if side_profile_settings.get("max_speed_kmh") is None
            else float(side_profile_settings["max_speed_kmh"])
        )
        side_profile_default_lengths = {
            "car": 4.5,
            "truck": 8.0,
            "bus": 12.0,
            "motorcycle": 2.1,
        }
        side_profile_default_lengths.update(
            {
                str(label).strip().lower(): float(length_m)
                for label, length_m in dict(side_profile_settings.get("vehicle_lengths_m") or {}).items()
                if str(label).strip() and float(length_m) > 0.0
            }
        )
        self.side_profile_vehicle_lengths_m = side_profile_default_lengths
        self.dangerous_driving_speed_threshold_kmh = float(dangerous_driving_speed_threshold_kmh)
        self.aggregate_risk_label = self._normalize_aggregate_risk_label(aggregate_risk_label)
        self.aggregate_risk_sources = self._normalize_aggregate_risk_sources(aggregate_risk_sources)
        # dangerous_driving must be SUSTAINED, not momentary: the qualifying
        # condition (plate-metric speed + weaving) has to hold continuously for this
        # long before it is confirmed.
        self.dangerous_sustain_ms = float(dangerous_min_duration_s) * 1000.0
        self.object_behavior_dangerous_suppression_ms = max(
            0.0,
            float(object_behavior_dangerous_suppression_s) * 1000.0,
        )
        self.motion_weaving_state = MotionWeavingState(MotionWeavingConfig.from_runtime_config(weaving_config))
        # Per-track recent vehicle bbox widths, used to detect frame-exit clipping
        # (an abrupt width collapse) so the trajectory is not corrupted by the
        # truncated bbox as a vehicle leaves the frame.
        self._kin_width_history: dict[str, deque[float]] = {}
        self._side_profile_history: dict[str, deque[tuple[int, BoundingBox]]] = {}
        self.side_profile_background_gray: np.ndarray | None = None
        # Plate-metric speed: physically-grounded speed from the known plate width
        # (Z = f*W/w_px). If it is unavailable, speed stays unavailable.
        plate_metric_settings = dict(plate_metric_config or {})
        auto_focal_settings = dict(plate_metric_settings.get("auto_focal") or {})
        self.plate_metric_estimator: PlateMetricSpeedEstimator | None = None
        self.plate_metric_accept_speed = False
        self.plate_metric_reuse_ttl_ms = 0.0
        self.plate_metric_hold_ttl_ms = 0.0
        self.plate_metric_hold_decay_ms = 1.0
        configured_plate_focal = plate_metric_settings.get("focal_px")
        default_horizontal_fov_deg = plate_metric_settings.get("default_horizontal_fov_deg")
        # Auto focal fills in ONLY when no calibrated focal_px is configured: an
        # explicit calibration always beats the cruder per-scene VP estimate.
        self.plate_metric_auto_focal_enabled = bool(auto_focal_settings.get("enabled", False)) and not configured_plate_focal
        self._plate_metric_auto_focal_applied = False
        self._plate_metric_cache: dict[str, tuple[float, PlateMetricSpeedResult]] = {}
        self._plate_metric_speed_history: dict[str, deque[float]] = {}
        self._plate_metric_last_valid: dict[str, tuple[float, float, float]] = {}
        self._plate_metric_seen_tracks: set[str] = set()
        self._plate_observed_tracks: set[str] = set()
        default_plate_width_m = float(plate_metric_settings.get("plate_width_m", 0.520))
        configured_plate_widths = dict(plate_metric_settings.get("plate_width_m_by_vehicle") or {})
        self.plate_metric_default_plate_width_m = default_plate_width_m
        self.plate_metric_width_m_by_vehicle = {
            str(label).strip().lower(): float(width)
            for label, width in configured_plate_widths.items()
            if str(label).strip() and float(width) > 0.0
        }
        if bool(plate_metric_settings.get("enabled", False)) and (
            configured_plate_focal
            or self.plate_metric_auto_focal_enabled
            or default_horizontal_fov_deg is not None
        ):
            self.plate_metric_estimator = PlateMetricSpeedEstimator(
                focal_px=(
                    float(configured_plate_focal)
                    if configured_plate_focal
                    else None
                ),
                plate_width_m=default_plate_width_m,
                focal_calibration_frame_width_px=(
                    float(plate_metric_settings["focal_calibration_frame_width_px"])
                    if plate_metric_settings.get("focal_calibration_frame_width_px")
                    else None
                ),
                default_horizontal_fov_deg=(
                    None if default_horizontal_fov_deg is None else float(default_horizontal_fov_deg)
                ),
                min_plate_width_px=float(plate_metric_settings.get("min_plate_width_px", 28.0)),
                min_plate_aspect_ratio=float(plate_metric_settings.get("min_plate_aspect_ratio", 2.0)),
                max_plate_aspect_ratio=float(plate_metric_settings.get("max_plate_aspect_ratio", 8.5)),
                window_s=float(plate_metric_settings.get("window_s", 0.6)),
                min_observations=int(plate_metric_settings.get("min_observations", 8)),
                min_windows=int(plate_metric_settings.get("min_windows", 3)),
                history_seconds=float(plate_metric_settings.get("history_seconds", 2.5)),
                require_gradient_refine=bool(plate_metric_settings.get("require_gradient_refine", True)),
                max_speed_kmh=float(plate_metric_settings.get("max_speed_kmh", 200.0)),
                short_window_enabled=bool(plate_metric_settings.get("short_window_enabled", False)),
                short_min_observations=int(plate_metric_settings.get("short_min_observations", 4)),
                short_min_duration_s=float(plate_metric_settings.get("short_min_duration_s", 0.20)),
                short_max_segment_ratio=float(plate_metric_settings.get("short_max_segment_ratio", 2.0)),
            )
            self.plate_metric_accept_speed = bool(plate_metric_settings.get("enabled", True))
            self.plate_metric_reuse_ttl_ms = float(plate_metric_settings.get("reuse_ttl_ms", 800.0))
            self.plate_metric_hold_ttl_ms = float(plate_metric_settings.get("hold_ttl_ms", 0.0))
            self.plate_metric_hold_decay_ms = max(1.0, float(plate_metric_settings.get("hold_decay_ms", 1.0)))
            self._apply_auto_focal_from_calibration()
        self.async_scene_calibration_enabled = bool(enable_async_scene_calibration) and not self.scene_calibration.ready
        self.async_scene_calibration_bootstrap_frames = max(1, int(async_scene_calibration_bootstrap_frames))
        self.async_scene_max_bootstrap_frames = max(
            self.async_scene_calibration_bootstrap_frames,
            int(async_scene_max_calibration_bootstrap_frames),
        )
        self.async_scene_min_calibration_confidence = float(async_scene_min_calibration_confidence)
        self.async_scene_max_attempts = max(1, int(async_scene_max_attempts))
        self.ocr_consensus_window_frames = ocr_consensus_window_frames
        self.min_vehicle_visible_ratio = min_vehicle_visible_ratio
        self.exit_face_min_confidence = exit_face_min_confidence
        self.face_primary_min_confidence = face_primary_min_confidence
        self.phone_history: dict[str, deque[bool]] = {}
        self.phone_pose_history: dict[str, deque[bool]] = {}
        self.pose_debug_enabled = bool(os.environ.get("POSE_DEBUG"))
        self._last_pose_debug: dict | None = None
        self._last_smoking_debug: dict | None = None
        self.pose_debug_metrics: list[dict] = []
        self.smoking_history: dict[str, deque[bool]] = {}
        self.smoking_pose_history: dict[str, deque[bool]] = {}
        # Phone/smoking can temporarily mask the object detector while the same
        # action continues. Suppression is therefore time-bounded; it must not
        # erase an independent motion violation later in the same vehicle track.
        self._object_behavior_suppress_until_ms: dict[str, float] = {}
        # First timestamp (ms) at which the dangerous_driving condition started
        # holding continuously for a track; used for the duration filter above.
        self._dangerous_since: dict[str, float] = {}
        self._slalom_since: dict[str, float] = {}
        self._attention_since: dict[str, float] = {}
        self._looking_back_since: dict[str, float] = {}
        self._looking_back_yaw_history: dict[str, deque[tuple[float, float]]] = {}
        self.cabin_label_streaks: dict[tuple[str, str], int] = {}
        self.helmet_history: dict[str, deque[str]] = {}
        self.helmet_cache: dict[str, list[ObjectDetectionResult]] = {}
        self.weather_history: deque[str] = deque(maxlen=self.weather_window_frames)
        self.weather_cache: WeatherClassificationResult | None = None
        self.weather_sample_count = 0
        self.vehicle_type_cache: dict[str, VehicleBodyTypeResult] = {}
        self.vehicle_type_votes: dict[str, Counter[str]] = {}
        self.vehicle_type_confidence_sums: dict[str, dict[str, float]] = {}
        self.vehicle_color_cache: dict[str, tuple[str, float]] = {}
        self.face_orientation_history: dict[str, deque] = {}
        self.face_orientation_cache: dict[str, tuple[str, FaceOrientationResult]] = {}
        self.fatigue_state: dict[str, object] = {}
        self.fatigue_cache: dict[str, FatigueFrameMetrics] = {}
        self.driver_action_history: dict[str, deque[tuple[str, float]]] = {}
        self.driver_action_cache: dict[str, list[tuple[str, float]]] = {}
        self.driver_yawn_history: dict[str, deque[tuple[str, float]]] = {}
        self.driver_yawn_cache: dict[str, tuple[str, float] | None] = {}
        self.cabin_cache: dict[str, CabinCacheState] = {}
        self.support_promotion_until: dict[str, int] = {}
        self.plate_runtime_state: dict[str, PlateRuntimeState] = {}
        self.fatigue_metrics: list[dict[str, object]] = []
        self.trajectory_metrics: list[dict[str, object]] = []
        self.speed_metrics: list[dict[str, object]] = []
        self.kinematics_state: dict[str, TrackKinematicsState] = {}
        self.pending_contact_history: dict[str, deque[tuple[int, tuple[float, float]]]] = {}
        self._async_scene_lock = threading.Lock()
        self._async_scene_bootstrap: SceneGeometryBootstrapV2 | None = (
            SceneGeometryBootstrapV2(calibration_bootstrap_frames=self.async_scene_max_bootstrap_frames)
            if self.async_scene_calibration_enabled
            else None
        )
        self._async_scene_worker: threading.Thread | None = None
        self._async_scene_result: SceneCalibration | None = None
        self._async_scene_attempts = 0
        self._async_scene_next_bootstrap_frames = self.async_scene_calibration_bootstrap_frames
        self._async_scene_error: str | None = None
        self.ocr_history: dict[str, deque[OCRResult]] = {}
        self.anchor_state: dict[str, DriverAnchorState] = {}
        self.track_sample_counts: dict[str, int] = {}
        self.annotated_frames: list[np.ndarray] = []
        self.annotated_fps: float = 10.0
        self.plate_regex = re.compile(r"^[0-9]{2}[A-Z]{1,3}[0-9]{2,4}$")

    def _downscale(self, frame, width: int, height: int):  # noqa: ANN001
        frame_height, frame_width = frame.shape[:2]
        target_width, target_height = width, height
        if (frame_width >= frame_height) != (target_width >= target_height):
            # portrait input with a landscape target (or vice versa): swap the
            # target box instead of stretching the frame across orientations
            target_width, target_height = target_height, target_width
        source_aspect = frame_width / max(frame_height, 1)
        target_aspect = target_width / max(target_height, 1)
        if abs(source_aspect - target_aspect) <= 0.05 * target_aspect:
            return cv2.resize(frame, (target_width, target_height))
        # aspect-preserving fit inside the target box (no distortion)
        scale = min(target_width / frame_width, target_height / frame_height)
        new_width = max(2, int(round(frame_width * scale)))
        new_height = max(2, int(round(frame_height * scale)))
        return cv2.resize(frame, (new_width, new_height))

    def _blur_variance(self, frame) -> float:  # noqa: ANN001
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        return float(cv2.Laplacian(gray, cv2.CV_64F).var())

    def _iou(self, first: BoundingBox | None, second: BoundingBox | None) -> float:
        if first is None or second is None:
            return 0.0
        x_left = max(first.x_min, second.x_min)
        y_top = max(first.y_min, second.y_min)
        x_right = min(first.x_max, second.x_max)
        y_bottom = min(first.y_max, second.y_max)
        if x_right <= x_left or y_bottom <= y_top:
            return 0.0
        intersection = (x_right - x_left) * (y_bottom - y_top)
        union = first.area + second.area - intersection
        return float(intersection / union) if union else 0.0

    def _crop_with_bbox(
        self,
        frame: np.ndarray,
        bbox: BoundingBox | None,
        fallback_to_full_frame: bool = True,
    ) -> np.ndarray:
        if bbox is None:
            return frame if fallback_to_full_frame else frame[0:0, 0:0]
        crop = frame[bbox.y_min:bbox.y_max, bbox.x_min:bbox.x_max]
        if crop.size == 0:
            return frame if fallback_to_full_frame else frame[0:0, 0:0]
        return crop

    def _scale_bbox(self, bbox: BoundingBox | None, source_frame: np.ndarray, target_frame: np.ndarray) -> BoundingBox | None:
        if bbox is None:
            return None
        scale_x = target_frame.shape[1] / float(source_frame.shape[1])
        scale_y = target_frame.shape[0] / float(source_frame.shape[0])
        return BoundingBox(
            x_min=max(0, int(bbox.x_min * scale_x)),
            y_min=max(0, int(bbox.y_min * scale_y)),
            x_max=max(1, int(bbox.x_max * scale_x)),
            y_max=max(1, int(bbox.y_max * scale_y)),
        )

    def _scale_track(self, track: Track, source_frame: np.ndarray, target_frame: np.ndarray) -> Track:
        scaled_bbox = self._scale_bbox(track.bbox, source_frame, target_frame)
        if scaled_bbox is None:
            msg = f"Track bbox scale edilemedi: {track.track_id}"
            raise ValueError(msg)
        return Track(
            track_id=track.track_id,
            bbox=scaled_bbox,
            center_x=(scaled_bbox.x_min + scaled_bbox.x_max) / 2.0,
            center_y=(scaled_bbox.y_min + scaled_bbox.y_max) / 2.0,
            age=track.age,
            miss_count=track.miss_count,
            vehicle_conf=track.vehicle_conf,
            area_ratio=track.area_ratio,
            total_displacement_px=track.total_displacement_px,
            motion_score=track.motion_score,
            stationary_frames=track.stationary_frames,
            velocity_px=track.velocity_px,
            state=track.state,
            updated_in_frame=track.updated_in_frame,
            vehicle_label=track.vehicle_label,
        )

    def _vehicle_type_for_track(
        self,
        *,
        track: Track,
        frame: np.ndarray,
        vehicle_bbox: BoundingBox | None,
        sample_count: int,
    ) -> VehicleBodyTypeResult | None:
        if self.vehicle_type_classifier is None:
            return VehicleBodyTypeClassifier.fallback(track.vehicle_label, track.vehicle_conf)
        track_id = str(track.track_id)
        should_run = (
            track_id not in self.vehicle_type_cache
            or sample_count % self.vehicle_type_run_interval_frames == 0
        )
        if should_run and vehicle_bbox is not None:
            try:
                result = self.vehicle_type_classifier.predict_vehicle(
                    frame,
                    vehicle_bbox,
                    coarse_label=track.vehicle_label,
                    coarse_confidence=track.vehicle_conf,
                )
            except Exception:  # noqa: BLE001 - support classifier must not crash core inference
                result = VehicleBodyTypeClassifier.fallback(track.vehicle_label, track.vehicle_conf)
            coarse_body_fallback = result.model_name == "yolo-coco" and result.vehicle_type in {"car", "truck"}
            if result.vehicle_type is not None and not coarse_body_fallback:
                votes = self.vehicle_type_votes.setdefault(track_id, Counter())
                confidence_sums = self.vehicle_type_confidence_sums.setdefault(track_id, {})
                votes[result.vehicle_type] += 1
                confidence_sums[result.vehicle_type] = (
                    confidence_sums.get(result.vehicle_type, 0.0) + float(result.confidence or 0.0)
                )
                best_type, _best_count = max(
                    votes.items(),
                    key=lambda item: (
                        item[1],
                        confidence_sums.get(item[0], 0.0) / max(1, item[1]),
                    ),
                )
                best_conf = confidence_sums.get(best_type, 0.0) / max(1, votes[best_type])
                self.vehicle_type_cache[track_id] = VehicleBodyTypeResult(
                    vehicle_type=best_type,
                    confidence=best_conf,
                    display_label=VehicleBodyTypeClassifier.DISPLAY_LABELS.get(
                        best_type,
                        best_type.replace("_", " ").title(),
                    ),
                    model_name=result.model_name,
                )
        cached = self.vehicle_type_cache.get(track_id)
        if cached is not None:
            return cached
        return VehicleBodyTypeClassifier.fallback(track.vehicle_label, track.vehicle_conf)

    def _vehicle_color_for_track(
        self,
        *,
        track: Track,
        frame: np.ndarray,
        vehicle_bbox: BoundingBox | None,
    ) -> tuple[str | None, float | None]:
        track_id = str(track.track_id)
        if vehicle_bbox is not None:
            if self.vehicle_color_classifier is not None:
                result = self.vehicle_color_classifier.predict_vehicle(frame, vehicle_bbox)
            else:
                result = estimate_vehicle_color(frame, vehicle_bbox)
            if result is not None:
                self.vehicle_color_cache[track_id] = (result.color, result.confidence)
        cached = self.vehicle_color_cache.get(track_id)
        if cached is None:
            return None, None
        return cached

    def _source_tracks_for_scene_calibration(self, selection, low_frame: np.ndarray, source_frame: np.ndarray) -> list[Track]:  # noqa: ANN001
        preferred_tracks = selection.active_tracks if selection.active_tracks else selection.visible_tracks
        return [self._scale_track(track, low_frame, source_frame) for track in preferred_tracks]

    def _maybe_feed_async_scene_calibration(self, calibration_frame: np.ndarray, calibration_tracks: list[Track]) -> None:
        if not self.async_scene_calibration_enabled or self.scene_calibration.ready:
            return
        self._poll_async_scene_calibration()
        bootstrap = self._async_scene_bootstrap
        if bootstrap is None:
            return
        bootstrap.add_sample(calibration_frame, calibration_tracks)
        self._maybe_start_async_scene_calibration()

    def _clone_async_scene_bootstrap(self) -> SceneGeometryBootstrapV2 | None:
        source = self._async_scene_bootstrap
        if source is None or int(getattr(source, "sampled_frames", 0)) <= 0:
            return None
        snapshot = SceneGeometryBootstrapV2(
            calibration_bootstrap_frames=int(getattr(source, "sampled_frames", self._async_scene_next_bootstrap_frames)),
        )
        snapshot.sampled_frames = int(getattr(source, "sampled_frames", 0))
        snapshot.track_points = list(getattr(source, "track_points", []))
        background_gray = getattr(source, "background_gray", None)
        snapshot.background_gray = None if background_gray is None else background_gray.copy()
        snapshot.frame_shape = getattr(source, "frame_shape", None)
        return snapshot

    def _maybe_start_async_scene_calibration(self) -> None:
        bootstrap = self._async_scene_bootstrap
        if bootstrap is None or self.scene_calibration.ready:
            return
        if self._async_scene_worker is not None and self._async_scene_worker.is_alive():
            return
        if self._async_scene_attempts >= self.async_scene_max_attempts:
            return
        if int(getattr(bootstrap, "sampled_frames", 0)) < self._async_scene_next_bootstrap_frames:
            return
        snapshot = self._clone_async_scene_bootstrap()
        if snapshot is None:
            return
        self._start_async_scene_calibration(snapshot)

    def _start_async_scene_calibration(self, bootstrap: SceneGeometryBootstrapV2) -> None:
        if self._async_scene_worker is not None and self._async_scene_worker.is_alive():
            return

        def worker() -> None:
            try:
                calibration = bootstrap.finalize(
                    min_calibration_confidence=self.async_scene_min_calibration_confidence,
                    use_globustvp=False,
                )
            except Exception as exc:  # noqa: BLE001
                calibration = _empty_scene_calibration(f"async_calibration_failed:{exc}")
            with self._async_scene_lock:
                self._async_scene_result = calibration

        self._async_scene_worker = threading.Thread(target=worker, name="scene-calibration-live", daemon=True)
        self._async_scene_worker.start()

    def _poll_async_scene_calibration(self) -> None:
        if not self.async_scene_calibration_enabled:
            return
        with self._async_scene_lock:
            calibration = self._async_scene_result
            self._async_scene_result = None
        if calibration is None:
            return
        self._async_scene_attempts += 1
        self.scene_calibration = calibration
        self._apply_auto_focal_from_calibration()
        if calibration.ready:
            self.async_scene_calibration_enabled = False
            self._backfill_kinematics_after_calibration()
            return
        if self._async_scene_attempts >= self.async_scene_max_attempts:
            self.async_scene_calibration_enabled = False
            return
        self._async_scene_next_bootstrap_frames = min(
            self.async_scene_calibration_bootstrap_frames * (2 ** self._async_scene_attempts),
            self.async_scene_max_bootstrap_frames,
        )
        self._maybe_start_async_scene_calibration()

    def _backfill_kinematics_after_calibration(self) -> None:
        self._refresh_live_calibration_span_from_pending_history()
        self.kinematics_state = {}
        for track_id, points in list(self.pending_contact_history.items()):
            state = self.kinematics_state.setdefault(
                track_id,
                build_track_kinematics_state(
                    trajectory_history_frames=self.trajectory_history_frames,
                    speed_window_frames=self.speed_window_frames,
                    contact_point_window_frames=self.contact_point_window_frames,
                ),
            )
            for timestamp_ms, image_point in points:
                world_point = self.scene_calibration.project_ground_point(image_point)
                if world_point is None:
                    continue
                state.image_history.append((int(timestamp_ms), image_point))
                state.world_history.append((int(timestamp_ms), world_point))
                self._update_track_heading(state)

    def _record_pending_contact_point(
        self,
        *,
        track_id: str,
        image_point: tuple[float, float],
        timestamp_ms: int,
    ) -> None:
        history = self.pending_contact_history.setdefault(
            track_id,
            deque(maxlen=max(self.trajectory_history_frames * 2, self.speed_window_frames * 4, 12)),
        )
        history.append((timestamp_ms, image_point))

    def _update_track_heading(self, state: TrackKinematicsState) -> None:
        if len(state.world_history) < 2:
            return
        _prev_timestamp_ms, prev_world_point = state.world_history[-2]
        _timestamp_ms, world_point = state.world_history[-1]
        delta_x = float(world_point[0] - prev_world_point[0])
        delta_y = float(world_point[1] - prev_world_point[1])
        if abs(delta_x) + abs(delta_y) > 1e-6:
            state.heading_deg = float(math.degrees(math.atan2(delta_x, delta_y)))

    def _refresh_live_calibration_span_from_pending_history(self) -> None:
        if not self.scene_calibration.ready:
            return
        longitudinal_values: list[float] = []
        lateral_values: list[float] = []
        for points in self.pending_contact_history.values():
            for _timestamp_ms, image_point in points:
                world_point = self.scene_calibration.project_ground_point(image_point)
                if world_point is None:
                    continue
                lateral_values.append(float(world_point[0]))
                longitudinal_values.append(float(world_point[1]))
        if len(longitudinal_values) < 2:
            return
        old_min = self.scene_calibration.track_longitudinal_min_m
        old_max = self.scene_calibration.track_longitudinal_max_m
        new_min = float(min(longitudinal_values)) if old_min is None else min(float(old_min), float(min(longitudinal_values)))
        new_max = float(max(longitudinal_values)) if old_max is None else max(float(old_max), float(max(longitudinal_values)))
        changed = old_min is None or old_max is None or abs(new_min - float(old_min)) > 0.05 or abs(new_max - float(old_max)) > 0.05
        if not changed:
            return
        self.scene_calibration.track_longitudinal_min_m = new_min
        self.scene_calibration.track_longitudinal_max_m = new_max
        if lateral_values:
            old_lateral_min = self.scene_calibration.track_lateral_min_m
            old_lateral_max = self.scene_calibration.track_lateral_max_m
            self.scene_calibration.track_lateral_min_m = (
                float(min(lateral_values))
                if old_lateral_min is None
                else min(float(old_lateral_min), float(min(lateral_values)))
            )
            self.scene_calibration.track_lateral_max_m = (
                float(max(lateral_values))
                if old_lateral_max is None
                else max(float(old_lateral_max), float(max(lateral_values)))
            )

    def _vehicle_near_edge(
        self,
        vehicle_bbox: BoundingBox,
        frame_shape: tuple[int, int, int] | tuple[int, int],
    ) -> bool:
        margin_x = max(8, int(int(frame_shape[1]) * self.anchor_exit_edge_margin_ratio))
        margin_y = max(8, int(int(frame_shape[0]) * self.anchor_exit_edge_margin_ratio))
        return (
            vehicle_bbox.x_min <= margin_x
            or vehicle_bbox.y_min <= margin_y
            or vehicle_bbox.x_max >= int(frame_shape[1]) - margin_x
            or vehicle_bbox.y_max >= int(frame_shape[0]) - margin_y
        )

    def _vehicle_visible_ratio(
        self,
        vehicle_bbox: BoundingBox,
        frame_shape: tuple[int, int, int] | tuple[int, int],
    ) -> float:
        width = max(1, vehicle_bbox.x_max - vehicle_bbox.x_min)
        height = max(1, vehicle_bbox.y_max - vehicle_bbox.y_min)
        intended_area = width * height
        clipped = BoundingBox(
            x_min=max(0, vehicle_bbox.x_min),
            y_min=max(0, vehicle_bbox.y_min),
            x_max=min(int(frame_shape[1]), vehicle_bbox.x_max),
            y_max=min(int(frame_shape[0]), vehicle_bbox.y_max),
        )
        return clipped.area / float(intended_area)

    def _face_allowed(
        self,
        face_bbox: BoundingBox,
        vehicle_bbox: BoundingBox,
    ) -> bool:
        if (
            face_bbox.x_min < vehicle_bbox.x_min
            or face_bbox.y_min < vehicle_bbox.y_min
            or face_bbox.x_max > vehicle_bbox.x_max
            or face_bbox.y_max > vehicle_bbox.y_max
        ):
            return False
        vehicle_height = max(1.0, float(vehicle_bbox.y_max - vehicle_bbox.y_min))
        vehicle_area = max(1.0, float(vehicle_bbox.area))
        face_center_y = (face_bbox.y_min + face_bbox.y_max) / 2.0
        y_ratio = (face_center_y - vehicle_bbox.y_min) / vehicle_height
        face_area_ratio = face_bbox.area / vehicle_area
        return y_ratio <= self.max_face_center_y_ratio and face_area_ratio >= self.min_face_area_ratio

    def _face_search_roi_bbox(
        self,
        vehicle_bbox: BoundingBox,
        frame_shape: tuple[int, int, int] | tuple[int, int],
    ) -> BoundingBox:
        vehicle_width = max(1, vehicle_bbox.x_max - vehicle_bbox.x_min)
        vehicle_height = max(1, vehicle_bbox.y_max - vehicle_bbox.y_min)
        side_margin = int(vehicle_width * self.face_search_side_margin_ratio)
        top_offset = int(vehicle_height * self.face_search_top_offset_ratio)
        search_height = max(24, int(vehicle_height * self.face_search_height_ratio))
        x_min = max(0, vehicle_bbox.x_min + side_margin)
        x_max = min(int(frame_shape[1]), vehicle_bbox.x_max - side_margin)
        y_min = max(0, vehicle_bbox.y_min + top_offset)
        y_max = min(int(frame_shape[0]), y_min + search_height)
        if x_max <= x_min:
            x_min = max(0, vehicle_bbox.x_min)
            x_max = min(int(frame_shape[1]), vehicle_bbox.x_max)
        if y_max <= y_min:
            y_min = max(0, vehicle_bbox.y_min)
            y_max = min(int(frame_shape[0]), vehicle_bbox.y_max)
        return BoundingBox(
            x_min=x_min,
            y_min=y_min,
            x_max=max(x_min + 1, x_max),
            y_max=max(y_min + 1, y_max),
        )

    def _face_selection_score(
        self,
        face_bbox: BoundingBox,
        vehicle_bbox: BoundingBox,
        previous_face_bbox: BoundingBox | None,
    ) -> tuple[float, float, float]:
        vehicle_width = max(1.0, float(vehicle_bbox.x_max - vehicle_bbox.x_min))
        vehicle_height = max(1.0, float(vehicle_bbox.y_max - vehicle_bbox.y_min))
        vehicle_area = max(1.0, float(vehicle_bbox.area))
        face_center_x = (face_bbox.x_min + face_bbox.x_max) / 2.0
        face_center_y = (face_bbox.y_min + face_bbox.y_max) / 2.0
        right_ratio = (face_center_x - vehicle_bbox.x_min) / vehicle_width
        upper_position = 1.0 - ((face_center_y - vehicle_bbox.y_min) / vehicle_height)
        face_size = min(1.0, face_bbox.area / (vehicle_area * 0.08))
        previous_iou = self._iou(face_bbox, previous_face_bbox)
        score = (
            self.face_right_bias_weight * max(0.0, right_ratio)
            + self.face_previous_iou_weight * max(0.0, previous_iou)
            + self.face_size_weight * max(0.0, face_size)
            + self.face_upper_weight * max(0.0, upper_position)
        )
        return score, right_ratio, previous_iou

    def _face_jump_allowed(
        self,
        face_bbox: BoundingBox,
        vehicle_bbox: BoundingBox,
        previous_face_bbox: BoundingBox | None,
    ) -> bool:
        if previous_face_bbox is None:
            return True
        vehicle_width = max(1.0, float(vehicle_bbox.x_max - vehicle_bbox.x_min))
        vehicle_height = max(1.0, float(vehicle_bbox.y_max - vehicle_bbox.y_min))
        face_center_x = (face_bbox.x_min + face_bbox.x_max) / 2.0
        face_center_y = (face_bbox.y_min + face_bbox.y_max) / 2.0
        previous_center_x = (previous_face_bbox.x_min + previous_face_bbox.x_max) / 2.0
        previous_center_y = (previous_face_bbox.y_min + previous_face_bbox.y_max) / 2.0
        x_ratio = abs(face_center_x - previous_center_x) / vehicle_width
        y_ratio = abs(face_center_y - previous_center_y) / vehicle_height
        return x_ratio <= self.max_face_jump_x_ratio and y_ratio <= self.max_face_jump_y_ratio

    def _select_driver_face(
        self,
        faces: list[FaceAnchorResult],
        vehicle_bbox: BoundingBox,
        previous_face_bbox: BoundingBox | None,
        vehicle_near_edge: bool,
    ) -> tuple[BoundingBox | None, list[str]]:
        tags: list[str] = []
        allowed_faces: list[BoundingBox] = []
        rejected_low_position = False
        for face in faces:
            if not self._face_allowed(face.bbox, vehicle_bbox):
                rejected_low_position = True
                continue
            allowed_faces.append(face.bbox)
        if rejected_low_position:
            tags.append("driver_face_rejected_low_position")
        valid_faces = allowed_faces
        if vehicle_near_edge and previous_face_bbox is not None and allowed_faces:
            edge_matched = [
                bbox
                for bbox in allowed_faces
                if self._iou(bbox, previous_face_bbox) >= self.anchor_exit_previous_iou_min
            ]
            if edge_matched:
                valid_faces = edge_matched
            else:
                # Exit phase: apparent motion peaks right when the driver is
                # closest, so the previous-face IoU can hit zero on every
                # candidate. Rejecting them all loses the most detectable
                # frames; keep the allowed set and let the jump/wrong-side
                # checks arbitrate instead.
                tags.append("driver_face_edge_iou_fallback")
        if not valid_faces:
            return None, tags
        stable_faces = [
            bbox for bbox in valid_faces if self._face_jump_allowed(bbox, vehicle_bbox, previous_face_bbox)
        ]
        if previous_face_bbox is not None and stable_faces:
            if len(stable_faces) != len(valid_faces):
                tags.append("driver_face_rejected_large_jump")
            valid_faces = stable_faces
        if len(valid_faces) == 1:
            score, right_ratio, previous_iou = self._face_selection_score(valid_faces[0], vehicle_bbox, previous_face_bbox)
            if previous_iou >= self.previous_face_keep_iou_min or right_ratio >= self.min_single_face_right_ratio:
                tags.append("driver_face_selected_single")
                return valid_faces[0], tags
            if (
                vehicle_near_edge
                and previous_face_bbox is not None
                and self._face_jump_allowed(valid_faces[0], vehicle_bbox, previous_face_bbox)
            ):
                # The frame edge clips the vehicle box during exit, which
                # skews right_ratio against the true cabin geometry. Motion
                # continuity with the already-tracked driver face outweighs
                # the side prior here.
                tags.append("driver_face_selected_edge_continuity")
                return valid_faces[0], tags
            tags.append("driver_face_rejected_wrong_side")
            return None, tags
        selected = max(valid_faces, key=lambda bbox: self._face_selection_score(bbox, vehicle_bbox, previous_face_bbox)[0])
        tags.append("driver_face_selected_rightmost")
        return selected, tags

    def _driver_roi_from_face(
        self,
        face_bbox: BoundingBox,
        frame_shape: tuple[int, int, int] | tuple[int, int],
        vehicle_bbox: BoundingBox,
    ) -> BoundingBox:
        face_width = face_bbox.x_max - face_bbox.x_min
        face_height = face_bbox.y_max - face_bbox.y_min
        center_x = (face_bbox.x_min + face_bbox.x_max) / 2.0
        center_y = (face_bbox.y_min + face_bbox.y_max) / 2.0 + (face_height * self.driver_roi_vertical_shift)
        roi_width = max(24, int(face_width * self.driver_roi_width_multiplier))
        roi_height = max(24, int(face_height * self.driver_roi_height_multiplier))
        x_min = max(vehicle_bbox.x_min, int(center_x - (roi_width / 2.0)))
        y_min = max(vehicle_bbox.y_min, int(center_y - (roi_height / 2.0)))
        x_max = min(min(int(frame_shape[1]), vehicle_bbox.x_max), x_min + roi_width)
        y_max = min(min(int(frame_shape[0]), vehicle_bbox.y_max), y_min + roi_height)
        return BoundingBox(
            x_min=x_min,
            y_min=y_min,
            x_max=max(x_min + 1, x_max),
            y_max=max(y_min + 1, y_max),
        )

    def _clear_anchor_dependent_state(self, track_id: str) -> None:
        phone_history = self.phone_history.get(track_id)
        if phone_history is not None:
            phone_history.clear()
        self.face_orientation_cache.pop(track_id, None)
        self.face_orientation_history.pop(track_id, None)
        self._attention_since.pop(track_id, None)
        self._looking_back_since.pop(track_id, None)
        self.fatigue_cache.pop(track_id, None)
        self.fatigue_state.pop(track_id, None)
        self.driver_action_history.pop(track_id, None)
        self.driver_action_cache.pop(track_id, None)
        self.driver_yawn_history.pop(track_id, None)
        self.driver_yawn_cache.pop(track_id, None)

    def _clear_track_runtime_state(self, track_id: str) -> None:
        self._clear_anchor_dependent_state(track_id)
        phone_pose_history = self.phone_pose_history.get(track_id)
        if phone_pose_history is not None:
            phone_pose_history.clear()
        self._object_behavior_suppress_until_ms.pop(track_id, None)
        self._dangerous_since.pop(track_id, None)
        self._slalom_since.pop(track_id, None)
        self.motion_weaving_state.clear(track_id)
        self._kin_width_history.pop(track_id, None)
        self._side_profile_history.pop(track_id, None)
        smoking_history = self.smoking_history.get(track_id)
        if smoking_history is not None:
            smoking_history.clear()
        smoking_pose_history = self.smoking_pose_history.get(track_id)
        if smoking_pose_history is not None:
            smoking_pose_history.clear()
        helmet_history = getattr(self, "helmet_history", {}).get(track_id)
        if helmet_history is not None:
            helmet_history.clear()
        getattr(self, "helmet_cache", {}).pop(track_id, None)
        self.vehicle_type_cache.pop(track_id, None)
        self.vehicle_type_votes.pop(track_id, None)
        self.vehicle_type_confidence_sums.pop(track_id, None)
        self.vehicle_color_cache.pop(track_id, None)
        anchor_state = self.anchor_state.get(track_id)
        if anchor_state is not None:
            anchor_state.smoking_roi_bbox = None
            anchor_state.smoking_missing_frames = 0
        self.cabin_cache.pop(track_id, None)
        self.support_promotion_until.pop(track_id, None)
        self.plate_runtime_state.pop(track_id, None)
        self.ocr_history.pop(track_id, None)
        self._plate_metric_cache.pop(track_id, None)
        self._plate_metric_speed_history.pop(track_id, None)
        self._plate_metric_last_valid.pop(track_id, None)
        self._plate_metric_seen_tracks.discard(track_id)
        self._plate_observed_tracks.discard(track_id)
        if self.plate_metric_estimator is not None:
            self.plate_metric_estimator.reset_track(track_id)
        kinematics_state = self.kinematics_state.get(track_id)
        if kinematics_state is not None:
            clear_track_kinematics_state(kinematics_state)

    def _compute_duration_frames(self, duration_seconds: float, sampled_frame_ms: int) -> int:
        if sampled_frame_ms <= 0:
            return 1
        return max(1, int(np.ceil((duration_seconds * 1000.0) / float(sampled_frame_ms))))

    def _support_interval_frames(
        self,
        *,
        track_id: str,
        sample_count: int,
        normal_interval: int,
        promoted_interval: int,
        new_track_boost_frames: int,
    ) -> int:
        if sample_count <= 1:
            return 1
        promoted_until = self.support_promotion_until.get(track_id, 0)
        if sample_count <= new_track_boost_frames or sample_count <= promoted_until:
            return max(1, promoted_interval)
        return max(1, normal_interval)

    def _should_run_support_signal(
        self,
        *,
        track_id: str,
        sample_count: int,
        normal_interval: int,
        promoted_interval: int,
        new_track_boost_frames: int,
    ) -> bool:
        interval = self._support_interval_frames(
            track_id=track_id,
            sample_count=sample_count,
            normal_interval=normal_interval,
            promoted_interval=promoted_interval,
            new_track_boost_frames=new_track_boost_frames,
        )
        return sample_count <= 1 or ((sample_count - 1) % interval == 0)

    def _plate_state(self, track_id: str) -> PlateRuntimeState:
        state = self.plate_runtime_state.get(track_id)
        if state is None:
            state = PlateRuntimeState(observations=deque(maxlen=self.plate_lock_window_frames))
            self.plate_runtime_state[track_id] = state
        return state

    def _update_plate_lock_state(
        self,
        *,
        track_id: str,
        plate_bbox: BoundingBox | None,
        ocr_result: OCRResult,
        force_fast_mode: bool = False,
    ) -> None:
        state = self._plate_state(track_id)
        state.observations.append(
            PlateObservation(
                text=ocr_result.text,
                confidence=ocr_result.confidence,
                bbox=plate_bbox,
            )
        )
        state.last_plate_bbox = plate_bbox
        state.last_plate_conf = ocr_result.confidence
        state.last_ocr_result = OCRResult(
            text=ocr_result.text,
            confidence=ocr_result.confidence,
            bbox=plate_bbox,
        )
        if force_fast_mode:
            state.locked = False
            return
        if ocr_result.text is None or ocr_result.confidence is None or ocr_result.confidence < self.plate_unlock_min_confidence:
            state.locked = False
            return
        observations = list(state.observations)[-self.plate_lock_window_frames:]
        matching = [item for item in observations if item.text == ocr_result.text and item.confidence is not None]
        if len(matching) < self.plate_lock_min_same_text_count:
            state.locked = False
            return
        avg_conf = statistics.fmean(float(item.confidence) for item in matching if item.confidence is not None)
        if avg_conf < self.plate_lock_min_avg_confidence:
            state.locked = False
            return
        matching_boxes = [item.bbox for item in matching if item.bbox is not None]
        if len(matching_boxes) >= 2:
            min_iou = min(
                self._iou(first, second)
                for first, second in zip(matching_boxes, matching_boxes[1:], strict=False)
            )
            if min_iou < self.plate_lock_min_bbox_iou:
                state.locked = False
                return
        state.locked = True

    def _should_run_plate_detector(
        self,
        *,
        track_id: str,
        sample_count: int,
    ) -> bool:
        # OCR lock may reuse text, but metric speed needs a plate position
        # measured on the current frame. Keep geometry sampling independent
        # from the less frequent OCR schedule whenever plate speed is active.
        if self.plate_metric_estimator is not None and self.plate_metric_accept_speed:
            return True
        state = self._plate_state(track_id)
        if state.last_plate_bbox is None:
            return True
        if not state.locked:
            return True
        return ((sample_count - 1) % self.locked_plate_interval_frames) == 0

    def _should_run_ocr(
        self,
        *,
        track_id: str,
        sample_count: int,
    ) -> bool:
        state = self._plate_state(track_id)
        if state.last_ocr_result is None:
            return True
        if not state.locked:
            return (sample_count % max(1, self.ocr_stride)) == 0 or track_id not in self.ocr_history
        return ((sample_count - 1) % self.locked_ocr_interval_frames) == 0

    def _resolve_driver_anchor(
        self,
        track_id: str,
        frame: np.ndarray,
        vehicle_bbox: BoundingBox,
    ) -> tuple[BoundingBox | None, BoundingBox | None, float | None, list[str], float]:
        state = self.anchor_state.setdefault(track_id, DriverAnchorState())
        previous_face_bbox = state.face_bbox
        vehicle_near_edge = self._vehicle_near_edge(vehicle_bbox, frame.shape)
        visible_ratio = self._vehicle_visible_ratio(vehicle_bbox, frame.shape)
        face_search_bbox = self._face_search_roi_bbox(vehicle_bbox, frame.shape)
        face_candidates = self.face_anchor_model.detect_roi(frame, face_search_bbox)
        primary_candidates = [
            candidate for candidate in face_candidates if candidate.confidence >= self.face_primary_min_confidence
        ]
        selected_face_bbox, tags = self._select_driver_face(
            primary_candidates,
            vehicle_bbox,
            previous_face_bbox,
            vehicle_near_edge,
        )
        if (
            selected_face_bbox is None
            and previous_face_bbox is not None
            and len(face_candidates) > len(primary_candidates)
        ):
            # Rescue tier: the detector reports candidates down to
            # rescue_min_confidence. Accept one only when it is
            # motion-consistent with the already-tracked driver face, so
            # blurred exit frames regain their anchor without ever seeding a
            # brand-new low-confidence face.
            rescue_bbox, rescue_tags = self._select_driver_face(
                face_candidates,
                vehicle_bbox,
                previous_face_bbox,
                vehicle_near_edge,
            )
            if rescue_bbox is not None and self._face_jump_allowed(rescue_bbox, vehicle_bbox, previous_face_bbox):
                selected_face_bbox = rescue_bbox
                tags = [*rescue_tags, "driver_face_rescued_low_confidence"]
        selected_face_confidence = None
        if selected_face_bbox is not None:
            for candidate in face_candidates:
                if candidate.bbox == selected_face_bbox:
                    selected_face_confidence = candidate.confidence
                    break
        if selected_face_bbox is not None:
            state.face_bbox = selected_face_bbox
            state.face_confidence = selected_face_confidence
            state.missing_frames = 0
            driver_roi_bbox = self._driver_roi_from_face(selected_face_bbox, frame.shape, vehicle_bbox)
            state.driver_roi_bbox = driver_roi_bbox
            return driver_roi_bbox, selected_face_bbox, selected_face_confidence, tags, visible_ratio
        if (
            state.face_bbox is not None
            and state.driver_roi_bbox is not None
            and state.missing_frames < self.anchor_hold_frames
            and not vehicle_near_edge
            and visible_ratio >= self.min_vehicle_visible_ratio
        ):
            state.missing_frames += 1
            return state.driver_roi_bbox, state.face_bbox, state.face_confidence, ["driver_face_selected_single"], visible_ratio
        state.face_bbox = None
        state.face_confidence = None
        state.driver_roi_bbox = None
        state.missing_frames = self.anchor_hold_frames
        if visible_ratio < self.min_vehicle_visible_ratio or vehicle_near_edge:
            tags.append("driver_face_dropped_low_visibility")
        tags.append("driver_face_missing")
        return None, None, None, tags, visible_ratio

    def _anchor_validity(
        self,
        driver_roi_bbox: BoundingBox | None,
        visible_ratio: float,
        face_confidence: float | None,
    ) -> tuple[bool, str | None]:
        if driver_roi_bbox is None:
            return False, None
        if visible_ratio >= self.min_vehicle_visible_ratio:
            return True, None
        if face_confidence is not None and face_confidence >= self.exit_face_min_confidence:
            # The vehicle is partially out of frame, but the ROI comes from a
            # fresh, confident face detection (the hold path never fires below
            # the visibility floor). The exit phase is when the driver fills
            # the most pixels, so keep behavior analysis alive instead of
            # failing closed on vehicle visibility alone.
            return True, "driver_face_low_visibility_override"
        return False, None

    def _update_phone_evidence(
        self,
        track_id: str,
        phone_boxes: list[ObjectDetectionResult],
    ) -> tuple[bool, list[SupportingObjectRecord], float]:
        history = self.phone_history.setdefault(track_id, deque(maxlen=self.phone_window_frames))
        current_phone = any(box.confidence >= self.phone_confidence_threshold for box in phone_boxes)
        history.append(current_phone)
        strong_phone = sum(1 for flag in history if flag) >= self.phone_required_hits
        max_confidence = max((box.confidence for box in phone_boxes), default=0.0)
        records = [
            SupportingObjectRecord(label=box.label, confidence=box.confidence, bbox=box.bbox)
            for box in phone_boxes
        ]
        return strong_phone, records, max_confidence

    # --- Pose-based phone-call detection ---------------------------------
    # The "cell phone" object detector is blind to phone-to-ear calling (the
    # phone is occluded by the hand) and depends on the fragile face anchor.
    # The reliable, camera-independent signal is the GESTURE: a raised hand
    # with the wrist at the same-side ear. Detected here from pose keypoints.

    _POSE_NOSE, _POSE_L_EAR, _POSE_R_EAR = 0, 3, 4
    _POSE_L_EYE, _POSE_R_EYE = 1, 2
    _POSE_L_SHO, _POSE_R_SHO = 5, 6
    _POSE_L_WRI, _POSE_R_WRI = 9, 10

    def _pose_head_scale(self, kp: np.ndarray) -> float | None:
        c = self.pose_phone_min_keypoint_conf
        le, re = kp[self._POSE_L_EAR], kp[self._POSE_R_EAR]
        if le[2] > c and re[2] > c:
            d = float(np.hypot(le[0] - re[0], le[1] - re[1]))
            if d > 5:
                return d * 1.3
        le, re = kp[self._POSE_L_EYE], kp[self._POSE_R_EYE]
        if le[2] > c and re[2] > c:
            d = float(np.hypot(le[0] - re[0], le[1] - re[1]))
            if d > 3:
                return d * 2.6
        ls, rs = kp[self._POSE_L_SHO], kp[self._POSE_R_SHO]
        if ls[2] > c and rs[2] > c:
            d = float(np.hypot(ls[0] - rs[0], ls[1] - rs[1]))
            if d > 8:
                return d * 0.45
        return None

    def _pose_phone_gesture_ratio(self, kp: np.ndarray, head_scale: float) -> float | None:
        """Smallest wrist->ear distance (normalized by head size) for a call hand.

        ``raised_margin`` bounds how far the wrist may sit below the ear (a hand
        holding a phone rests the wrist near the jaw, just below the ear);
        ``same_side_only`` restricts pairing to wrist+ear on the same body side,
        which removes cross-body coincidences.
        """
        c = self.pose_phone_min_keypoint_conf
        nose = kp[self._POSE_NOSE]
        nose_ok = nose[2] > c
        pairs = [
            (self._POSE_L_EAR, self._POSE_L_WRI, True),
            (self._POSE_R_EAR, self._POSE_R_WRI, True),
            (self._POSE_L_EAR, self._POSE_R_WRI, False),
            (self._POSE_R_EAR, self._POSE_L_WRI, False),
        ]
        best: float | None = None
        for ear_i, wrist_i, same in pairs:
            if self.pose_phone_same_side_only and not same:
                continue
            ear, wrist = kp[ear_i], kp[wrist_i]
            if ear[2] <= c or wrist[2] <= c:
                continue
            if (wrist[1] - ear[1]) > self.pose_phone_raised_margin * head_scale:
                continue
            ear_dist = float(np.hypot(ear[0] - wrist[0], ear[1] - wrist[1]))
            # Disambiguate from smoking (hand-to-mouth): a calling hand sits at
            # the EAR (side of head), not the nose/mouth (center). Require the
            # wrist to be clearly closer to the ear than to the nose AND not
            # right at the nose/mouth (a smoking hand is ~0.3 head from the
            # nose; a calling hand is ~1 head away).
            if nose_ok:
                nose_dist = float(np.hypot(nose[0] - wrist[0], nose[1] - wrist[1]))
                if ear_dist > self.pose_phone_ear_nose_margin * nose_dist:
                    continue
                if nose_dist < self.pose_phone_min_nose_ratio * head_scale:
                    continue
            ratio = ear_dist / head_scale
            if best is None or ratio < best:
                best = ratio
        return best

    def _driver_cabin_roi(
        self,
        vehicle_bbox: BoundingBox,
        frame_shape: tuple[int, int, int] | tuple[int, int],
    ) -> BoundingBox:
        height = vehicle_bbox.y_max - vehicle_bbox.y_min
        return BoundingBox(
            x_min=max(0, vehicle_bbox.x_min),
            y_min=max(0, vehicle_bbox.y_min),
            x_max=min(int(frame_shape[1]), vehicle_bbox.x_max),
            y_max=min(int(frame_shape[0]), vehicle_bbox.y_min + max(2, int(height * self.pose_phone_cabin_height_ratio))),
        )

    def _select_driver_pose(
        self,
        people: list[PosePerson],
        face_anchor_bbox: BoundingBox | None,  # noqa: ARG002 - kept for call-site symmetry
    ) -> PosePerson | None:
        if not people:
            return None
        sizable = [p for p in people if p.box.area >= 0.08 * max(q.box.area for q in people)]
        if not sizable:
            return None
        # The driver sits on the image-right (LHD car, frontal fixed camera).
        # Rightmost-sizable selection is what the gesture thresholds were
        # validated against; anchoring to the face box instead picks a slightly
        # different person and shifts the keypoints, so keep it consistent.
        return max(sizable, key=lambda p: (p.box.x_min + p.box.x_max) / 2.0)

    def _detect_driver_pose(
        self,
        source_frame: np.ndarray,
        vehicle_bbox: BoundingBox | None,
    ) -> PosePerson | None:
        """Run pose on the driver-cabin ROI and return the driver person.

        Computed once per frame and shared by the phone (hand-to-ear) and
        smoking (mouth) gesture checks.
        """
        if self.pose_estimator is None or vehicle_bbox is None:
            return None
        cabin_roi = self._driver_cabin_roi(vehicle_bbox, source_frame.shape)
        if cabin_roi.x_max - cabin_roi.x_min < 8 or cabin_roi.y_max - cabin_roi.y_min < 8:
            return None
        try:
            people = self.pose_estimator.predict_roi(source_frame, cabin_roi)
        except Exception:  # noqa: BLE001 - vision must never crash the pipeline
            return None
        return self._select_driver_pose(people, None)

    def _phone_gesture_from_driver(self, driver: PosePerson | None) -> bool:
        self._last_pose_debug = None
        if not self.pose_phone_enabled or driver is None:
            return False
        head_scale = self._pose_head_scale(driver.keypoints)
        if head_scale is None:
            return False
        ratio = self._pose_phone_gesture_ratio(driver.keypoints, head_scale)
        hit = ratio is not None and ratio < self.pose_phone_wrist_ear_ratio
        if self.pose_debug_enabled:
            nose = driver.keypoints[self._POSE_NOSE]
            self._last_pose_debug = {
                "ratio": None if ratio is None else round(float(ratio), 3),
                "nose_conf": round(float(nose[2]), 3),
                "hit": bool(hit),
            }
        return hit

    def _phone_pose_hit(
        self,
        source_frame: np.ndarray,
        vehicle_bbox: BoundingBox | None,
        face_anchor_bbox: BoundingBox | None,  # noqa: ARG002 - kept for call-site/test symmetry
    ) -> bool:
        return self._phone_gesture_from_driver(self._detect_driver_pose(source_frame, vehicle_bbox))

    def _pose_mouth_roi(
        self,
        driver: PosePerson,
        head_scale: float,
        frame_shape: tuple[int, int, int] | tuple[int, int],
    ) -> BoundingBox | None:
        nose = driver.keypoints[self._POSE_NOSE]
        if nose[2] <= self.pose_phone_min_keypoint_conf:
            return None
        cx = float(nose[0])
        cy = float(nose[1] + self.pose_smoking_mouth_down * head_scale)
        half = self.pose_smoking_mouth_scale * head_scale
        x_min = max(0, int(cx - half))
        y_min = max(0, int(cy - half))
        x_max = min(int(frame_shape[1]), int(cx + half))
        y_max = min(int(frame_shape[0]), int(cy + half))
        if x_max - x_min < 8 or y_max - y_min < 8:
            return None
        return BoundingBox(x_min=x_min, y_min=y_min, x_max=x_max, y_max=y_max)

    def _smoking_gesture_from_driver(self, driver: PosePerson | None, source_frame: np.ndarray) -> bool:
        """Cigarette detection in a tight pose-anchored mouth ROI.

        The face-anchor mouth ROI misses smoking when the face anchor drops or
        the crop is too coarse; a tight ROI built from the pose nose keypoint
        makes the cigarette far more detectable and excludes the hand-at-ear
        region that drives false positives on phone clips.
        """
        self._last_smoking_debug = None
        if not self.pose_smoking_enabled or self.pose_cig_detector is None or driver is None:
            return False
        head_scale = self._pose_head_scale(driver.keypoints)
        if head_scale is None:
            if self.pose_debug_enabled:
                self._last_smoking_debug = {"cig_conf": None, "mouth_roi": False, "reason": "no_head_scale"}
            return False
        mouth_roi = self._pose_mouth_roi(driver, head_scale, source_frame.shape)
        if mouth_roi is None:
            if self.pose_debug_enabled:
                self._last_smoking_debug = {"cig_conf": None, "mouth_roi": False, "reason": "no_mouth_roi"}
            return False
        try:
            boxes = self.pose_cig_detector.predict_roi(source_frame, mouth_roi)
        except Exception:  # noqa: BLE001 - vision must never crash the pipeline
            return False
        max_conf = max((box.confidence for box in boxes), default=0.0)
        hit = max_conf >= self.pose_smoking_cig_threshold
        if self.pose_debug_enabled:
            self._last_smoking_debug = {
                "cig_conf": round(float(max_conf), 3),
                "mouth_roi": True,
                "mouth_w": mouth_roi.x_max - mouth_roi.x_min,
                "smoke_hit": bool(hit),
            }
        return hit

    def _update_phone_pose_evidence(self, track_id: str, hit: bool) -> bool:
        history = self.phone_pose_history.setdefault(track_id, deque(maxlen=self.pose_phone_window_frames))
        history.append(hit)
        return sum(1 for flag in history if flag) >= self.pose_phone_required_hits

    def _update_smoking_pose_evidence(self, track_id: str, hit: bool) -> bool:
        history = self.smoking_pose_history.setdefault(track_id, deque(maxlen=self.pose_smoking_window_frames))
        history.append(hit)
        return sum(1 for flag in history if flag) >= self.pose_smoking_required_hits

    def _update_smoking_evidence(
        self,
        track_id: str,
        smoking_boxes: list[ObjectDetectionResult],
    ) -> tuple[bool, list[SupportingObjectRecord], float]:
        history = self.smoking_history.setdefault(track_id, deque(maxlen=self.smoking_window_frames))
        current_smoking = bool(smoking_boxes)
        history.append(current_smoking)
        strong_smoking = sum(1 for flag in history if flag) >= self.smoking_required_hits
        max_confidence = max((box.confidence for box in smoking_boxes), default=0.0)
        records = [
            SupportingObjectRecord(label=box.label, confidence=box.confidence, bbox=box.bbox)
            for box in smoking_boxes
        ]
        return strong_smoking, (records if strong_smoking else []), max_confidence

    def _detect_cabin_supporting_objects(
        self,
        *,
        track_id: str,
        frame: np.ndarray,
        vehicle_bbox: BoundingBox | None,
        face_anchor_bbox: BoundingBox | None,
        driver_roi_bbox: BoundingBox | None,
        phone_search_roi: BoundingBox | None,
        mouth_roi: BoundingBox | None,
        phone_boxes: list[ObjectDetectionResult],
        cigarette_boxes: list[ObjectDetectionResult],
        seen_label_keys: set[tuple[str, str]],
    ) -> tuple[list[ObjectDetectionResult], list[SupportingObjectRecord]]:
        if vehicle_bbox is None:
            return [], []
        raw_boxes = (
            self.cabin_object_detector.predict_roi(frame, vehicle_bbox)
            if self.cabin_object_detector is not None
            else []
        )
        if self.cabin_coco_detector is not None:
            try:
                raw_boxes.extend(self.cabin_coco_detector.predict_roi(frame, vehicle_bbox))
            except Exception:  # noqa: BLE001 - auxiliary object detection must fail closed
                pass
        exclusion_regions = build_cabin_exclusion_regions(
            face_anchor_bbox=face_anchor_bbox,
            driver_roi_bbox=driver_roi_bbox,
            phone_search_roi=phone_search_roi,
            mouth_roi=mouth_roi,
            phone_boxes=phone_boxes,
            cigarette_boxes=cigarette_boxes,
        )
        filtered_boxes, _filter_stats = filter_cabin_object_detections(
            raw_boxes,
            exclusion_regions,
            exclusion_iou_threshold=self.cabin_exclusion_iou_threshold,
            vehicle_bbox=vehicle_bbox,
            disabled_labels=self.cabin_disabled_labels,
            max_box_area_ratio=self.cabin_max_box_area_ratio,
            max_box_width_ratio=self.cabin_max_box_width_ratio,
            max_box_height_ratio=self.cabin_max_box_height_ratio,
        )
        stable_boxes: list[ObjectDetectionResult] = []
        present_labels = {box.label for box in filtered_boxes}
        for label in present_labels:
            streak_key = (track_id, label)
            self.cabin_label_streaks[streak_key] = self.cabin_label_streaks.get(streak_key, 0) + 1
            seen_label_keys.add(streak_key)
        for box in filtered_boxes:
            required_stable_frames = self.cabin_label_min_stable_frames.get(
                box.label,
                self.cabin_min_stable_frames,
            )
            if self.cabin_label_streaks.get((track_id, box.label), 0) >= required_stable_frames:
                stable_boxes.append(box)
        records = [
            SupportingObjectRecord(label=box.label, confidence=box.confidence, bbox=box.bbox)
            for box in stable_boxes
        ]
        return stable_boxes, records

    def _make_cabin_cache(
        self,
        boxes: list[ObjectDetectionResult],
        vehicle_bbox: BoundingBox,
        *,
        expires_at_ms: int,
    ) -> CabinCacheState:
        vehicle_width = float(vehicle_bbox.x_max - vehicle_bbox.x_min)
        vehicle_height = float(vehicle_bbox.y_max - vehicle_bbox.y_min)
        if vehicle_width <= 0.0 or vehicle_height <= 0.0:
            return CabinCacheState(expires_at_ms=expires_at_ms)
        objects = [
            CabinCacheObject(
                label=box.label,
                confidence=float(box.confidence),
                rel_x_min=(box.bbox.x_min - vehicle_bbox.x_min) / vehicle_width,
                rel_y_min=(box.bbox.y_min - vehicle_bbox.y_min) / vehicle_height,
                rel_x_max=(box.bbox.x_max - vehicle_bbox.x_min) / vehicle_width,
                rel_y_max=(box.bbox.y_max - vehicle_bbox.y_min) / vehicle_height,
            )
            for box in boxes
        ]
        return CabinCacheState(
            objects=objects,
            expires_at_ms=expires_at_ms,
            source_vehicle_area=float(vehicle_bbox.area),
        )

    def _clear_absent_cabin_streaks(
        self,
        track_id: str,
        seen_label_keys: set[tuple[str, str]],
    ) -> None:
        present_labels = {
            label
            for seen_track_id, label in seen_label_keys
            if seen_track_id == track_id
        }
        stale_keys = [
            key
            for key in self.cabin_label_streaks
            if key[0] == track_id and key[1] not in present_labels
        ]
        for stale_key in stale_keys:
            self.cabin_label_streaks.pop(stale_key, None)

    def _project_cabin_cache(
        self,
        cache: CabinCacheState,
        vehicle_bbox: BoundingBox,
    ) -> tuple[list[ObjectDetectionResult], list[SupportingObjectRecord]]:
        vehicle_width = float(vehicle_bbox.x_max - vehicle_bbox.x_min)
        vehicle_height = float(vehicle_bbox.y_max - vehicle_bbox.y_min)
        if vehicle_width <= 0.0 or vehicle_height <= 0.0:
            return [], []
        current_area = max(1.0, float(vehicle_bbox.area))
        source_area = max(1.0, float(cache.source_vehicle_area))
        area_ratio = max(current_area / source_area, source_area / current_area)
        if area_ratio > self.cabin_cache_max_vehicle_area_ratio:
            return [], []
        boxes: list[ObjectDetectionResult] = []
        for obj in cache.objects:
            x_min = int(round(vehicle_bbox.x_min + obj.rel_x_min * vehicle_width))
            y_min = int(round(vehicle_bbox.y_min + obj.rel_y_min * vehicle_height))
            x_max = int(round(vehicle_bbox.x_min + obj.rel_x_max * vehicle_width))
            y_max = int(round(vehicle_bbox.y_min + obj.rel_y_max * vehicle_height))
            x_min = max(vehicle_bbox.x_min, min(vehicle_bbox.x_max - 1, x_min))
            y_min = max(vehicle_bbox.y_min, min(vehicle_bbox.y_max - 1, y_min))
            x_max = max(x_min + 1, min(vehicle_bbox.x_max, x_max))
            y_max = max(y_min + 1, min(vehicle_bbox.y_max, y_max))
            box = ObjectDetectionResult(
                label=obj.label,
                confidence=obj.confidence,
                bbox=BoundingBox(x_min=x_min, y_min=y_min, x_max=x_max, y_max=y_max),
            )
            boxes.append(box)
        records = [
            SupportingObjectRecord(label=box.label, confidence=box.confidence, bbox=box.bbox)
            for box in boxes
        ]
        return boxes, records

    def _predict_face_orientation(
        self,
        *,
        track_id: str,
        frame: np.ndarray,
        face_anchor_bbox: BoundingBox | None,
        vehicle_bbox: BoundingBox | None,
    ) -> tuple[str | None, FaceOrientationResult | None]:
        if self.face_orientation_model is None or face_anchor_bbox is None or vehicle_bbox is None:
            self.face_orientation_history.pop(track_id, None)
            return None, None
        orientation = self.face_orientation_model.predict_face(
            frame,
            face_anchor_bbox,
            region_bbox=vehicle_bbox,
        )
        if orientation is None:
            self.face_orientation_history.pop(track_id, None)
            return None, None
        history = self.face_orientation_history.setdefault(
            track_id,
            deque(maxlen=self.face_orientation_smoothing_frames),
        )
        history.append(orientation)
        smoothed_orientation = median_orientation(list(history))
        if smoothed_orientation is None:
            return None, None
        label = classify_face_orientation(
            smoothed_orientation,
            yaw_front_threshold_deg=self.face_orientation_yaw_front_threshold,
            yaw_center_bias_deg=self.face_orientation_yaw_center_bias,
            yaw_right_extra_threshold_deg=self.face_orientation_yaw_right_extra_threshold,
        )
        return label, smoothed_orientation

    def _predict_fatigue_metrics(
        self,
        *,
        track_id: str,
        frame: np.ndarray,
        face_anchor_bbox: BoundingBox | None,
        vehicle_bbox: BoundingBox | None,
        timestamp_ms: int,
        sampled_frame_ms: int,
        perclos_window_frames: int,
    ) -> FatigueFrameMetrics | None:
        if self.fatigue_model is None or face_anchor_bbox is None or vehicle_bbox is None:
            self.fatigue_state.pop(track_id, None)
            return None
        prediction = self.fatigue_model.predict_face(
            frame,
            face_anchor_bbox,
            timestamp_ms=timestamp_ms + self.fatigue_timestamp_offset_ms,
            region_bbox=vehicle_bbox,
        )
        state = self.fatigue_state.setdefault(track_id, build_fatigue_state(perclos_window_frames))
        return update_fatigue_metrics(
            state,
            face_present=prediction is not None and prediction.face_present,
            eye_closed_left=prediction.eye_closed_left if prediction is not None else 0.0,
            eye_closed_right=prediction.eye_closed_right if prediction is not None else 0.0,
            eye_closed_threshold=self.fatigue_eye_closed_threshold,
            frame_step_ms=sampled_frame_ms,
            yellow_perclos_threshold=self.fatigue_yellow_perclos_threshold,
            red_perclos_threshold=self.fatigue_red_perclos_threshold,
            yellow_closure_ms=self.fatigue_yellow_closure_ms,
            red_closure_ms=self.fatigue_red_closure_ms,
            min_perclos_samples=self.fatigue_min_perclos_samples,
            mouth_open_score=prediction.mouth_open_score if prediction is not None else 0.0,
            yawning_mouth_open_threshold=self.fatigue_yawning_mouth_open_threshold,
        )

    def _driver_action_roi(
        self,
        vehicle_bbox: BoundingBox | None,
        frame_shape: tuple[int, int, int] | tuple[int, int],
    ) -> BoundingBox | None:
        if vehicle_bbox is None:
            return None
        frame_height, frame_width = int(frame_shape[0]), int(frame_shape[1])
        vehicle_width = max(1, vehicle_bbox.x_max - vehicle_bbox.x_min)
        vehicle_height = max(1, vehicle_bbox.y_max - vehicle_bbox.y_min)
        x_min = max(0, int(round(vehicle_bbox.x_min + (vehicle_width * 0.04))))
        x_max = min(frame_width, int(round(vehicle_bbox.x_max - (vehicle_width * 0.04))))
        y_min = max(0, int(round(vehicle_bbox.y_min + (vehicle_height * 0.04))))
        y_max = min(frame_height, int(round(vehicle_bbox.y_min + (vehicle_height * 0.72))))
        if x_max <= x_min or y_max <= y_min:
            return None
        return BoundingBox(x_min=x_min, y_min=y_min, x_max=x_max, y_max=y_max)

    def _predict_driver_action(
        self,
        frame: np.ndarray,
        roi_bbox: BoundingBox | None,
    ) -> DriverActionClassificationResult | None:
        if self.driver_action_classifier is None or roi_bbox is None:
            return None
        try:
            return self.driver_action_classifier.predict_roi(frame, roi_bbox)
        except Exception:  # noqa: BLE001 - support classifier must not crash core inference
            return None

    def _predict_semantic_action(
        self,
        frame: np.ndarray,
        roi_bbox: BoundingBox | None,
    ) -> DriverActionClassificationResult | None:
        if self.semantic_action_verifier is None or roi_bbox is None:
            return None
        try:
            return self.semantic_action_verifier.predict_roi(frame, roi_bbox)
        except Exception:  # noqa: BLE001 - an auxiliary verifier must not stop inference
            return None

    @staticmethod
    def _confirmed_drinking_action(
        drinking_object: tuple[str, float] | None,
        semantic_action: DriverActionClassificationResult | None,
    ) -> DriverActionClassificationResult | None:
        if drinking_object is None or semantic_action is None:
            return None
        if semantic_action.label != "water_drinking":
            return None
        _object_label, object_confidence = drinking_object
        scores = dict(semantic_action.scores)
        scores["drinking_object"] = float(object_confidence)
        return DriverActionClassificationResult(
            label="water_drinking",
            confidence=float(semantic_action.confidence),
            scores=scores,
        )

    def _semantic_action_confirmed(
        self,
        semantic_action: DriverActionClassificationResult | None,
        expected_label: str,
    ) -> bool:
        """Require semantic agreement when the verifier is configured.

        Object and pose models remain the candidate generators. This final
        agreement gate prevents visually similar hand-to-face actions from
        being promoted to the wrong official action label.
        """

        if self.semantic_action_verifier is None:
            return True
        return semantic_action is not None and semantic_action.label == expected_label

    @staticmethod
    def _labels_from_action_history(
        history: deque[tuple[str, float]],
        *,
        required_hits: int,
    ) -> list[tuple[str, float]]:
        labels: list[tuple[str, float]] = []
        counts = Counter(label for label, _confidence in history)
        for label, count in counts.items():
            if label == "normal" or count < required_hits:
                continue
            confidence = max(conf for item_label, conf in history if item_label == label)
            labels.append((label, confidence))
        return sorted(labels, key=lambda item: item[0])

    def _update_driver_action_evidence(
        self,
        track_id: str,
        result: DriverActionClassificationResult | None,
        *,
        update_history: bool,
    ) -> list[tuple[str, float]]:
        if update_history:
            history = self.driver_action_history.setdefault(
                track_id,
                deque(maxlen=self.driver_action_window_frames),
            )
            history.append(("normal", 0.0) if result is None else (result.label, result.confidence))
            labels = self._labels_from_action_history(
                history,
                required_hits=self.driver_action_required_hits,
            )
            self.driver_action_cache[track_id] = labels
            return labels
        return self.driver_action_cache.get(track_id, [])

    def _update_driver_yawn_evidence(
        self,
        track_id: str,
        result: DriverActionClassificationResult | None,
        *,
        update_history: bool,
    ) -> tuple[str, float] | None:
        if update_history:
            history = self.driver_yawn_history.setdefault(
                track_id,
                deque(maxlen=self.driver_yawn_window_frames),
            )
            history.append(("normal", 0.0) if result is None else (result.label, result.confidence))
            labels = self._labels_from_action_history(
                history,
                required_hits=self.driver_yawn_required_hits,
            )
            confirmed = labels[0] if labels else None
            self.driver_yawn_cache[track_id] = confirmed
            return confirmed
        return self.driver_yawn_cache.get(track_id)

    @staticmethod
    def _normalized_raw_cabin_label(label: str) -> str:
        return re.sub(r"\s+", " ", str(label).strip().lower())

    @classmethod
    def _drinking_object_min_confidence(cls, raw_label: str, canonical_label: str) -> float:
        raw = cls._normalized_raw_cabin_label(raw_label)
        if raw in DRINKING_OBJECT_MIN_CONFIDENCE_BY_RAW_LABEL:
            return DRINKING_OBJECT_MIN_CONFIDENCE_BY_RAW_LABEL[raw]
        if canonical_label == "cabin:bottle":
            return 0.35
        if canonical_label in {"cabin:cup", "cabin:can"}:
            return 0.40
        return 1.01

    def _update_looking_back_from_face_orientation(
        self,
        track_id: str,
        face_orientation_label: str | None,
        face_orientation_result: FaceOrientationResult | None,
        timestamp_ms: int,
        *,
        vehicle_bbox: BoundingBox | None = None,
        frame_shape: tuple[int, int, int] | tuple[int, int] | None = None,
    ) -> tuple[str, float] | None:
        if face_orientation_label not in {"sag", "sol"} or face_orientation_result is None:
            return None
        yaw = abs(float(face_orientation_result.yaw))
        if frame_shape is not None and not self._attention_vehicle_scale_ok(vehicle_bbox, frame_shape):
            return None

        timestamp = float(timestamp_ms)
        signed_yaw = float(face_orientation_result.yaw)
        history = self._looking_back_yaw_history.setdefault(track_id, deque())
        maximum_gap_ms = max(600.0, self.looking_back_sustain_ms + 500.0)
        if history and timestamp - history[-1][0] > maximum_gap_ms:
            history.clear()
        history.append((timestamp, signed_yaw))
        window_ms = max(600.0, self.looking_back_sustain_ms + 500.0)
        while history and timestamp - history[0][0] > window_ms:
            history.popleft()

        if yaw < self.looking_back_min_yaw_deg:
            return None
        if self.looking_back_sustain_ms > 0.0:
            if len(history) < 2 or history[-1][0] - history[0][0] < self.looking_back_sustain_ms:
                return None
            current_sign = 1.0 if signed_yaw >= 0.0 else -1.0
            same_direction = [
                abs(value)
                for _sample_ts, value in history
                if (1.0 if value >= 0.0 else -1.0) == current_sign
            ]
            if len(same_direction) / len(history) < 0.75:
                return None
            yaw = float(statistics.median(same_direction))
            if yaw < self.looking_back_min_yaw_deg:
                return None
        confidence = round(min(1.0, max(0.50, yaw / 90.0)), 4)
        return "looking_back", confidence

    def _drinking_object_near_face(
        self,
        detections: list[ObjectDetectionResult],
        face_bbox: BoundingBox | None,
        *,
        min_confidence: float | None = None,
    ) -> tuple[str, float] | None:
        if face_bbox is None:
            return None
        face_width = max(1, face_bbox.x_max - face_bbox.x_min)
        face_height = max(1, face_bbox.y_max - face_bbox.y_min)
        zone = BoundingBox(
            x_min=max(0, int(round(face_bbox.x_min - (face_width * 0.80)))),
            y_min=max(0, int(round(face_bbox.y_min - (face_height * 0.40)))),
            x_max=max(1, int(round(face_bbox.x_max + (face_width * 1.10)))),
            y_max=max(1, int(round(face_bbox.y_max + (face_height * 0.70)))),
        )
        best_confidence = 0.0
        for detection in detections:
            label = normalize_cabin_label(detection.label) or detection.label
            if label not in DRINKING_OBJECT_LABELS:
                continue
            confidence = float(detection.confidence)
            required_confidence = (
                self._drinking_object_min_confidence(detection.label, label)
                if min_confidence is None
                else float(min_confidence)
            )
            if confidence < required_confidence:
                continue
            center_x = (detection.bbox.x_min + detection.bbox.x_max) / 2.0
            center_y = (detection.bbox.y_min + detection.bbox.y_max) / 2.0
            center_inside = zone.x_min <= center_x <= zone.x_max and zone.y_min <= center_y <= zone.y_max
            intersects = not (
                detection.bbox.x_max < zone.x_min
                or detection.bbox.x_min > zone.x_max
                or detection.bbox.y_max < zone.y_min
                or detection.bbox.y_min > zone.y_max
            )
            if center_inside or intersects:
                best_confidence = max(best_confidence, confidence)
        if best_confidence <= 0.0:
            return None
        return ("water_drinking", round(best_confidence, 4))

    def _predict_kinematics(
        self,
        *,
        track_id: str,
        vehicle_bbox: BoundingBox | None,
        timestamp_ms: int,
        frame_shape: tuple[int, int, int] | tuple[int, int] | None = None,
    ) -> KinematicMetrics:
        if vehicle_bbox is None:
            state = self.kinematics_state.get(track_id)
            if state is not None:
                clear_track_kinematics_state(state)
            self.pending_contact_history.pop(track_id, None)
            return KinematicMetrics(
                valid=False,
                speed_valid=False,
                speed_status="suppressed_low_reliability",
                calibration_confidence=float(self.scene_calibration.confidence),
                image_point=(0, 0),
                image_trail=[],
                world_point_m=None,
                heading_deg=None,
                speed_kmh=None,
                trajectory_reason="missing_vehicle_bbox",
            )
        state = self.kinematics_state.setdefault(
            track_id,
            build_track_kinematics_state(
                trajectory_history_frames=self.trajectory_history_frames,
                speed_window_frames=self.speed_window_frames,
                contact_point_window_frames=self.contact_point_window_frames,
            ),
        )
        image_point = (
            (vehicle_bbox.x_min + vehicle_bbox.x_max) / 2.0,
            float(vehicle_bbox.y_max),
        )
        # Frame-exit clipping guard: when a vehicle leaves the frame its bbox is
        # truncated by the boundary, so the width/contact point can become a
        # frame-edge artefact. Catch both abrupt width collapse and explicit
        # boundary contact; road-plane speed must fail closed on such frames.
        width = float(vehicle_bbox.x_max - vehicle_bbox.x_min)
        width_history = self._kin_width_history.setdefault(track_id, deque(maxlen=5))
        width_collapse = len(width_history) >= 3 and width < 0.85 * float(np.median(width_history))
        width_history.append(width)
        edge_clipped = self._bbox_edge_clipped(vehicle_bbox, frame_shape)
        exiting_clip = width_collapse or edge_clipped
        if exiting_clip:
            return KinematicMetrics(
                valid=False,
                speed_valid=False,
                speed_status="suppressed_exiting_frame",
                calibration_confidence=float(self.scene_calibration.confidence),
                image_point=(int(round(image_point[0])), int(round(image_point[1]))),
                image_trail=[
                    (int(round(point[0])), int(round(point[1])))
                    for _ts, point in self.pending_contact_history.get(track_id, [])
                ],
                world_point_m=None,
                heading_deg=None,
            speed_kmh=None,
            trajectory_reason="exiting_frame_clip",
        )
        self._record_pending_contact_point(
            track_id=track_id,
            image_point=image_point,
            timestamp_ms=timestamp_ms,
        )
        if not self.scene_calibration.ready:
            return KinematicMetrics(
                valid=False,
                speed_valid=False,
                speed_status="suppressed_low_calibration",
                calibration_confidence=float(self.scene_calibration.confidence),
                image_point=(int(round(image_point[0])), int(round(image_point[1]))),
                image_trail=[
                    (int(round(point[0])), int(round(point[1])))
                    for _ts, point in self.pending_contact_history.get(track_id, [])
                ],
                world_point_m=None,
                heading_deg=None,
                speed_kmh=None,
                trajectory_reason="low_calibration",
            )
        self._refresh_live_calibration_span_from_pending_history()
        world_point = self.scene_calibration.project_ground_point(image_point)
        if world_point is None:
            clear_track_kinematics_state(state)
            return KinematicMetrics(
                valid=False,
                speed_valid=False,
                speed_status="plate_metric_unavailable",
                calibration_confidence=float(self.scene_calibration.confidence),
                image_point=(int(round(image_point[0])), int(round(image_point[1]))),
                image_trail=[
                    (int(round(point[0])), int(round(point[1])))
                    for _ts, point in self.pending_contact_history.get(track_id, [])
                ],
                world_point_m=None,
                heading_deg=None,
                speed_kmh=None,
                trajectory_reason="projection_failed",
            )
        state.image_history.append((int(timestamp_ms), image_point))
        state.world_history.append((int(timestamp_ms), world_point))
        self._update_track_heading(state)
        return KinematicMetrics(
            valid=True,
            speed_valid=False,
            speed_status="plate_metric_unavailable",
            calibration_confidence=float(self.scene_calibration.confidence),
            image_point=(int(round(image_point[0])), int(round(image_point[1]))),
            image_trail=[
                (int(round(point[0])), int(round(point[1])))
                for _ts, point in state.image_history
            ],
            world_point_m=(float(world_point[0]), float(world_point[1])),
            heading_deg=state.heading_deg,
            speed_kmh=None,
            trajectory_reason=None,
        )

    def _apply_auto_focal_from_calibration(self) -> None:
        """Adopt the per-camera VP focal estimate when no calibrated focal exists.

        Applied at most once per run (stability over reactivity). A rejected or
        missing estimate leaves the estimator on its configured default HFOV
        profile when present.
        """
        if (
            not self.plate_metric_auto_focal_enabled
            or self._plate_metric_auto_focal_applied
            or self.plate_metric_estimator is None
        ):
            return
        estimate = getattr(self.scene_calibration, "focal_estimate", None) or {}
        if not estimate.get("accepted") or not estimate.get("focal_px"):
            return
        self.plate_metric_estimator.set_focal(
            float(estimate["focal_px"]),
            float(estimate["frame_width_px"]) if estimate.get("frame_width_px") else None,
            source="auto_vp",
        )
        self._plate_metric_cache.clear()
        self._plate_metric_auto_focal_applied = True

    def _plate_width_for_vehicle(self, vehicle_label: str | None) -> float:
        normalized = str(vehicle_label or "").strip().lower()
        return self.plate_metric_width_m_by_vehicle.get(
            normalized,
            self.plate_metric_default_plate_width_m,
        )

    def _apply_plate_metric_speed(
        self,
        *,
        track_id: str,
        timestamp_ms: int,
        plate_bbox: BoundingBox | None,
        source_frame: np.ndarray,
        base_metrics: KinematicMetrics,
        vehicle_label: str | None = None,
    ) -> KinematicMetrics:
        """Fill speed only from the plate-metric estimator when available.

        The plate-metric estimator is fed the current YOLO plate box; when it
        returns a confident speed (or a recent cached one within the reuse TTL)
        and that speed passes the validity ceiling, it fills the speed
        fields and tags ``speed_source='plate_metric'``. Otherwise speed stays
        unavailable (fail-closed; nothing is invented).
        """
        estimator = self.plate_metric_estimator
        if estimator is None or not estimator.enabled:
            return base_metrics

        result: PlateMetricSpeedResult | None = None
        if plate_bbox is not None and source_frame is not None:
            self._plate_observed_tracks.add(track_id)
            try:
                result = estimator.update(
                    track_id,
                    timestamp_ms,
                    plate_bbox,
                    source_frame,
                    plate_width_m=self._plate_width_for_vehicle(vehicle_label),
                )
            except Exception:  # noqa: BLE001 - vision math must never crash the pipeline
                result = None
        if result is None and self.plate_metric_reuse_ttl_ms > 0.0:
            cached = self._plate_metric_cache.get(track_id)
            if cached is not None and (float(timestamp_ms) - cached[0]) <= self.plate_metric_reuse_ttl_ms:
                result = cached[1]

        if result is not None and self.plate_metric_accept_speed:
            speed_kmh = float(result.speed_kmh)
            if self.max_valid_speed_kmh is None or speed_kmh <= self.max_valid_speed_kmh:
                if self._plate_metric_spike(track_id, speed_kmh):
                    return self._clear_speed(base_metrics, "plate_metric_spike")
                base_metrics.speed_kmh = round(speed_kmh, 2)
                base_metrics.speed_kmh_max = round(float(result.speed_kmh_max), 2)
                base_metrics.speed_valid = True
                base_metrics.speed_status = "valid"
                base_metrics.speed_source = "plate_metric"
                self._plate_metric_cache[track_id] = (float(timestamp_ms), result)
                self._plate_metric_speed_history.setdefault(track_id, deque(maxlen=5)).append(speed_kmh)
                self._plate_metric_last_valid[track_id] = (
                    float(timestamp_ms),
                    speed_kmh,
                    float(result.speed_kmh_max),
                )
                self._plate_metric_seen_tracks.add(track_id)
                return base_metrics

        return self._apply_plate_metric_hold(
            track_id=track_id,
            timestamp_ms=timestamp_ms,
            base_metrics=base_metrics,
        )

    def _apply_plate_metric_hold(
        self,
        *,
        track_id: str,
        timestamp_ms: int,
        base_metrics: KinematicMetrics,
    ) -> KinematicMetrics:
        if self.plate_metric_hold_ttl_ms <= 0.0:
            return base_metrics
        if base_metrics.trajectory_reason == "exiting_frame_clip":
            return base_metrics
        last_valid = self._plate_metric_last_valid.get(track_id)
        if last_valid is None:
            return base_metrics

        last_timestamp_ms, last_speed_kmh, last_speed_kmh_max = last_valid
        elapsed_ms = float(timestamp_ms) - float(last_timestamp_ms)
        if elapsed_ms < 0.0 or elapsed_ms > self.plate_metric_hold_ttl_ms:
            return base_metrics

        decay_start_ms = max(0.0, self.plate_metric_reuse_ttl_ms)
        decay_elapsed_ms = max(0.0, elapsed_ms - decay_start_ms)
        decay_factor = max(0.0, 1.0 - (decay_elapsed_ms / self.plate_metric_hold_decay_ms))
        held_speed_kmh = max(0.0, float(last_speed_kmh) * decay_factor)
        held_speed_kmh_max = max(held_speed_kmh, float(last_speed_kmh_max) * decay_factor)
        base_metrics.speed_kmh = round(held_speed_kmh, 2)
        base_metrics.speed_kmh_max = round(held_speed_kmh_max, 2)
        base_metrics.speed_valid = True
        base_metrics.speed_status = "valid"
        base_metrics.speed_source = "plate_metric_hold"
        return base_metrics

    @staticmethod
    def _bbox_edge_clipped(
        vehicle_bbox: BoundingBox,
        frame_shape: tuple[int, int, int] | tuple[int, int] | None,
    ) -> bool:
        if vehicle_bbox.x_min <= 0 or vehicle_bbox.y_min <= 0:
            return True
        if frame_shape is None:
            return False
        frame_height = int(frame_shape[0])
        frame_width = int(frame_shape[1])
        margin_x = max(1, int(round(frame_width * 0.005)))
        margin_y = max(1, int(round(frame_height * 0.005)))
        return (
            vehicle_bbox.x_max >= frame_width - margin_x
            or vehicle_bbox.y_max >= frame_height - margin_y
        )

    def _plate_metric_spike(self, track_id: str, speed_kmh: float) -> bool:
        history = self._plate_metric_speed_history.get(track_id)
        if history is None or len(history) < 4:
            return False
        median_speed = float(statistics.median(history))
        if median_speed <= 0.1:
            return False
        speed_delta = abs(float(speed_kmh) - median_speed)
        ratio = max(float(speed_kmh), median_speed) / max(0.1, min(float(speed_kmh), median_speed))
        return speed_delta >= 3.0 and ratio >= 2.0

    @staticmethod
    def _clear_speed(metrics: KinematicMetrics, status: str) -> KinematicMetrics:
        metrics.speed_valid = False
        metrics.speed_status = status
        metrics.speed_kmh = None
        metrics.speed_kmh_max = None
        metrics.speed_source = None
        return metrics

    def _road_plane_speed_ceiling_kmh(self) -> float | None:
        if self.road_plane_max_speed_kmh is not None:
            return self.road_plane_max_speed_kmh
        return self.max_valid_speed_kmh

    def _apply_road_plane_track_speed(
        self,
        *,
        track_id: str,
        base_metrics: KinematicMetrics,
    ) -> KinematicMetrics:
        if base_metrics.speed_valid or not self.road_plane_speed_enabled:
            return base_metrics
        if track_id in self._plate_metric_seen_tracks or track_id in self._plate_observed_tracks:
            if base_metrics.speed_status == "suppressed_exiting_frame":
                return base_metrics
            return self._clear_speed(base_metrics, "plate_metric_preferred")
        if not base_metrics.valid or base_metrics.world_point_m is None:
            return base_metrics
        if float(base_metrics.calibration_confidence) < self.road_plane_min_calibration_confidence:
            return self._clear_speed(base_metrics, "road_plane_low_calibration")
        state = self.kinematics_state.get(track_id)
        if state is None or len(state.world_history) < self.road_plane_min_observations:
            return self._clear_speed(base_metrics, "road_plane_warming_up")
        latest_timestamp_ms = float(state.world_history[-1][0])
        first_timestamp_ms = float(state.world_history[0][0])
        if (latest_timestamp_ms - first_timestamp_ms) < self.road_plane_fallback_after_no_plate_ms:
            return self._clear_speed(base_metrics, "road_plane_waiting_for_plate")

        history = list(state.world_history)
        window_start_ms = latest_timestamp_ms - self.road_plane_window_ms
        recent = [(int(ts), point) for ts, point in history if float(ts) >= window_start_ms]
        if len(recent) < self.road_plane_min_observations:
            return self._clear_speed(base_metrics, "road_plane_warming_up")

        duration_ms = float(recent[-1][0] - recent[0][0])
        if duration_ms < self.road_plane_min_duration_ms:
            return self._clear_speed(base_metrics, "road_plane_warming_up")

        first_point = recent[0][1]
        last_point = recent[-1][1]
        displacement_m = float(
            math.hypot(float(last_point[0] - first_point[0]), float(last_point[1] - first_point[1]))
        )
        if displacement_m < self.road_plane_min_displacement_m:
            return self._clear_speed(base_metrics, "road_plane_low_motion")

        segment_speeds_kmh: list[float] = []
        for (prev_ts, prev_point), (curr_ts, curr_point) in zip(recent, recent[1:], strict=False):
            delta_s = max(1e-3, float(curr_ts - prev_ts) / 1000.0)
            delta_m = float(
                math.hypot(float(curr_point[0] - prev_point[0]), float(curr_point[1] - prev_point[1]))
            )
            segment_speeds_kmh.append((delta_m / delta_s) * 3.6)
        if len(segment_speeds_kmh) < self.road_plane_min_observations - 1:
            return self._clear_speed(base_metrics, "road_plane_warming_up")

        total_speed_kmh = (displacement_m / (duration_ms / 1000.0)) * 3.6
        median_segment_speed_kmh = float(statistics.median(segment_speeds_kmh))
        larger_speed = max(total_speed_kmh, median_segment_speed_kmh)
        smaller_speed = max(0.1, min(total_speed_kmh, median_segment_speed_kmh))
        if larger_speed >= 2.0 and (larger_speed / smaller_speed) > self.road_plane_max_segment_ratio:
            return self._clear_speed(base_metrics, "road_plane_inconsistent_motion")

        speed_ceiling_kmh = self._road_plane_speed_ceiling_kmh()
        if speed_ceiling_kmh is not None and (
            median_segment_speed_kmh > float(speed_ceiling_kmh)
            or total_speed_kmh > float(speed_ceiling_kmh)
        ):
            return self._clear_speed(base_metrics, "road_plane_speed_out_of_range")

        base_metrics.speed_kmh = round(median_segment_speed_kmh, 2)
        base_metrics.speed_kmh_max = round(float(max(segment_speeds_kmh)), 2)
        base_metrics.speed_valid = True
        base_metrics.speed_status = "valid"
        base_metrics.speed_source = "road_plane_track"
        return base_metrics

    @staticmethod
    def _bbox_center(bbox: BoundingBox) -> tuple[float, float]:
        return ((float(bbox.x_min) + float(bbox.x_max)) / 2.0, (float(bbox.y_min) + float(bbox.y_max)) / 2.0)

    @staticmethod
    def _coefficient_of_variation(values: list[float]) -> float:
        if not values:
            return 0.0
        mean_value = float(statistics.mean(values))
        if mean_value <= 1e-6 or len(values) < 2:
            return 0.0
        return float(statistics.pstdev(values) / mean_value)

    def _side_profile_vehicle_length_m(self, vehicle_label: str | None) -> float | None:
        normalized = str(vehicle_label or "").strip().lower()
        length_m = self.side_profile_vehicle_lengths_m.get(normalized)
        if length_m is None or float(length_m) <= 0.0:
            return None
        return float(length_m)

    def _build_side_profile_background_gray(self, input_path: Path) -> np.ndarray | None:
        if not self.side_profile_metric_enabled or self.side_profile_background_samples <= 0:
            return None
        capture = cv2.VideoCapture(str(input_path))
        if not capture.isOpened():
            return None
        try:
            frame_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            if frame_count <= 0:
                return None
            sample_count = min(self.side_profile_background_samples, frame_count)
            if sample_count <= 0:
                return None
            indices = np.linspace(0, max(0, frame_count - 1), sample_count, dtype=int)
            samples: list[np.ndarray] = []
            expected_shape: tuple[int, int] | None = None
            for frame_index in dict.fromkeys(int(index) for index in indices):
                capture.set(cv2.CAP_PROP_POS_FRAMES, frame_index)
                ok, frame = capture.read()
                if not ok or frame is None:
                    continue
                gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                if expected_shape is None:
                    expected_shape = gray.shape
                if gray.shape != expected_shape:
                    continue
                samples.append(gray)
            if len(samples) < 3:
                return None
            return np.median(np.stack(samples, axis=0), axis=0).astype(np.uint8)
        finally:
            capture.release()

    def _side_profile_motion_bbox(
        self,
        *,
        source_frame: np.ndarray | None,
        vehicle_bbox: BoundingBox,
    ) -> BoundingBox | None:
        background = self.side_profile_background_gray
        if source_frame is None or background is None:
            return None
        frame_gray = cv2.cvtColor(source_frame, cv2.COLOR_BGR2GRAY)
        if frame_gray.shape != background.shape:
            return None
        diff = cv2.absdiff(frame_gray, background)
        _, mask = cv2.threshold(diff, self.side_profile_motion_threshold, 255, cv2.THRESH_BINARY)
        mask = cv2.morphologyEx(
            mask,
            cv2.MORPH_CLOSE,
            cv2.getStructuringElement(cv2.MORPH_RECT, (11, 7)),
            iterations=2,
        )
        mask = cv2.morphologyEx(
            mask,
            cv2.MORPH_OPEN,
            cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5)),
            iterations=1,
        )
        bbox_width = max(1, int(vehicle_bbox.x_max - vehicle_bbox.x_min))
        bbox_height = max(1, int(vehicle_bbox.y_max - vehicle_bbox.y_min))
        pad_x = int(round(float(bbox_width) * self.side_profile_roi_expand_x))
        pad_y = int(round(float(bbox_height) * self.side_profile_roi_expand_y))
        roi_x_min = max(0, int(vehicle_bbox.x_min) - pad_x)
        roi_x_max = min(mask.shape[1], int(vehicle_bbox.x_max) + pad_x)
        roi_y_min = max(0, int(vehicle_bbox.y_min) - pad_y)
        roi_y_max = min(mask.shape[0], int(vehicle_bbox.y_max) + pad_y)
        if roi_x_max <= roi_x_min or roi_y_max <= roi_y_min:
            return None
        roi = mask[roi_y_min:roi_y_max, roi_x_min:roi_x_max]
        num_labels, _labels, stats, _centroids = cv2.connectedComponentsWithStats(roi, 8)
        detector_rect = (
            int(vehicle_bbox.x_min) - roi_x_min,
            int(vehicle_bbox.y_min) - roi_y_min,
            int(vehicle_bbox.x_max) - roi_x_min,
            int(vehicle_bbox.y_max) - roi_y_min,
        )
        best: tuple[bool, int, BoundingBox] | None = None
        for label_index in range(1, num_labels):
            x, y, width, height, area = (int(value) for value in stats[label_index])
            if area < self.side_profile_min_motion_area:
                continue
            if width < int(round(float(bbox_width) * self.side_profile_min_motion_width_ratio)):
                continue
            inter_x_min = max(x, detector_rect[0])
            inter_y_min = max(y, detector_rect[1])
            inter_x_max = min(x + width, detector_rect[2])
            inter_y_max = min(y + height, detector_rect[3])
            overlaps_detector = inter_x_max > inter_x_min and inter_y_max > inter_y_min
            motion_bbox = BoundingBox(
                x_min=x + roi_x_min,
                y_min=y + roi_y_min,
                x_max=x + width + roi_x_min,
                y_max=y + height + roi_y_min,
            )
            candidate = (overlaps_detector, area, motion_bbox)
            if best is None or candidate[:2] > best[:2]:
                best = candidate
        return None if best is None else best[2]

    def _apply_side_profile_metric_speed(
        self,
        *,
        track_id: str,
        timestamp_ms: int,
        vehicle_bbox: BoundingBox | None,
        base_metrics: KinematicMetrics,
        vehicle_label: str | None = None,
        frame_shape: tuple[int, int, int] | tuple[int, int] | None = None,
        source_frame: np.ndarray | None = None,
    ) -> KinematicMetrics:
        if base_metrics.speed_valid or not self.side_profile_metric_enabled:
            return base_metrics
        if track_id in self._plate_metric_seen_tracks or track_id in self._plate_observed_tracks:
            if base_metrics.speed_status == "suppressed_exiting_frame":
                return base_metrics
            self._side_profile_history.pop(track_id, None)
            return self._clear_speed(base_metrics, "plate_metric_preferred")
        if vehicle_bbox is None:
            self._side_profile_history.pop(track_id, None)
            return base_metrics
        if self._bbox_edge_clipped(vehicle_bbox, frame_shape):
            self._side_profile_history.pop(track_id, None)
            return self._clear_speed(base_metrics, "suppressed_exiting_frame")

        vehicle_length_m = self._side_profile_vehicle_length_m(vehicle_label)
        if vehicle_length_m is None:
            self._side_profile_history.pop(track_id, None)
            return self._clear_speed(base_metrics, "side_profile_unsupported_vehicle")

        width = float(vehicle_bbox.x_max - vehicle_bbox.x_min)
        height = float(vehicle_bbox.y_max - vehicle_bbox.y_min)
        if width <= 1.0 or height <= 1.0:
            self._side_profile_history.pop(track_id, None)
            return self._clear_speed(base_metrics, "side_profile_invalid_bbox")
        motion_bbox = self._side_profile_motion_bbox(source_frame=source_frame, vehicle_bbox=vehicle_bbox)
        if motion_bbox is None:
            self._side_profile_history.pop(track_id, None)
            return self._clear_speed(base_metrics, "side_profile_no_motion_envelope")
        if self._bbox_edge_clipped(motion_bbox, frame_shape):
            self._side_profile_history.pop(track_id, None)
            return self._clear_speed(base_metrics, "suppressed_exiting_frame")

        history = self._side_profile_history.setdefault(
            track_id,
            deque(maxlen=max(self.trajectory_history_frames * 2, self.side_profile_min_observations * 3, 8)),
        )
        history.append((int(timestamp_ms), motion_bbox))
        window_start_ms = float(timestamp_ms) - self.side_profile_window_ms
        while history and float(history[0][0]) < window_start_ms:
            history.popleft()
        if len(history) < self.side_profile_min_observations:
            return self._clear_speed(base_metrics, "side_profile_warming_up")

        recent = list(history)
        timestamps = [float(ts) for ts, _bbox in recent]
        bboxes = [bbox for _ts, bbox in recent]
        centers = [self._bbox_center(bbox) for bbox in bboxes]
        widths = [float(bbox.x_max - bbox.x_min) for bbox in bboxes]
        heights = [float(bbox.y_max - bbox.y_min) for bbox in bboxes]
        bottoms = [float(bbox.y_max) for bbox in bboxes]
        median_width = float(statistics.median(widths))
        median_height = float(statistics.median(heights))
        if median_width <= 1.0 or median_height <= 1.0:
            return self._clear_speed(base_metrics, "side_profile_invalid_bbox")

        min_aspect = min(width / max(1.0, height) for width, height in zip(widths, heights, strict=False))
        if min_aspect < self.side_profile_min_aspect_ratio:
            return self._clear_speed(base_metrics, "side_profile_not_side_view")
        if self._coefficient_of_variation(heights) > self.side_profile_max_height_cv:
            return self._clear_speed(base_metrics, "side_profile_not_side_view")
        if self._coefficient_of_variation(widths) > self.side_profile_max_width_cv:
            return self._clear_speed(base_metrics, "side_profile_not_side_view")
        bottom_drift_ratio = (max(bottoms) - min(bottoms)) / max(1.0, median_height)
        if bottom_drift_ratio > self.side_profile_max_bottom_drift_ratio:
            return self._clear_speed(base_metrics, "side_profile_not_side_view")

        dx_total = float(centers[-1][0] - centers[0][0])
        dy_total = float(centers[-1][1] - centers[0][1])
        if abs(dx_total) < self.side_profile_min_horizontal_motion_ratio * max(1.0, abs(dy_total)):
            return self._clear_speed(base_metrics, "side_profile_not_side_view")

        duration_ms = timestamps[-1] - timestamps[0]
        if duration_ms < self.side_profile_min_duration_ms:
            return self._clear_speed(base_metrics, "side_profile_warming_up")
        displacement_vehicle_lengths = abs(dx_total) / median_width
        if displacement_vehicle_lengths < self.side_profile_min_displacement_car_lengths:
            return self._clear_speed(base_metrics, "side_profile_low_motion")

        segment_speeds_kmh: list[float] = []
        segment_signs: list[int] = []
        for (prev_ts, prev_center, prev_width), (curr_ts, curr_center, curr_width) in zip(
            zip(timestamps, centers, widths, strict=False),
            zip(timestamps[1:], centers[1:], widths[1:], strict=False),
            strict=False,
        ):
            delta_t_s = max(1e-3, float(curr_ts - prev_ts) / 1000.0)
            delta_x_px = float(curr_center[0] - prev_center[0])
            if abs(delta_x_px) < 1.0:
                continue
            segment_signs.append(1 if delta_x_px > 0.0 else -1)
            avg_width_px = max(1.0, (float(prev_width) + float(curr_width)) / 2.0)
            delta_m = (abs(delta_x_px) / avg_width_px) * vehicle_length_m
            segment_speeds_kmh.append((delta_m / delta_t_s) * 3.6)
        if len(segment_speeds_kmh) < self.side_profile_min_observations - 1:
            return self._clear_speed(base_metrics, "side_profile_warming_up")
        if len(set(segment_signs)) > 1:
            return self._clear_speed(base_metrics, "side_profile_inconsistent_motion")

        median_segment_speed_kmh = float(statistics.median(segment_speeds_kmh))
        larger_speed = max(segment_speeds_kmh)
        smaller_speed = max(0.1, min(segment_speeds_kmh))
        if larger_speed >= 2.0 and (larger_speed / smaller_speed) > self.side_profile_max_segment_ratio:
            return self._clear_speed(base_metrics, "side_profile_inconsistent_motion")
        if self.side_profile_max_speed_kmh is not None and larger_speed > float(self.side_profile_max_speed_kmh):
            return self._clear_speed(base_metrics, "side_profile_speed_out_of_range")

        base_metrics.speed_kmh = round(median_segment_speed_kmh, 2)
        base_metrics.speed_kmh_max = round(larger_speed, 2)
        base_metrics.speed_valid = True
        base_metrics.speed_status = "valid"
        base_metrics.speed_source = "side_profile_metric"
        return base_metrics

    def _phone_search_roi(
        self,
        driver_roi_bbox: BoundingBox | None,
        vehicle_bbox: BoundingBox,
        frame_shape: tuple[int, int, int] | tuple[int, int],
    ) -> BoundingBox | None:
        if driver_roi_bbox is None:
            return None
        roi_width = driver_roi_bbox.x_max - driver_roi_bbox.x_min
        roi_height = driver_roi_bbox.y_max - driver_roi_bbox.y_min
        center_x = (driver_roi_bbox.x_min + driver_roi_bbox.x_max) / 2.0
        center_y = (driver_roi_bbox.y_min + driver_roi_bbox.y_max) / 2.0 + (roi_height * 0.08)
        expanded_width = int(roi_width * 1.45)
        expanded_height = int(roi_height * 1.25)
        x_min = max(vehicle_bbox.x_min, int(center_x - (expanded_width / 2.0)))
        y_min = max(vehicle_bbox.y_min, int(center_y - (expanded_height / 2.0)))
        x_max = min(vehicle_bbox.x_max, x_min + expanded_width)
        y_max = min(vehicle_bbox.y_max, y_min + expanded_height)
        x_max = min(int(frame_shape[1]), x_max)
        y_max = min(int(frame_shape[0]), y_max)
        if x_max <= x_min or y_max <= y_min:
            return None
        return BoundingBox(x_min=x_min, y_min=y_min, x_max=x_max, y_max=y_max)

    def _smoking_search_roi(
        self,
        track_id: str,
        face_bbox: BoundingBox | None,
        face_direction: str | None,
        vehicle_bbox: BoundingBox | None,
        frame_shape: tuple[int, int, int] | tuple[int, int],
    ) -> tuple[BoundingBox | None, list[str]]:
        tags: list[str] = []
        state = self.anchor_state.setdefault(track_id, DriverAnchorState())
        if vehicle_bbox is None:
            state.smoking_roi_bbox = None
            state.smoking_missing_frames = 0
            return None, tags
        if face_bbox is not None:
            smoking_roi = make_mouth_roi(
                face_bbox,
                face_direction=face_direction,
                region_bbox=vehicle_bbox,
                frame_shape=frame_shape,
            )
            state.smoking_roi_bbox = smoking_roi
            state.smoking_missing_frames = 0
            return smoking_roi, tags
        if state.smoking_roi_bbox is not None and state.smoking_missing_frames < self.smoking_roi_hold_frames:
            held_roi = clip_bbox_to_region(state.smoking_roi_bbox, vehicle_bbox, frame_shape)
            if (held_roi.x_max - held_roi.x_min) < 12 or (held_roi.y_max - held_roi.y_min) < 12:
                state.smoking_roi_bbox = None
                state.smoking_missing_frames = 0
                return None, tags
            state.smoking_roi_bbox = held_roi
            state.smoking_missing_frames += 1
            tags.append("smoking_roi_held")
            return held_roi, tags
        state.smoking_roi_bbox = None
        state.smoking_missing_frames = 0
        return None, tags

    def _consensus_ocr(self, track_id: str, ocr_result: OCRResult) -> tuple[OCRResult, bool]:
        history = self.ocr_history.setdefault(track_id, deque(maxlen=self.ocr_consensus_window_frames))
        history.append(ocr_result)
        valid_results = [result for result in history if result.text and self.plate_regex.fullmatch(result.text)]
        if not valid_results:
            had_text = any(result.text for result in history)
            return OCRResult(text=None, confidence=None, bbox=ocr_result.bbox), had_text
        grouped: dict[str, list[float]] = {}
        for result in valid_results:
            if result.text is None:
                continue
            grouped.setdefault(result.text, []).append(result.confidence or 0.0)
        unstable = len(grouped) > 1
        best_text = max(grouped.items(), key=lambda item: (len(item[1]), statistics.fmean(item[1])))[0]
        best_confidence = float(statistics.fmean(grouped[best_text]))
        return OCRResult(text=best_text, confidence=best_confidence, bbox=ocr_result.bbox), unstable

    def _final_behavior(
        self,
        *,
        strong_phone: bool,
        phone_conf: float,
        smoking_detected: bool,
        smoking_conf: float,
    ) -> BehaviorResult:
        if strong_phone:
            return BehaviorResult(label="phone_call", confidence=max(phone_conf, self.phone_confidence_threshold))
        if smoking_detected:
            return BehaviorResult(label="smoking", confidence=max(smoking_conf, 0.55))
        return BehaviorResult(label="normal", confidence=0.0)

    @staticmethod
    def _normalized_vehicle_label(track: Track) -> str:
        return str(getattr(track, "vehicle_label", "vehicle") or "vehicle").strip().lower()

    def _is_helmet_vehicle(self, track: Track) -> bool:
        return self._normalized_vehicle_label(track) in self.helmet_vehicle_class_names

    def _predict_helmet(
        self,
        frame: np.ndarray,
        vehicle_bbox: BoundingBox | None,
    ) -> list[ObjectDetectionResult]:
        if self.helmet_detector is None or vehicle_bbox is None:
            return []
        try:
            return self.helmet_detector.predict_vehicle(frame, vehicle_bbox)
        except Exception:  # noqa: BLE001 - support detector must not crash core inference
            return []

    def _helmet_label_from_detections(self, detections: list[ObjectDetectionResult]) -> str:
        if any(box.label == "helmet:absent" and box.confidence >= self.helmet_score_threshold for box in detections):
            return "helmet:absent"
        if any(box.label == "helmet:present" and box.confidence >= self.helmet_score_threshold for box in detections):
            return "helmet:present"
        return "helmet:unknown"

    def _helmet_label_from_history(self, track_id: str) -> str:
        history = self.helmet_history.get(track_id)
        if not history:
            return "helmet:unknown"
        present_hits = sum(1 for label in history if label == "helmet:present")
        absent_hits = sum(1 for label in history if label == "helmet:absent")
        if present_hits < self.helmet_required_hits and absent_hits < self.helmet_required_hits:
            return "helmet:unknown"
        if absent_hits > present_hits:
            return "helmet:absent"
        if present_hits > absent_hits:
            return "helmet:present"
        current_label = history[-1]
        return current_label if current_label in {"helmet:present", "helmet:absent"} else "helmet:unknown"

    def _update_helmet_evidence(
        self,
        track_id: str,
        detections: list[ObjectDetectionResult],
        *,
        update_history: bool = True,
    ) -> tuple[str, list[ObjectDetectionResult], list[SupportingObjectRecord], float]:
        current_label = self._helmet_label_from_detections(detections)
        if update_history:
            history = self.helmet_history.setdefault(track_id, deque(maxlen=self.helmet_window_frames))
            history.append(current_label)
        smoothed_label = self._helmet_label_from_history(track_id)
        confidence = max((box.confidence for box in detections), default=0.0)
        boxes = [box for box in detections if box.label == smoothed_label and smoothed_label != "helmet:unknown"]
        records = [
            SupportingObjectRecord(label=box.label, confidence=box.confidence, bbox=box.bbox)
            for box in boxes
        ]
        return smoothed_label, boxes, records, confidence

    def _predict_weather(self, frame: np.ndarray) -> WeatherClassificationResult | None:
        if self.weather_classifier is None:
            return None
        try:
            return self.weather_classifier.predict_frame(frame)
        except Exception:  # noqa: BLE001 - weather support must not crash core inference
            return None

    def _weather_label_from_history(self) -> str:
        if not self.weather_history:
            return "weather:unknown"
        counts = Counter(label for label in self.weather_history if label.startswith("weather:"))
        stable_labels = [
            (label, count)
            for label, count in counts.items()
            if label != "weather:unknown" and count >= self.weather_required_hits
        ]
        if stable_labels:
            return max(stable_labels, key=lambda item: item[1])[0]
        return "weather:unknown"

    def _update_weather_evidence(
        self,
        result: WeatherClassificationResult | None,
        *,
        update_history: bool = True,
    ) -> tuple[str, float]:
        current_label = "weather:unknown"
        confidence = 0.0
        if result is not None:
            current_label = result.label if result.label.startswith("weather:") else "weather:unknown"
            confidence = float(result.confidence)
            if confidence < self.weather_score_threshold:
                current_label = "weather:unknown"
        if update_history:
            self.weather_history.append(current_label)
        return self._weather_label_from_history(), confidence

    def _weather_tags(self, weather_label: str | None, weather_confidence: float | None) -> list[str]:
        if weather_label is None or not weather_label.startswith("weather:"):
            return []
        tags = ["weather_classifier"]
        if weather_label != "weather:unknown" and weather_confidence is not None and float(weather_confidence) >= self.weather_score_threshold:
            tags.append(f"{weather_label}/confident")
        else:
            tags.append(weather_label)
        return tags

    def _rank_active_tracks(self, active_tracks: list[Track]) -> list[Track]:
        return sorted(
            active_tracks,
            key=lambda track: (track.area_ratio, track.motion_score, track.vehicle_conf),
            reverse=True,
        )[: self.max_analyzed_tracks_per_frame]

    def _build_vehicle_only_records(
        self,
        *,
        input_name: str,
        timestamp_ms: int,
        track: Track,
        vehicle_bbox: BoundingBox,
        frame_hash: str,
        vehicle_type_result: VehicleBodyTypeResult | None = None,
        vehicle_color: str | None = None,
        vehicle_color_conf: float | None = None,
        weather_label: str | None = None,
        weather_confidence: float | None = None,
    ) -> tuple[EventRecord, EvidenceRecord]:
        derived_labels = ["normal"]
        if weather_label is not None and weather_label.startswith("weather:"):
            derived_labels.append(weather_label)
        explanation_tags = ["vehicle_only", f"track_state:{track.state}"]
        explanation_tags.extend(self._weather_tags(weather_label, weather_confidence))
        event = EventRecord(
            event_id=str(uuid.uuid4()),
            video_or_stream_id=input_name,
            ts_ms=timestamp_ms,
            track_id=track.track_id,
            analysis_scope="vehicle_only",
            vehicle_bbox=vehicle_bbox,
            vehicle_label=track.vehicle_label,
            vehicle_conf=track.vehicle_conf,
            vehicle_type=(
                vehicle_type_result.vehicle_type
                if vehicle_type_result is not None and vehicle_type_result.vehicle_type is not None
                else track.vehicle_label
            ),
            vehicle_type_label=vehicle_type_result.display_label if vehicle_type_result is not None else None,
            vehicle_type_conf=vehicle_type_result.confidence if vehicle_type_result is not None else None,
            vehicle_type_model=vehicle_type_result.model_name if vehicle_type_result is not None else None,
            vehicle_color=vehicle_color,
            vehicle_color_conf=vehicle_color_conf,
            behavior_label="normal",
            behavior_conf=0.0,
            qod_state="off",
            qod_trigger_reason="none",
            derived_labels=derived_labels,
            frame_hash=frame_hash,
            model_version=self.model_version,
        )
        evidence = EvidenceRecord(
            event_id=event.event_id,
            track_id=track.track_id,
            timestamp_ms=timestamp_ms,
            analysis_scope="vehicle_only",
            frame_hash=frame_hash,
            model_version=self.model_version,
            behavior_label_pre_qod="normal",
            behavior_conf_pre_qod=0.0,
            qod_trigger_reason="none",
            behavior_label_post_qod="normal",
            behavior_conf_post_qod=0.0,
            derived_labels=derived_labels,
            explanation_tags=explanation_tags,
        )
        return event, evidence

    def _qod_priority(self, reason: str, behavior_label: str, behavior_conf: float) -> tuple[int, float]:
        if reason == "borderline_behavior":
            key = f"{behavior_label}:{reason}"
        else:
            key = reason
        return (QOD_REASON_PRIORITY.get(key, 99), -behavior_conf)

    def _build_explanation_tags(
        self,
        behavior_label: str,
        qod_reason: str,
        driver_anchor_tags: list[str],
        face_orientation_label: str | None,
        attention_off_center: bool,
        fatigue_metrics: FatigueFrameMetrics | None,
        kinematic_metrics: KinematicMetrics | None,
        direct_phone: bool,
        direct_cigarette: bool,
        inactive_present: bool,
        weaving_result: MotionWeavingResult | None = None,
        helmet_label: str | None = None,
        helmet_confidence: float | None = None,
        weather_label: str | None = None,
        weather_confidence: float | None = None,
        driver_action_labels: list[str] | None = None,
    ) -> list[str]:
        tags = [f"behavior:{behavior_label}"]
        tags.extend(driver_anchor_tags)
        if face_orientation_label is not None:
            tags.append(f"face_dir:{face_orientation_label}")
        action_labels = set(driver_action_labels or [])
        if (
            attention_off_center
            and behavior_label != "phone_call"
            and not direct_phone
            and "looking_back" not in action_labels
            and "water_drinking" not in action_labels
        ):
            tags.append("driver_attention_off_center")
        if fatigue_metrics is not None and fatigue_metrics.face_present:
            tags.append(f"fatigue:{fatigue_metrics.severity}")
            if fatigue_metrics.severity in {YELLOW, RED}:
                tags.append("driver_eye_fatigue_risk")
        if kinematic_metrics is not None:
            if kinematic_metrics.valid:
                tags.append("trajectory:valid")
            elif kinematic_metrics.trajectory_reason is not None:
                tags.append(f"trajectory:suppressed_{kinematic_metrics.trajectory_reason}")
            if kinematic_metrics.speed_valid:
                tags.append("speed:valid")
            elif kinematic_metrics.speed_status == "warming_up":
                tags.append("speed:warming_up")
            elif kinematic_metrics.speed_status:
                tags.append(f"speed:{kinematic_metrics.speed_status}")
        weaving_active = weaving_result is not None and weaving_result.active
        weaving_speed_risk = (
            weaving_active
            and kinematic_metrics is not None
            and kinematic_metrics.speed_valid
            and kinematic_metrics.speed_kmh is not None
            and float(kinematic_metrics.speed_kmh) >= self.dangerous_driving_speed_threshold_kmh
        )
        if weaving_active:
            tags.append("trajectory:weaving")
            for signal in weaving_result.signals:
                tags.append(f"trajectory:weaving:{signal}")
        if weaving_speed_risk:
            tags.append("trajectory:weaving_speed_risk")
        if direct_phone:
            tags.append("direct_cell_phone")
        if direct_cigarette:
            tags.append("direct_cigarette")
        if helmet_label in {"helmet:present", "helmet:absent"}:
            tags.append("helmet_detector")
            if helmet_confidence is not None and float(helmet_confidence) >= self.helmet_score_threshold:
                tags.append(f"{helmet_label}/confident")
            else:
                tags.append(helmet_label)
        tags.extend(self._weather_tags(weather_label, weather_confidence))
        if inactive_present:
            tags.append("inactive_background_vehicle")
        if qod_reason != "none":
            tags.append(f"qod:{qod_reason}")
        deduped: list[str] = []
        for tag in tags:
            if tag not in deduped:
                deduped.append(tag)
        return deduped

    def _update_attention_off_center(self, track_id: str, face_orientation_label: str | None, timestamp_ms: int) -> bool:
        if face_orientation_label not in {"sol", "sag"}:
            self._attention_since.pop(track_id, None)
            return False
        started = self._attention_since.setdefault(track_id, float(timestamp_ms))
        return (float(timestamp_ms) - started) >= self.attention_sustain_ms

    def _attention_vehicle_scale_ok(
        self,
        vehicle_bbox: BoundingBox | None,
        frame_shape: tuple[int, int, int] | tuple[int, int],
    ) -> bool:
        if self.attention_min_vehicle_area_ratio <= 0.0 or vehicle_bbox is None:
            return True
        frame_area = float(max(1, int(frame_shape[0])) * max(1, int(frame_shape[1])))
        return (float(vehicle_bbox.area) / frame_area) >= self.attention_min_vehicle_area_ratio

    @staticmethod
    def _normalize_aggregate_risk_label(label: str | None) -> str | None:
        if label is None:
            return None
        normalized = str(label).strip()
        if not normalized:
            return None
        if normalized == "normal":
            raise ValueError("aggregate_risk_label 'normal' olamaz")
        if any(char.isspace() for char in normalized):
            raise ValueError(f"aggregate_risk_label bosluk iceremez: {normalized!r}")
        return normalized

    @staticmethod
    def _normalize_aggregate_risk_sources(sources: list[str] | tuple[str, ...] | set[str] | None) -> set[str]:
        raw_sources = DEFAULT_AGGREGATE_RISK_SOURCES if sources is None else tuple(sources)
        normalized = {str(source).strip() for source in raw_sources if str(source).strip()}
        if not normalized:
            raise ValueError("aggregate_risk_sources bos olamaz")
        if "normal" in normalized:
            raise ValueError("aggregate_risk_sources 'normal' icermemeli")
        return normalized

    def _with_aggregate_risk_label(self, labels: list[str]) -> list[str]:
        aggregate_label = self.aggregate_risk_label
        if aggregate_label is None:
            return self._dedupe_or_normal(labels)
        source_active = any(label in self.aggregate_risk_sources for label in labels)
        normalized = [label for label in labels if label != aggregate_label]
        if source_active:
            normalized.append(aggregate_label)
        return self._dedupe_or_normal(normalized)

    @staticmethod
    def _dedupe_or_normal(labels: list[str]) -> list[str]:
        deduped: list[str] = []
        for label in labels:
            if label not in deduped:
                deduped.append(label)
        if not deduped:
            deduped.append("normal")
        return deduped

    def _apply_dangerous_duration_filter(self, track_id: str, labels: list[str], timestamp_ms: int) -> list[str]:
        filtered = list(labels)
        for label, state in (
            ("dangerous_driving", self._dangerous_since),
            ("slalom_motion", self._slalom_since),
        ):
            if label not in labels:
                state.pop(track_id, None)
                continue
            started = state.setdefault(track_id, float(timestamp_ms))
            if (float(timestamp_ms) - started) < self.dangerous_sustain_ms:
                filtered = [item for item in filtered if item != label]
        return self._with_aggregate_risk_label(filtered)

    def _mark_recent_object_behavior(self, track_id: str, timestamp_ms: int) -> None:
        suppress_until = float(timestamp_ms) + self.object_behavior_dangerous_suppression_ms
        self._object_behavior_suppress_until_ms[track_id] = max(
            suppress_until,
            self._object_behavior_suppress_until_ms.get(track_id, suppress_until),
        )

    def _apply_recent_object_behavior_suppression(
        self,
        track_id: str,
        labels: list[str],
        timestamp_ms: int,
    ) -> list[str]:
        suppress_until = self._object_behavior_suppress_until_ms.get(track_id)
        if suppress_until is None:
            return labels
        if float(timestamp_ms) > suppress_until:
            self._object_behavior_suppress_until_ms.pop(track_id, None)
            return labels
        suppressed_labels = {"dangerous_driving", "slalom_motion"}
        if not suppressed_labels.intersection(labels):
            return labels
        return self._with_aggregate_risk_label(
            [label for label in labels if label not in suppressed_labels]
        )

    def _build_derived_labels(
        self,
        *,
        behavior_label: str,
        face_orientation_label: str | None,
        attention_off_center: bool = False,
        fatigue_metrics: FatigueFrameMetrics | None,
        kinematic_metrics: KinematicMetrics | None,
        supporting_objects: list[ObjectDetectionResult],
        also_smoking: bool = False,
        weaving_result: MotionWeavingResult | None = None,
        helmet_label: str | None = None,
        weather_label: str | None = None,
        driver_action_labels: list[str] | None = None,
        driver_yawn_label: str | None = None,
    ) -> list[str]:
        labels: list[str] = []
        cabin_labels = sorted({obj.label for obj in supporting_objects if obj.label.startswith("cabin:")})
        cabin_distraction_present = bool(cabin_labels)
        fatigue_risk = fatigue_metrics is not None and fatigue_metrics.severity in {YELLOW, RED}
        speed_risk = (
            kinematic_metrics is not None
            and kinematic_metrics.speed_valid
            and kinematic_metrics.speed_kmh is not None
            and float(kinematic_metrics.speed_kmh) >= self.dangerous_driving_speed_threshold_kmh
        )
        direct_behavior_distraction = behavior_label in {"phone_call", "smoking"} or also_smoking

        if behavior_label != "normal":
            labels.append(behavior_label)
        # phone_call and smoking are not mutually exclusive (the driver can do
        # both); _final_behavior must pick a single primary label for the
        # annotation/QoD, but the derived_labels carry every confirmed
        # violation, so emit smoking alongside the primary when it was
        # independently detected.
        if also_smoking and "smoking" not in labels:
            labels.append("smoking")
        if cabin_distraction_present:
            labels.append("cabin_distraction_present")
            labels.extend(cabin_labels)
        action_labels = set(driver_action_labels or [])
        specific_looking_back = "looking_back" in action_labels
        action_explains_head_pose = "water_drinking" in action_labels
        if (
            attention_off_center
            and behavior_label != "phone_call"
            and not specific_looking_back
            and not action_explains_head_pose
        ):
            labels.append("driver_attention_off_center")
        for action_label in driver_action_labels or []:
            if action_label not in labels:
                labels.append(action_label)
        if driver_yawn_label is not None and driver_yawn_label not in labels:
            labels.append(driver_yawn_label)
        if fatigue_risk:
            labels.append("driver_eye_fatigue_risk")
        if helmet_label in {"helmet:present", "helmet:absent"}:
            labels.append(helmet_label)
        if weather_label is not None and weather_label.startswith("weather:"):
            labels.append(weather_label)
        # The official slalom label is a sustained lateral-motion decision and
        # remains available when metric speed is unobservable. The internal
        # dangerous-driving risk is stricter and still requires valid speed.
        weaving_active = weaving_result is not None and weaving_result.active
        if weaving_active and not direct_behavior_distraction:
            labels.append("slalom_motion")
        if speed_risk and not direct_behavior_distraction and weaving_active:
            labels.append("dangerous_driving")
        if kinematic_metrics is not None and kinematic_metrics.speed_valid and kinematic_metrics.speed_kmh is not None:
            labels.append(f"speed_kmh:{kinematic_metrics.speed_kmh:.1f}")
        return self._with_aggregate_risk_label(labels)

    def _draw_annotation(
        self,
        frame: np.ndarray,
        *,
        visible_tracks: list[Track],
        frame_events: dict[str, EventRecord],
        driver_roi_by_track: dict[str, BoundingBox],
        face_anchor_by_track: dict[str, BoundingBox],
        face_anchor_conf_by_track: dict[str, float],
        plate_conf_by_track: dict[str, float],
        supporting_objects_by_track: dict[str, list[ObjectDetectionResult]],
        explanation_tags_by_track: dict[str, list[str]],
        face_orientation_by_track: dict[str, tuple[str, FaceOrientationResult]] | None = None,
        fatigue_by_track: dict[str, FatigueFrameMetrics] | None = None,
        kinematics_by_track: dict[str, KinematicMetrics] | None = None,
        pose_overlay_by_track: dict[str, dict] | None = None,
    ) -> np.ndarray:
        annotated = frame.copy()
        face_orientation_by_track = face_orientation_by_track or {}
        fatigue_by_track = fatigue_by_track or {}
        kinematics_by_track = kinematics_by_track or {}
        pose_overlay_by_track = pose_overlay_by_track or {}
        interesting_track_ids = {
            track_id
            for track_id, event in frame_events.items()
            if (
                event.qod_state == "active"
                or event.behavior_label != "normal"
                or any(label.startswith("helmet:") for label in event.derived_labels)
            )
        }
        plate_color = (0, 165, 255)
        driver_roi_color = (255, 255, 0)
        face_color = (255, 0, 0)
        face_orientation_color = (0, 215, 255)
        trajectory_color = (0, 255, 255)
        speed_color = (32, 224, 32)
        fatigue_colors = {
            GREEN: (0, 255, 0),
            YELLOW: (0, 215, 255),
            RED: (0, 0, 255),
        }
        support_colors = {
            "cell phone": (255, 0, 255),
            "cigarette": (0, 0, 255),
            "helmet:present": (60, 220, 60),
            "helmet:absent": (0, 0, 255),
        }
        text_color = (255, 255, 255)
        # Overlay sizes scale with resolution so the look is consistent after
        # the output is downscaled to ~1080p (4K is drawn ~2x larger, then the
        # written video is downscaled, landing on the same on-screen weight).
        draw_scale = max(annotated.shape[0], annotated.shape[1]) / 1920.0
        if draw_scale < 1.0:
            draw_scale = 1.0
        label_font_scale = 0.55 * draw_scale
        label_thickness = max(1, int(round(draw_scale)))
        small_label_scale = 0.48 * draw_scale
        box_thickness = max(1, int(round(draw_scale)))
        state_colors = {
            "active_moving": (0, 255, 0),
            "inactive_stationary": (128, 128, 128),
            "candidate": (0, 215, 255),
        }
        for track in visible_tracks:
            color = state_colors.get(track.state, (255, 255, 255))
            cv2.rectangle(
                annotated,
                (track.bbox.x_min, track.bbox.y_min),
                (track.bbox.x_max, track.bbox.y_max),
                color,
                box_thickness,
            )
            event = frame_events.get(track.track_id)
            vehicle_label = (
                event.vehicle_type_label
                if event is not None and event.vehicle_type_label
                else track.vehicle_label or (event.vehicle_type if event is not None else None) or "vehicle"
            )
            vehicle_text = f"id:{track.track_id} {vehicle_label} {track.state}"
            if event is not None and event.analysis_scope == "detailed":
                # Show every confirmed violation, not just the single primary
                # behavior label: phone_call and smoking can co-occur and both
                # belong on the overlay (the data carries both in derived_labels).
                violations = [
                    label for label in event.derived_labels
                    if label in ("phone_call", "smoking", "dangerous_driving", "helmet:absent")
                ]
                behavior_text = "+".join(violations) if violations else event.behavior_label
                vehicle_text = f"{vehicle_text} {behavior_text}:{event.behavior_conf:.2f}"
            elif event is not None:
                vehicle_text = f"{vehicle_text} vehicle_only"
            cv2.putText(
                annotated,
                vehicle_text,
                (track.bbox.x_min, max(20, track.bbox.y_min - 10)),
                cv2.FONT_HERSHEY_SIMPLEX,
                label_font_scale,
                color,
                label_thickness,
                cv2.LINE_AA,
            )
            if track.track_id in kinematics_by_track:
                metrics = kinematics_by_track[track.track_id]
                # Always draw the image-space trajectory, even when scene
                # calibration is absent (plate-only speed mode): the trail
                # points are populated from the contact-point history
                # regardless of calibration validity.
                if len(metrics.image_trail) >= 2:
                    cv2.polylines(
                        annotated,
                        [np.asarray(metrics.image_trail, dtype=np.int32)],
                        False,
                        trajectory_color,
                        box_thickness,
                        cv2.LINE_AA,
                    )
                # Speed text keys off speed_valid (set by the plate-metric
                # override) rather than calibration validity, so plate-only
                # speeds are shown even with no scene calibration.
                if metrics.speed_valid and metrics.speed_kmh is not None:
                    source_text = f"[{metrics.speed_source}]" if metrics.speed_source else ""
                    cv2.putText(
                        annotated,
                        f"spd:{metrics.speed_kmh:.1f}km/h {source_text}",
                        (track.bbox.x_min, min(frame.shape[0] - 36, track.bbox.y_max + 24)),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        small_label_scale,
                        speed_color,
                        label_thickness,
                        cv2.LINE_AA,
                    )
                elif metrics.speed_status == "warming_up":
                    cv2.putText(
                        annotated,
                        "spd:warming_up",
                        (track.bbox.x_min, min(frame.shape[0] - 12, track.bbox.y_max + 24)),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        small_label_scale,
                        trajectory_color,
                        label_thickness,
                        cv2.LINE_AA,
                    )
            if event is not None and event.plate_bbox is not None:
                cv2.rectangle(
                    annotated,
                    (event.plate_bbox.x_min, event.plate_bbox.y_min),
                    (event.plate_bbox.x_max, event.plate_bbox.y_max),
                    plate_color,
                    box_thickness,
                )
                if event.plate_text:
                    cv2.putText(
                        annotated,
                        f"plate:{event.plate_text} p:{plate_conf_by_track.get(track.track_id, 0.0):.2f}",
                        (event.plate_bbox.x_min, max(20, event.plate_bbox.y_min - 10)),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        label_font_scale,
                        plate_color,
                        label_thickness,
                        cv2.LINE_AA,
                    )
                elif track.track_id in plate_conf_by_track:
                    cv2.putText(
                        annotated,
                        f"plate_conf:{plate_conf_by_track[track.track_id]:.2f}",
                        (event.plate_bbox.x_min, max(20, event.plate_bbox.y_min - 10)),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        label_font_scale,
                        plate_color,
                        label_thickness,
                        cv2.LINE_AA,
                    )
        for track_id, driver_roi_bbox in driver_roi_by_track.items():
            if not self.draw_driver_roi or track_id not in interesting_track_ids:
                continue
            cv2.rectangle(
                annotated,
                (driver_roi_bbox.x_min, driver_roi_bbox.y_min),
                (driver_roi_bbox.x_max, driver_roi_bbox.y_max),
                driver_roi_color,
                box_thickness,
            )
            cv2.putText(
                annotated,
                f"driver_roi:{track_id}",
                (driver_roi_bbox.x_min, min(frame.shape[0] - 10, driver_roi_bbox.y_max + 20)),
                cv2.FONT_HERSHEY_SIMPLEX,
                label_font_scale,
                driver_roi_color,
                label_thickness,
                cv2.LINE_AA,
            )
        for track_id, face_anchor_bbox in face_anchor_by_track.items():
            if (
                track_id not in interesting_track_ids
                and track_id not in face_orientation_by_track
                and track_id not in fatigue_by_track
            ):
                continue
            cv2.rectangle(
                annotated,
                (face_anchor_bbox.x_min, face_anchor_bbox.y_min),
                (face_anchor_bbox.x_max, face_anchor_bbox.y_max),
                face_color,
                box_thickness,
            )
            cv2.putText(
                annotated,
                f"driver_face:{track_id}:{face_anchor_conf_by_track.get(track_id, 0.0):.2f}",
                (face_anchor_bbox.x_min, max(20, face_anchor_bbox.y_min - 10)),
                cv2.FONT_HERSHEY_SIMPLEX,
                small_label_scale,
                face_color,
                label_thickness,
                cv2.LINE_AA,
            )
            face_status_text = None
            face_status_color = face_orientation_color
            if track_id in face_orientation_by_track:
                face_dir, orientation = face_orientation_by_track[track_id]
                face_status_text = f"face:{face_dir} yaw:{orientation.yaw:.1f}"
            if track_id in fatigue_by_track:
                fatigue_metrics = fatigue_by_track[track_id]
                fatigue_color = fatigue_colors.get(fatigue_metrics.severity, (0, 255, 0))
                fatigue_text = f"fatigue:{fatigue_metrics.severity}"
                face_status_text = f"{face_status_text} {fatigue_text}" if face_status_text else fatigue_text
                face_status_color = fatigue_color if face_status_text == fatigue_text else face_status_color
            if face_status_text is not None:
                cv2.putText(
                    annotated,
                    face_status_text,
                    (face_anchor_bbox.x_min, max(42, face_anchor_bbox.y_min - 32)),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    small_label_scale,
                    face_status_color,
                    label_thickness,
                    cv2.LINE_AA,
                )
        for track_id, objects in supporting_objects_by_track.items():
            for obj in objects:
                object_color = (0, 200, 255) if obj.label.startswith("cabin:") else support_colors.get(obj.label, (255, 0, 255))
                cv2.rectangle(
                    annotated,
                    (obj.bbox.x_min, obj.bbox.y_min),
                    (obj.bbox.x_max, obj.bbox.y_max),
                    object_color,
                    box_thickness,
                )
                cv2.putText(
                    annotated,
                    f"{track_id}:{obj.label}:{obj.confidence:.2f}",
                    (obj.bbox.x_min, max(20, obj.bbox.y_min - 10)),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    small_label_scale,
                    object_color,
                    label_thickness,
                    cv2.LINE_AA,
                )
        # Pose-gesture overlay: the driver skeleton + the gesture that triggered
        # the behavior. Phone has no object box (the detector cannot see the
        # occluded phone), so the hand-to-ear gesture IS the visible evidence;
        # smoking draws its nose-anchored mouth ROI.
        pose_color = (0, 255, 255)
        phone_gesture_color = (255, 0, 255)
        smoke_box_color = (0, 0, 255)
        pose_phone_active = False
        pose_smoking_active = False
        for track_id, ov in pose_overlay_by_track.items():
            kps = ov["kps"]

            def _kp(i, _kps=kps):
                x, y, c = _kps[i]
                return (int(x), int(y)) if float(c) > 0.25 else None

            for a, b in ((9, 7), (7, 5), (10, 8), (8, 6), (5, 6), (3, 0), (4, 0)):
                pa, pb = _kp(a), _kp(b)
                if pa and pb:
                    cv2.line(annotated, pa, pb, pose_color, box_thickness, cv2.LINE_AA)
            for idx in (0, 3, 4, 5, 6, 7, 8, 9, 10):
                p = _kp(idx)
                if p:
                    cv2.circle(annotated, p, max(2, int(round(3 * draw_scale))), pose_color, -1)
            if ov.get("phone"):
                pose_phone_active = True
                for wri, ear in ((9, 3), (10, 4)):
                    pw, pe = _kp(wri), _kp(ear)
                    if pw and pe:
                        cv2.line(annotated, pw, pe, phone_gesture_color, max(2, int(round(2 * draw_scale))), cv2.LINE_AA)
            if ov.get("smoking") and ov.get("mouth_roi") is not None:
                pose_smoking_active = True
                mr = ov["mouth_roi"]
                cv2.rectangle(annotated, (mr.x_min, mr.y_min), (mr.x_max, mr.y_max), smoke_box_color, box_thickness)
        # Pose-gesture legend as a top-left HUD, color-matched to the on-driver
        # geometry (magenta hand->ear line = phone, red box = cigarette ROI).
        # Kept clear of the face/fatigue labels that cluster around the head.
        hud_entries = []
        if pose_phone_active:
            hud_entries.append(("TELEFON (pose jesti)", phone_gesture_color))
        if pose_smoking_active:
            hud_entries.append(("SIGARA (pose ROI)", smoke_box_color))
        hud_pad = int(round(8 * draw_scale))
        hud_x = int(round(14 * draw_scale))
        hud_y = int(round(92 * draw_scale))
        for hud_text, hud_col in hud_entries:
            (tw, th), _ = cv2.getTextSize(hud_text, cv2.FONT_HERSHEY_SIMPLEX, label_font_scale, label_thickness)
            cv2.rectangle(annotated, (hud_x, hud_y - th - hud_pad), (hud_x + tw + 2 * hud_pad, hud_y + hud_pad), (0, 0, 0), -1)
            cv2.putText(
                annotated, hud_text, (hud_x + hud_pad, hud_y),
                cv2.FONT_HERSHEY_SIMPLEX, label_font_scale, hud_col, label_thickness, cv2.LINE_AA,
            )
            hud_y += th + int(round(18 * draw_scale))
        if explanation_tags_by_track:
            summary_tags = []
            for track_id, tags in explanation_tags_by_track.items():
                summary_tags.append(f"{track_id}:{','.join(tags[:2])}")
            cv2.putText(
                annotated,
                "xai:" + " | ".join(summary_tags[:3]),
                (20, annotated.shape[0] - 20),
                cv2.FONT_HERSHEY_SIMPLEX,
                label_font_scale,
                text_color,
                label_thickness,
                cv2.LINE_AA,
            )
        has_metric_speed = any(
            metrics.speed_valid and metrics.speed_kmh is not None
            for metrics in kinematics_by_track.values()
        )
        if not self.scene_calibration.ready and not has_metric_speed:
            cv2.putText(
                annotated,
                "speed:suppressed_low_calibration",
                (18, 42),
                cv2.FONT_HERSHEY_SIMPLEX,
                label_font_scale,
                trajectory_color,
                label_thickness,
                cv2.LINE_AA,
            )
        if self.draw_debug_inset:
            inset_track_id = next((track_id for track_id in driver_roi_by_track if track_id in interesting_track_ids), None)
            if inset_track_id is None:
                return annotated
            driver_roi_bbox = driver_roi_by_track[inset_track_id]
            inset = frame[driver_roi_bbox.y_min:driver_roi_bbox.y_max, driver_roi_bbox.x_min:driver_roi_bbox.x_max].copy()
            if inset.size != 0:
                inset_height = min(180, max(60, inset.shape[0] * 2))
                inset_width = min(280, max(80, int(inset.shape[1] * (inset_height / inset.shape[0]))))
                resized = cv2.resize(inset, (inset_width, inset_height))
                inset_x = max(10, annotated.shape[1] - inset_width - 10)
                inset_y = 10
                annotated[inset_y:inset_y + inset_height, inset_x:inset_x + inset_width] = resized
                cv2.rectangle(
                    annotated,
                    (inset_x, inset_y),
                    (inset_x + inset_width, inset_y + inset_height),
                    driver_roi_color,
                    box_thickness,
                )
                cv2.putText(
                    annotated,
                    f"driver zoom:{inset_track_id}",
                    (inset_x, inset_y + inset_height + 18),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.5,
                    driver_roi_color,
                    2,
                    cv2.LINE_AA,
                )
        return annotated

    def process_video(
        self,
        input_path: Path,
        *,
        event_callback: Callable[[EventRecord, EvidenceRecord, dict[str, object]], None] | None = None,
        collect_annotations: bool = True,
    ) -> tuple[list[EventRecord], list[EvidenceRecord]]:
        capture = cv2.VideoCapture(str(input_path))
        if not capture.isOpened():
            msg = f"Video acilamadi: {input_path}"
            raise ModelArtifactError(msg)

        events: list[EventRecord] = []
        evidence_records: list[EvidenceRecord] = []
        frame_index = 0
        runtime_ts = int(time.time() * 1000)
        fps = float(capture.get(cv2.CAP_PROP_FPS) or 10.0)
        self.annotated_fps = max(1.0, fps / max(1, int(self.sample_every_n_frames)))
        sampled_frame_ms = int(round(1000.0 * self.sample_every_n_frames / fps))
        fatigue_window_frames = max(1, int(round(self.fatigue_perclos_window_seconds * fps / self.sample_every_n_frames)))
        support_promotion_frames = self._compute_duration_frames(self.support_promotion_seconds, sampled_frame_ms)
        new_track_boost_frames = self._compute_duration_frames(self.new_track_boost_seconds, sampled_frame_ms)
        cabin_cache_ttl_ms = int(round(self.cabin_cache_ttl_seconds * 1000.0))
        self.phone_history = {}
        self.smoking_history = {}
        self._object_behavior_suppress_until_ms = {}
        self._dangerous_since = {}
        self._slalom_since = {}
        self._attention_since = {}
        self.motion_weaving_state.reset()
        self._kin_width_history = {}
        self._side_profile_history = {}
        self._plate_metric_cache = {}
        self._plate_metric_speed_history = {}
        self._plate_metric_last_valid = {}
        self._plate_metric_seen_tracks = set()
        self._plate_observed_tracks = set()
        if self.plate_metric_estimator is not None:
            self.plate_metric_estimator.reset_all_tracks()
        self.cabin_label_streaks = {}
        self.helmet_history = {}
        self.helmet_cache = {}
        self.weather_history = deque(maxlen=self.weather_window_frames)
        self.weather_cache = None
        self.weather_sample_count = 0
        self.vehicle_type_cache = {}
        self.vehicle_type_votes = {}
        self.vehicle_type_confidence_sums = {}
        self.face_orientation_history = {}
        self.face_orientation_cache = {}
        self._looking_back_since = {}
        self._looking_back_yaw_history = {}
        self.fatigue_state = {}
        self.fatigue_cache = {}
        self.driver_action_history = {}
        self.driver_action_cache = {}
        self.driver_yawn_history = {}
        self.driver_yawn_cache = {}
        self.cabin_cache = {}
        self.support_promotion_until = {}
        self.plate_runtime_state = {}
        self.ocr_history = {}
        self.anchor_state = {}
        self.track_sample_counts = {}
        self.fatigue_metrics = []
        self.trajectory_metrics = []
        self.speed_metrics = []
        self.kinematics_state = {}
        self.pending_contact_history = {}
        self.side_profile_background_gray = self._build_side_profile_background_gray(input_path)
        if self.async_scene_calibration_enabled and not self.scene_calibration.ready:
            if self._async_scene_bootstrap is None or int(getattr(self._async_scene_bootstrap, "sampled_frames", 0)) > 0:
                self._async_scene_bootstrap = SceneGeometryBootstrapV2(
                    calibration_bootstrap_frames=self.async_scene_max_bootstrap_frames,
                )
            self._async_scene_worker = None
            self._async_scene_result = None
            self._async_scene_attempts = 0
            self._async_scene_next_bootstrap_frames = self.async_scene_calibration_bootstrap_frames

        while True:
            has_frame = capture.grab()
            if not has_frame:
                break
            frame_index += 1
            if frame_index % self.sample_every_n_frames != 0:
                continue
            has_frame, frame = capture.retrieve()
            if not has_frame:
                break

            source_frame = frame.copy()
            low_frame = self._downscale(frame, self.low_quality_width, self.low_quality_height)
            blur_variance = self._blur_variance(low_frame)
            detections = self.vehicle_detector.predict(low_frame)
            selection = self.tracker.update(detections, low_frame.shape)
            self._poll_async_scene_calibration()
            calibration_tracks = self._source_tracks_for_scene_calibration(selection, low_frame, source_frame)
            self._maybe_feed_async_scene_calibration(source_frame, calibration_tracks)
            visible_track_ids = {track.track_id for track in selection.visible_tracks}
            stale_runtime_track_ids = [
                track_id
                for track_id in self.kinematics_state
                if track_id not in visible_track_ids
            ]
            for stale_track_id in stale_runtime_track_ids:
                self._clear_track_runtime_state(stale_track_id)
            frame_timestamp_ms = int(round(((frame_index - 1) / fps) * 1000.0))
            frame_hash = sha256_frame(low_frame)
            weather_label: str | None = None
            weather_confidence = 0.0
            if self.weather_enabled:
                self.weather_sample_count += 1
                run_weather = (
                    self.weather_sample_count == 1
                    or self.weather_sample_count % self.weather_run_interval_frames == 0
                )
                if run_weather:
                    self.weather_cache = self._predict_weather(source_frame)
                weather_label, weather_confidence = self._update_weather_evidence(
                    self.weather_cache,
                    update_history=run_weather,
                )
            analyses: list[dict[str, object]] = []
            analyzed_track_ids: set[str] = set()
            seen_cabin_label_keys: set[tuple[str, str]] = set()
            for track in self._rank_active_tracks(selection.active_tracks):
                analyzed_track_ids.add(track.track_id)
                track_id = track.track_id
                self.track_sample_counts[track_id] = self.track_sample_counts.get(track_id, 0) + 1
                sample_count = self.track_sample_counts[track_id]
                driver_roi_bbox, face_anchor_bbox, face_anchor_conf, driver_anchor_tags, visible_ratio = self._resolve_driver_anchor(
                    track_id,
                    low_frame,
                    track.bbox,
                )
                source_vehicle_bbox = self._scale_bbox(track.bbox, low_frame, source_frame)
                vehicle_type_result = self._vehicle_type_for_track(
                    track=track,
                    frame=source_frame,
                    vehicle_bbox=source_vehicle_bbox,
                    sample_count=sample_count,
                )
                source_driver_roi_bbox = self._scale_bbox(driver_roi_bbox, low_frame, source_frame)
                source_face_anchor_bbox = self._scale_bbox(face_anchor_bbox, low_frame, source_frame)
                anchor_valid, anchor_validity_tag = self._anchor_validity(driver_roi_bbox, visible_ratio, face_anchor_conf)
                if anchor_validity_tag is not None:
                    driver_anchor_tags = list(driver_anchor_tags) + [anchor_validity_tag]
                # Pose-based phone-call gesture (hand-to-ear). Runs from the
                # vehicle box, independent of the face anchor, so it catches
                # calls the object detector and the face-ROI phone search miss.
                driver_pose = self._detect_driver_pose(source_frame, source_vehicle_bbox)
                pose_phone_hit = self._phone_gesture_from_driver(driver_pose)
                if self.pose_debug_enabled and self._last_pose_debug is not None:
                    self.pose_debug_metrics.append(
                        {"frame_index": frame_index, "track_id": track_id, **self._last_pose_debug}
                    )
                strong_phone_pose = self._update_phone_pose_evidence(track_id, pose_phone_hit)
                pose_smoking_hit = self._smoking_gesture_from_driver(driver_pose, source_frame)
                if self.pose_debug_enabled and self._last_smoking_debug is not None:
                    self.pose_debug_metrics.append(
                        {"frame_index": frame_index, "track_id": track_id, "kind": "smoking", **self._last_smoking_debug}
                    )
                strong_smoking_pose = self._update_smoking_pose_evidence(track_id, pose_smoking_hit)
                if strong_smoking_pose:
                    driver_anchor_tags = list(driver_anchor_tags) + ["smoking_pose_mouth"]
                if strong_phone_pose:
                    driver_anchor_tags = list(driver_anchor_tags) + ["phone_call_pose_gesture"]
                # Pose-gesture overlay data: phone (hand-to-ear) has no object box
                # to draw because the detector cannot see the occluded phone, so
                # the gesture itself is the only visual evidence; smoking gets its
                # nose-anchored mouth ROI drawn. Captured in source coords.
                pose_draw_kps = driver_pose.keypoints if driver_pose is not None else None
                pose_draw_mouth_roi = None
                if driver_pose is not None and strong_smoking_pose:
                    _pose_hs = self._pose_head_scale(driver_pose.keypoints)
                    if _pose_hs is not None:
                        pose_draw_mouth_roi = self._pose_mouth_roi(driver_pose, _pose_hs, source_frame.shape)
                # Keep a short grace period around a phone gesture. This avoids
                # a momentary detector dropout without suppressing later motion.
                if pose_phone_hit:
                    self._mark_recent_object_behavior(track_id, frame_timestamp_ms)
                run_face_orientation = anchor_valid and self._should_run_support_signal(
                    track_id=track_id,
                    sample_count=sample_count,
                    normal_interval=self.face_orientation_interval_frames,
                    promoted_interval=self.face_orientation_promotion_interval_frames,
                    new_track_boost_frames=new_track_boost_frames,
                )
                if run_face_orientation:
                    face_orientation_label, face_orientation_result = self._predict_face_orientation(
                        track_id=track_id,
                        frame=source_frame,
                        face_anchor_bbox=source_face_anchor_bbox if anchor_valid else None,
                        vehicle_bbox=source_vehicle_bbox if anchor_valid else None,
                    )
                    if face_orientation_label is not None and face_orientation_result is not None:
                        self.face_orientation_cache[track_id] = (face_orientation_label, face_orientation_result)
                    else:
                        self.face_orientation_cache.pop(track_id, None)
                else:
                    cached_face = self.face_orientation_cache.get(track_id) if anchor_valid else None
                    if cached_face is None:
                        face_orientation_label, face_orientation_result = None, None
                    else:
                        face_orientation_label, face_orientation_result = cached_face

                run_fatigue = anchor_valid and self._should_run_support_signal(
                    track_id=track_id,
                    sample_count=sample_count,
                    normal_interval=self.fatigue_interval_frames,
                    promoted_interval=self.fatigue_promotion_interval_frames,
                    new_track_boost_frames=new_track_boost_frames,
                )
                fatigue_metrics = None
                if run_fatigue:
                    fatigue_metrics = self._predict_fatigue_metrics(
                        track_id=track_id,
                        frame=source_frame,
                        face_anchor_bbox=source_face_anchor_bbox if anchor_valid else None,
                        vehicle_bbox=source_vehicle_bbox if anchor_valid else None,
                        timestamp_ms=frame_timestamp_ms,
                        sampled_frame_ms=sampled_frame_ms,
                        perclos_window_frames=fatigue_window_frames,
                    )
                    if fatigue_metrics is not None and fatigue_metrics.face_present:
                        self.fatigue_cache[track_id] = fatigue_metrics
                    else:
                        self.fatigue_cache.pop(track_id, None)
                else:
                    fatigue_metrics = self.fatigue_cache.get(track_id) if anchor_valid else None

                driver_action_roi = (
                    self._driver_action_roi(source_vehicle_bbox, source_frame.shape)
                    if anchor_valid and source_vehicle_bbox is not None
                    else None
                )
                run_driver_action = anchor_valid and self._should_run_support_signal(
                    track_id=track_id,
                    sample_count=sample_count,
                    normal_interval=self.driver_action_interval_frames,
                    promoted_interval=self.driver_action_interval_frames,
                    new_track_boost_frames=new_track_boost_frames,
                )
                semantic_action_result_pre = None
                if run_driver_action:
                    driver_action_result = self._predict_driver_action(source_frame, driver_action_roi)
                    if driver_action_result is not None and driver_action_result.label != "water_drinking":
                        driver_action_result = None
                    drinking_object = None
                    if (
                        self.cabin_object_detector is not None
                        and source_vehicle_bbox is not None
                        and source_face_anchor_bbox is not None
                    ):
                        drinking_boxes = self.cabin_object_detector.predict_roi(
                            source_frame,
                            source_vehicle_bbox,
                            score_threshold=self.drinking_candidate_score_threshold,
                        )
                        drinking_object = self._drinking_object_near_face(
                            drinking_boxes,
                            source_face_anchor_bbox,
                            min_confidence=self.drinking_candidate_score_threshold,
                        )
                    if drinking_object is not None:
                        semantic_action_result_pre = self._predict_semantic_action(
                            source_frame,
                            source_driver_roi_bbox,
                        )
                    semantic_drinking = self._confirmed_drinking_action(
                        drinking_object,
                        semantic_action_result_pre,
                    )
                    if semantic_drinking is not None:
                        driver_action_result = semantic_drinking
                    elif self.semantic_action_verifier is not None or drinking_object is None:
                        # A classifier-only drinking decision is too ambiguous;
                        # require both independent bottle/cup evidence and the
                        # configured semantic verifier when it is available.
                        driver_action_result = None
                    driver_action_labels_pre = self._update_driver_action_evidence(
                        track_id,
                        driver_action_result,
                        update_history=True,
                    )
                else:
                    driver_action_labels_pre = (
                        self._update_driver_action_evidence(track_id, None, update_history=False)
                        if anchor_valid
                        else []
                    )
                if run_fatigue:
                    driver_yawn_result = None
                    if fatigue_metrics is not None and fatigue_metrics.is_yawning:
                        driver_yawn_result = DriverActionClassificationResult(
                            label="driver_yawning",
                            confidence=fatigue_metrics.mouth_open_score,
                            scores={"driver_yawning": fatigue_metrics.mouth_open_score},
                        )
                    driver_yawn_label_pre = self._update_driver_yawn_evidence(
                        track_id,
                        driver_yawn_result,
                        update_history=True,
                    )
                else:
                    driver_yawn_label_pre = (
                        self._update_driver_yawn_evidence(track_id, None, update_history=False)
                        if anchor_valid
                        else None
                    )

                if run_fatigue and fatigue_metrics is not None:
                    self.fatigue_metrics.append(
                        {
                            "frame_index": frame_index,
                            "timestamp_ms": frame_timestamp_ms,
                            "track_id": track_id,
                            "face_present": fatigue_metrics.face_present,
                            "eye_closed_left": fatigue_metrics.eye_closed_left,
                            "eye_closed_right": fatigue_metrics.eye_closed_right,
                            "eye_closed_mean": fatigue_metrics.eye_closed_mean,
                            "is_closed": fatigue_metrics.is_closed,
                            "perclos_5s": fatigue_metrics.perclos_5s,
                            "long_eye_closure_ms": fatigue_metrics.long_eye_closure_ms,
                            "severity": fatigue_metrics.severity,
                            "mouth_open_score": fatigue_metrics.mouth_open_score,
                            "is_yawning": fatigue_metrics.is_yawning,
                        }
                    )
                calibration_frame_shape = self.scene_calibration.frame_shape
                use_low_calibration_coordinates = (
                    calibration_frame_shape == low_frame.shape[:2]
                )
                kinematic_vehicle_bbox = track.bbox if use_low_calibration_coordinates else source_vehicle_bbox
                kinematic_frame_shape = low_frame.shape if use_low_calibration_coordinates else source_frame.shape
                kinematic_metrics = self._predict_kinematics(
                    track_id=track_id,
                    vehicle_bbox=kinematic_vehicle_bbox,
                    timestamp_ms=frame_timestamp_ms,
                    frame_shape=kinematic_frame_shape,
                )
                self.trajectory_metrics.append(
                    {
                        "frame_index": frame_index,
                        "timestamp_ms": frame_timestamp_ms,
                        "track_id": track_id,
                        "vehicle_type": track.vehicle_label,
                        "valid": kinematic_metrics.valid,
                        "calibration_confidence": kinematic_metrics.calibration_confidence,
                        "suppressed_reason": kinematic_metrics.trajectory_reason,
                        "image_point": {
                            "x": kinematic_metrics.image_point[0],
                            "y": kinematic_metrics.image_point[1],
                        },
                        "world_point_m": (
                            None
                            if kinematic_metrics.world_point_m is None
                            else {
                                "x": round(float(kinematic_metrics.world_point_m[0]), 4),
                                "y": round(float(kinematic_metrics.world_point_m[1]), 4),
                            }
                        ),
                        "heading_deg": kinematic_metrics.heading_deg,
                        "image_trail_length": len(kinematic_metrics.image_trail),
                    }
                )
                if not anchor_valid:
                    self._clear_anchor_dependent_state(track_id)
                phone_search_roi = (
                    self._phone_search_roi(source_driver_roi_bbox, source_vehicle_bbox, source_frame.shape)
                    if anchor_valid and source_driver_roi_bbox is not None and source_vehicle_bbox is not None
                    else None
                )
                phone_boxes_pre = self.phone_detector.predict_roi(source_frame, phone_search_roi) if phone_search_roi is not None else []
                water_drinking_active_pre = (
                    semantic_action_result_pre is not None
                    and semantic_action_result_pre.label == "water_drinking"
                ) or any(label == "water_drinking" for label, _confidence in driver_action_labels_pre)
                if water_drinking_active_pre:
                    # Bottles are a known visual confounder for the generic
                    # COCO phone class. Candidate-gated semantic water evidence
                    # takes precedence over the object-only phone path; the
                    # independent hand-to-ear pose path remains available.
                    phone_boxes_pre = []
                smoking_search_roi, smoking_roi_tags = self._smoking_search_roi(
                    track_id=track_id,
                    face_bbox=source_face_anchor_bbox,
                    face_direction=face_orientation_label,
                    vehicle_bbox=source_vehicle_bbox,
                    frame_shape=source_frame.shape,
                )
                if smoking_roi_tags:
                    driver_anchor_tags = list(driver_anchor_tags) + smoking_roi_tags
                smoking_boxes_pre = self.smoking_detector.predict_roi(source_frame, smoking_search_roi) if smoking_search_roi is not None else []
                if anchor_valid:
                    strong_smoking_pre, smoking_supporting_pre, smoking_conf_pre = self._update_smoking_evidence(track_id, smoking_boxes_pre)
                else:
                    strong_smoking_pre, smoking_supporting_pre, smoking_conf_pre = self._update_smoking_evidence(track_id, smoking_boxes_pre)
                # Pose-anchored mouth-ROI cigarette signal: an independent,
                # face-anchor-free path that recovers smoking the coarse ROI
                # misses. OR it into the smoking decision.
                if strong_smoking_pose:
                    strong_smoking_pre = True
                cabin_boxes_pre: list[ObjectDetectionResult] = []
                cabin_supporting_pre: list[SupportingObjectRecord] = []
                if anchor_valid:
                    strong_phone, phone_supporting_pre, phone_conf_pre = self._update_phone_evidence(track_id, phone_boxes_pre)
                else:
                    strong_phone = False
                    phone_supporting_pre = []
                    phone_conf_pre = 0.0
                # Pose gesture is an independent phone-call signal: OR it in so a
                # detected call counts even without a face anchor or visible phone.
                if strong_phone_pose:
                    strong_phone = True
                    phone_conf_pre = max(phone_conf_pre, self.phone_confidence_threshold)
                semantic_candidate_active = (
                    strong_phone
                    or strong_smoking_pre
                    or bool(phone_boxes_pre)
                    or bool(smoking_boxes_pre)
                    or strong_phone_pose
                    or strong_smoking_pose
                )
                if (
                    self.semantic_action_verifier is not None
                    and semantic_action_result_pre is None
                    and semantic_candidate_active
                ):
                    semantic_action_result_pre = self._predict_semantic_action(
                        source_frame,
                        source_driver_roi_bbox,
                    )
                if not self._semantic_action_confirmed(semantic_action_result_pre, "phone_call"):
                    strong_phone = False
                    phone_supporting_pre = []
                    phone_conf_pre = 0.0
                if not self._semantic_action_confirmed(semantic_action_result_pre, "smoking"):
                    strong_smoking_pre = False
                    smoking_supporting_pre = []
                    smoking_conf_pre = 0.0
                smoking_boxes_effective_pre = smoking_boxes_pre if strong_smoking_pre else []
                plate_state = self._plate_state(track_id)
                should_run_plate = source_vehicle_bbox is not None and self._should_run_plate_detector(
                    track_id=track_id,
                    sample_count=sample_count,
                )
                if should_run_plate and source_vehicle_bbox is not None:
                    plate_detection_pre = self.plate_detector.predict_vehicle(source_frame, source_vehicle_bbox)
                    plate_bbox_pre = plate_detection_pre.bbox if plate_detection_pre is not None else None
                    plate_conf_pre = plate_detection_pre.confidence if plate_detection_pre is not None else None
                    plate_state.last_plate_bbox = plate_bbox_pre
                    plate_state.last_plate_conf = plate_conf_pre
                    plate_bbox_is_fresh = plate_bbox_pre is not None
                    if plate_bbox_is_fresh:
                        self._plate_observed_tracks.add(track_id)
                else:
                    plate_bbox_pre = plate_state.last_plate_bbox
                    plate_conf_pre = plate_state.last_plate_conf
                    plate_bbox_is_fresh = False
                # Only feed the plate-metric estimator a plate box detected on THIS
                # frame; a reused (stale) box at the previous location on the current
                # frame would corrupt the 3D trajectory and the speed.
                kinematic_metrics = self._apply_plate_metric_speed(
                    track_id=track_id,
                    timestamp_ms=frame_timestamp_ms,
                    plate_bbox=plate_bbox_pre if plate_bbox_is_fresh else None,
                    source_frame=source_frame,
                    base_metrics=kinematic_metrics,
                    vehicle_label=track.vehicle_label,
                )
                kinematic_metrics = self._apply_road_plane_track_speed(
                    track_id=track_id,
                    base_metrics=kinematic_metrics,
                )
                kinematic_metrics = self._apply_side_profile_metric_speed(
                    track_id=track_id,
                    timestamp_ms=frame_timestamp_ms,
                    vehicle_bbox=source_vehicle_bbox,
                    base_metrics=kinematic_metrics,
                    vehicle_label=track.vehicle_label,
                    frame_shape=source_frame.shape,
                    source_frame=source_frame,
                )
                self.speed_metrics.append(
                    {
                        "frame_index": frame_index,
                        "timestamp_ms": frame_timestamp_ms,
                        "track_id": track_id,
                        "vehicle_type": track.vehicle_label,
                        "valid": kinematic_metrics.speed_valid,
                        "calibration_confidence": kinematic_metrics.calibration_confidence,
                        "suppressed_reason": None if kinematic_metrics.speed_valid else kinematic_metrics.speed_status,
                        "speed_status": kinematic_metrics.speed_status,
                        "speed_kmh": kinematic_metrics.speed_kmh,
                        "speed_kmh_max": kinematic_metrics.speed_kmh_max,
                        "speed_source": kinematic_metrics.speed_source,
                        "heading_deg": kinematic_metrics.heading_deg,
                    }
                )
                should_run_ocr = plate_bbox_pre is not None and self._should_run_ocr(
                    track_id=track_id,
                    sample_count=sample_count,
                )
                if should_run_ocr:
                    ocr_frame_pre = self.ocr_model.predict_plate(source_frame, plate_bbox_pre)
                elif plate_state.last_ocr_result is not None:
                    previous_ocr = plate_state.last_ocr_result
                    ocr_frame_pre = OCRResult(
                        text=previous_ocr.text,
                        confidence=previous_ocr.confidence,
                        bbox=plate_bbox_pre,
                    )
                else:
                    ocr_frame_pre = OCRResult(text=None, confidence=None, bbox=plate_bbox_pre)
                if should_run_ocr:
                    ocr_pre, ocr_unstable = self._consensus_ocr(track_id, ocr_frame_pre)
                    self._update_plate_lock_state(
                        track_id=track_id,
                        plate_bbox=plate_bbox_pre,
                        ocr_result=ocr_pre,
                    )
                else:
                    ocr_pre = ocr_frame_pre
                    ocr_unstable = False
                if plate_bbox_pre is None:
                    plate_state.locked = False
                behavior_result_pre = self._final_behavior(
                    strong_phone=strong_phone,
                    phone_conf=phone_conf_pre,
                    smoking_detected=strong_smoking_pre,
                    smoking_conf=smoking_conf_pre,
                )
                plate_area_ratio = None
                if plate_bbox_pre is not None:
                    plate_area_ratio = plate_bbox_pre.area / float(source_frame.shape[0] * source_frame.shape[1])
                decision = self.qod_scorer.decide(
                    plate_conf=plate_conf_pre,
                    plate_area_ratio=plate_area_ratio,
                    blur_variance=blur_variance,
                    behavior_label=behavior_result_pre.label,
                    behavior_conf=behavior_result_pre.confidence,
                    ocr_conf=ocr_pre.confidence,
                    ocr_unstable=ocr_unstable or ocr_pre.text is None,
                )
                run_cabin = self._should_run_support_signal(
                    track_id=track_id,
                    sample_count=sample_count,
                    normal_interval=self.cabin_interval_frames,
                    promoted_interval=self.cabin_promotion_interval_frames,
                    new_track_boost_frames=new_track_boost_frames,
                )
                if run_cabin:
                    cabin_boxes_pre, cabin_supporting_pre = self._detect_cabin_supporting_objects(
                        track_id=track_id,
                        frame=source_frame,
                        vehicle_bbox=source_vehicle_bbox,
                        face_anchor_bbox=source_face_anchor_bbox,
                        driver_roi_bbox=source_driver_roi_bbox,
                        phone_search_roi=phone_search_roi,
                        mouth_roi=smoking_search_roi,
                        phone_boxes=phone_boxes_pre,
                        cigarette_boxes=smoking_boxes_effective_pre,
                        seen_label_keys=seen_cabin_label_keys,
                    )
                    # Pending streaks are based on raw filtered presence, not
                    # only labels that have already crossed the stability gate.
                    self._clear_absent_cabin_streaks(track_id, seen_cabin_label_keys)
                    if cabin_boxes_pre:
                        self.cabin_cache[track_id] = self._make_cabin_cache(
                            cabin_boxes_pre,
                            source_vehicle_bbox,
                            expires_at_ms=frame_timestamp_ms + cabin_cache_ttl_ms,
                        )
                    elif self.cabin_cache.get(track_id) is not None and self.cabin_cache[track_id].expires_at_ms < frame_timestamp_ms:
                        self.cabin_cache.pop(track_id, None)
                else:
                    cached_cabin = self.cabin_cache.get(track_id)
                    if cached_cabin is not None and cached_cabin.expires_at_ms >= frame_timestamp_ms:
                        cabin_boxes_pre, cabin_supporting_pre = self._project_cabin_cache(
                            cached_cabin,
                            source_vehicle_bbox,
                        )
                    else:
                        if cached_cabin is not None:
                            self.cabin_cache.pop(track_id, None)
                        cabin_boxes_pre = []
                        cabin_supporting_pre = []

                helmet_label_pre: str | None = None
                helmet_boxes_pre: list[ObjectDetectionResult] = []
                helmet_supporting_pre: list[SupportingObjectRecord] = []
                helmet_conf_pre = 0.0
                if self.helmet_enabled and self._is_helmet_vehicle(track):
                    if source_vehicle_bbox is not None:
                        run_helmet = self._should_run_support_signal(
                            track_id=track_id,
                            sample_count=sample_count,
                            normal_interval=self.helmet_run_interval_frames,
                            promoted_interval=self.helmet_run_interval_frames,
                            new_track_boost_frames=new_track_boost_frames,
                        )
                        if run_helmet:
                            helmet_detections = self._predict_helmet(source_frame, source_vehicle_bbox)
                            if helmet_detections:
                                self.helmet_cache[track_id] = helmet_detections
                            else:
                                self.helmet_cache.pop(track_id, None)
                            (
                                helmet_label_pre,
                                helmet_boxes_pre,
                                helmet_supporting_pre,
                                helmet_conf_pre,
                            ) = self._update_helmet_evidence(track_id, helmet_detections, update_history=True)
                        else:
                            cached_helmet = self.helmet_cache.get(track_id, [])
                            (
                                helmet_label_pre,
                                helmet_boxes_pre,
                                helmet_supporting_pre,
                                helmet_conf_pre,
                            ) = self._update_helmet_evidence(track_id, cached_helmet, update_history=False)
                    else:
                        helmet_label_pre = "helmet:unknown"
                analyses.append(
                    {
                        "track": track,
                        "driver_roi_bbox": source_driver_roi_bbox,
                        "face_anchor_bbox": source_face_anchor_bbox,
                        "face_anchor_conf": face_anchor_conf,
                        "face_orientation_label": face_orientation_label,
                        "face_orientation_result": face_orientation_result,
                        "fatigue_metrics": fatigue_metrics,
                        "kinematic_metrics": kinematic_metrics,
                        "driver_anchor_tags": driver_anchor_tags,
                        "behavior_result_pre": behavior_result_pre,
                        "phone_boxes_pre": phone_boxes_pre,
                        "phone_supporting_pre": phone_supporting_pre,
                        "phone_conf_pre": phone_conf_pre,
                        "smoking_boxes_pre": smoking_boxes_effective_pre,
                        "smoking_supporting_pre": smoking_supporting_pre,
                        "smoking_strong_pre": strong_smoking_pre,
                        "strong_phone_pose": strong_phone_pose,
                        "strong_smoking_pose": strong_smoking_pose,
                        "pose_kps": pose_draw_kps,
                        "pose_mouth_roi": pose_draw_mouth_roi,
                        "cabin_boxes_pre": cabin_boxes_pre,
                        "cabin_supporting_pre": cabin_supporting_pre,
                        "helmet_label_pre": helmet_label_pre,
                        "helmet_boxes_pre": helmet_boxes_pre,
                        "helmet_supporting_pre": helmet_supporting_pre,
                        "helmet_conf_pre": helmet_conf_pre,
                        "driver_action_labels_pre": driver_action_labels_pre,
                        "water_drinking_active_pre": water_drinking_active_pre,
                        "semantic_action_result_pre": semantic_action_result_pre,
                        "driver_yawn_label_pre": driver_yawn_label_pre,
                        "smoking_search_roi": smoking_search_roi,
                        "source_vehicle_bbox": source_vehicle_bbox,
                        "vehicle_type_result": vehicle_type_result,
                        "plate_bbox_pre": plate_bbox_pre,
                        "plate_conf_pre": plate_conf_pre,
                        "ocr_pre": ocr_pre,
                        "decision": decision,
                    }
                )

            stale_cabin_keys = [
                key for key in self.cabin_label_streaks
                if key[0] not in analyzed_track_ids
            ]
            for stale_key in stale_cabin_keys:
                self.cabin_label_streaks.pop(stale_key, None)

            qod_target = None
            triggered_analyses = [analysis for analysis in analyses if analysis["decision"].triggered]
            if triggered_analyses:
                qod_target = min(
                    triggered_analyses,
                    key=lambda analysis: self._qod_priority(
                        str(analysis["decision"].reason),
                        str(analysis["behavior_result_pre"].label),
                        float(analysis["behavior_result_pre"].confidence),
                    ),
                )
                qod_track_id = str(qod_target["track"].track_id)
                self.support_promotion_until[qod_track_id] = max(
                    self.support_promotion_until.get(qod_track_id, 0),
                    self.track_sample_counts.get(qod_track_id, 0) + support_promotion_frames,
                )
                if str(qod_target["decision"].reason) in PLATE_QOD_REASONS:
                    self._plate_state(qod_track_id).locked = False

            frame_events: dict[str, EventRecord] = {}
            driver_roi_by_track: dict[str, BoundingBox] = {}
            face_anchor_by_track: dict[str, BoundingBox] = {}
            face_anchor_conf_by_track: dict[str, float] = {}
            face_orientation_by_track: dict[str, tuple[str, FaceOrientationResult]] = {}
            fatigue_by_track: dict[str, FatigueFrameMetrics] = {}
            kinematics_by_track: dict[str, KinematicMetrics] = {}
            plate_conf_by_track: dict[str, float] = {}
            supporting_objects_by_track: dict[str, list[ObjectDetectionResult]] = {}
            explanation_tags_by_track: dict[str, list[str]] = {}
            pose_overlay_by_track: dict[str, dict] = {}
            for analysis in analyses:
                track = analysis["track"]
                source_vehicle_bbox = analysis["source_vehicle_bbox"]
                driver_roi_bbox = analysis["driver_roi_bbox"]
                face_anchor_bbox = analysis["face_anchor_bbox"]
                face_anchor_conf = analysis["face_anchor_conf"]
                face_orientation_label = analysis["face_orientation_label"]
                face_orientation_result = analysis["face_orientation_result"]
                fatigue_metrics = analysis["fatigue_metrics"]
                kinematic_metrics = analysis["kinematic_metrics"]
                behavior_post = analysis["behavior_result_pre"]
                phone_boxes_post = analysis["phone_boxes_pre"]
                phone_supporting_post = analysis["phone_supporting_pre"]
                phone_conf_post = analysis["phone_conf_pre"]
                smoking_boxes_post = analysis["smoking_boxes_pre"]
                smoking_supporting_post = analysis["smoking_supporting_pre"]
                cabin_boxes_post = analysis["cabin_boxes_pre"]
                cabin_supporting_post = analysis["cabin_supporting_pre"]
                helmet_label_post = analysis["helmet_label_pre"]
                helmet_boxes_post = analysis["helmet_boxes_pre"]
                helmet_supporting_post = analysis["helmet_supporting_pre"]
                helmet_conf_post = analysis["helmet_conf_pre"]
                ocr_post = analysis["ocr_pre"]
                final_plate_bbox = analysis["plate_bbox_pre"]
                final_plate_conf = analysis["plate_conf_pre"]
                decision = analysis["decision"]
                qod_state = "requested" if decision.triggered else "off"
                qod_requested_at_ms = None
                if qod_target is analysis:
                    qod_state = "active"
                    qod_requested_at_ms = frame_timestamp_ms
                    high_frame = source_frame
                    high_vehicle_bbox = source_vehicle_bbox
                    high_driver_roi_bbox = source_driver_roi_bbox
                    if high_vehicle_bbox is not None and str(decision.reason) in PLATE_QOD_REASONS:
                        plate_detection_post = self.plate_detector.predict_vehicle(high_frame, high_vehicle_bbox)
                        high_plate_bbox = plate_detection_post.bbox if plate_detection_post is not None else None
                        final_plate_conf = plate_detection_post.confidence if plate_detection_post is not None else final_plate_conf
                        final_plate_bbox = high_plate_bbox
                        ocr_frame_post = self.ocr_model.predict_plate(high_frame, high_plate_bbox)
                        ocr_post = OCRResult(
                            text=ocr_frame_post.text,
                            confidence=ocr_frame_post.confidence,
                            bbox=final_plate_bbox,
                        )
                    if high_driver_roi_bbox is not None:
                        high_phone_search_roi = self._phone_search_roi(high_driver_roi_bbox, high_vehicle_bbox, high_frame.shape)
                        phone_boxes_high = self.phone_detector.predict_roi(high_frame, high_phone_search_roi) if high_phone_search_roi is not None else []
                        if bool(analysis["water_drinking_active_pre"]):
                            phone_boxes_high = []
                        phone_boxes_post = list(phone_boxes_high)
                        strong_phone, phone_supporting_post, phone_conf_post = self._update_phone_evidence(track.track_id, phone_boxes_post)
                        if analysis["strong_phone_pose"]:
                            strong_phone = True
                            phone_conf_post = max(phone_conf_post, self.phone_confidence_threshold)
                        smoking_boxes_high = self.smoking_detector.predict_roi(
                            high_frame,
                            analysis["smoking_search_roi"],
                        )
                        smoking_boxes_post = list(smoking_boxes_high) if bool(analysis["smoking_strong_pre"]) else []
                        smoking_supporting_post = [
                            SupportingObjectRecord(label=box.label, confidence=box.confidence, bbox=box.bbox)
                            for box in smoking_boxes_post
                        ]
                        semantic_action_result_post = analysis["semantic_action_result_pre"]
                        if self.semantic_action_verifier is not None and (
                            strong_phone
                            or bool(smoking_boxes_post)
                            or bool(analysis["strong_smoking_pose"])
                        ):
                            semantic_action_result_post = self._predict_semantic_action(
                                high_frame,
                                high_driver_roi_bbox,
                            )
                        if not self._semantic_action_confirmed(semantic_action_result_post, "phone_call"):
                            strong_phone = False
                            phone_supporting_post = []
                            phone_conf_post = 0.0
                        smoking_detected_post = bool(smoking_boxes_post) or bool(analysis["strong_smoking_pose"])
                        if not self._semantic_action_confirmed(semantic_action_result_post, "smoking"):
                            smoking_detected_post = False
                            smoking_boxes_post = []
                            smoking_supporting_post = []
                        behavior_post = self._final_behavior(
                            strong_phone=strong_phone,
                            phone_conf=phone_conf_post,
                            smoking_detected=smoking_detected_post,
                            smoking_conf=max((box.confidence for box in smoking_boxes_post), default=0.0),
                        )

                attention_off_center = self._update_attention_off_center(
                    track.track_id,
                    face_orientation_label,
                    frame_timestamp_ms,
                )
                if attention_off_center and not self._attention_vehicle_scale_ok(source_vehicle_bbox, source_frame.shape):
                    self._attention_since.pop(track.track_id, None)
                    attention_off_center = False
                driver_action_pairs = list(analysis["driver_action_labels_pre"])
                looking_back_pair = self._update_looking_back_from_face_orientation(
                    track.track_id,
                    face_orientation_label,
                    face_orientation_result,
                    frame_timestamp_ms,
                    vehicle_bbox=source_vehicle_bbox,
                    frame_shape=source_frame.shape,
                )
                if any(label == "water_drinking" for label, _confidence in driver_action_pairs):
                    looking_back_pair = None
                if looking_back_pair is not None and not any(
                    label == looking_back_pair[0] for label, _confidence in driver_action_pairs
                ):
                    driver_action_pairs.append(looking_back_pair)
                driver_action_labels = [str(label) for label, _confidence in driver_action_pairs]
                driver_yawn_pair = analysis["driver_yawn_label_pre"]
                driver_yawn_label = str(driver_yawn_pair[0]) if driver_yawn_pair is not None else None
                derived_confidences = {
                    str(label): float(confidence)
                    for label, confidence in driver_action_pairs
                }
                if driver_yawn_pair is not None:
                    derived_confidences[str(driver_yawn_pair[0])] = float(driver_yawn_pair[1])
                # Secondary smoking (surfaced ALONGSIDE a different primary
                # behavior such as phone_call) is taken ONLY from the high-
                # precision pose mouth-ROI path. The main cigarette object
                # detector, when it fires on a phone-primary frame, is almost
                # always a hand-at-face false positive (its confidence range
                # overlaps real smoking and it cannot self-distinguish), so it
                # must not augment a phone frame. The main detector still drives
                # the PRIMARY smoking label when smoking stands alone.
                also_smoking = bool(analysis["strong_smoking_pose"])
                weaving_bbox = source_vehicle_bbox if source_vehicle_bbox is not None else track.bbox
                weaving_result = self.motion_weaving_state.update(
                    track_id=track.track_id,
                    timestamp_ms=frame_timestamp_ms,
                    vehicle_bbox=weaving_bbox,
                    frame_width=source_frame.shape[1],
                    kinematic_metrics=kinematic_metrics,
                )
                explanation_tags = self._build_explanation_tags(
                    behavior_post.label,
                    decision.reason if decision.triggered else "none",
                    list(analysis["driver_anchor_tags"]),
                    face_orientation_label,
                    attention_off_center,
                    fatigue_metrics,
                    kinematic_metrics,
                    any(box.confidence >= self.phone_confidence_threshold for box in phone_boxes_post),
                    any(box.label == "cigarette" for box in smoking_boxes_post),
                    bool(selection.inactive_tracks),
                    weaving_result=weaving_result,
                    helmet_label=helmet_label_post,
                    helmet_confidence=helmet_conf_post,
                    weather_label=weather_label,
                    weather_confidence=weather_confidence,
                    driver_action_labels=driver_action_labels,
                )
                if face_orientation_result is not None:
                    explanation_tags.extend(
                        [
                            f"face_yaw_deg:{float(face_orientation_result.yaw):.1f}",
                            f"face_pitch_deg:{float(face_orientation_result.pitch):.1f}",
                        ]
                    )
                derived_labels = self._build_derived_labels(
                    behavior_label=behavior_post.label,
                    face_orientation_label=face_orientation_label,
                    attention_off_center=attention_off_center,
                    fatigue_metrics=fatigue_metrics,
                    kinematic_metrics=kinematic_metrics,
                    supporting_objects=(
                        list(phone_boxes_post)
                        + list(smoking_boxes_post)
                        + list(cabin_boxes_post)
                        + list(helmet_boxes_post)
                    ),
                    also_smoking=also_smoking,
                    weaving_result=weaving_result,
                    helmet_label=helmet_label_post,
                    weather_label=weather_label,
                    driver_action_labels=driver_action_labels,
                    driver_yawn_label=driver_yawn_label,
                )
                if behavior_post.label in {"phone_call", "smoking"}:
                    self._mark_recent_object_behavior(track.track_id, frame_timestamp_ms)
                derived_labels = self._apply_recent_object_behavior_suppression(
                    track.track_id,
                    derived_labels,
                    frame_timestamp_ms,
                )
                derived_labels = self._apply_dangerous_duration_filter(
                    track.track_id,
                    derived_labels,
                    frame_timestamp_ms,
                )
                vehicle_type_result = analysis["vehicle_type_result"]
                vehicle_color, vehicle_color_conf = self._vehicle_color_for_track(
                    track=track,
                    frame=source_frame,
                    vehicle_bbox=source_vehicle_bbox,
                )
                event = EventRecord(
                    event_id=str(uuid.uuid4()),
                    video_or_stream_id=input_path.name,
                    ts_ms=frame_timestamp_ms,
                    track_id=track.track_id,
                    analysis_scope="detailed",
                    vehicle_bbox=source_vehicle_bbox if source_vehicle_bbox is not None else track.bbox,
                    vehicle_label=track.vehicle_label,
                    vehicle_conf=track.vehicle_conf,
                    vehicle_type=(
                        vehicle_type_result.vehicle_type
                        if vehicle_type_result is not None and vehicle_type_result.vehicle_type is not None
                        else track.vehicle_label
                    ),
                    vehicle_type_label=vehicle_type_result.display_label if vehicle_type_result is not None else None,
                    vehicle_type_conf=vehicle_type_result.confidence if vehicle_type_result is not None else None,
                    vehicle_type_model=vehicle_type_result.model_name if vehicle_type_result is not None else None,
                    vehicle_color=vehicle_color,
                    vehicle_color_conf=vehicle_color_conf,
                    plate_bbox=final_plate_bbox,
                    plate_text=ocr_post.text,
                    ocr_conf=ocr_post.confidence,
                    behavior_label=behavior_post.label,
                    behavior_conf=behavior_post.confidence,
                    qod_state=qod_state,
                    qod_trigger_reason=decision.reason if decision.triggered else "none",
                    derived_labels=derived_labels,
                    derived_confidences=derived_confidences,
                    frame_hash=frame_hash,
                    model_version=self.model_version,
                )
                events.append(event)
                evidence_record = EvidenceRecord(
                    event_id=event.event_id,
                    track_id=track.track_id,
                    timestamp_ms=event.ts_ms,
                    analysis_scope="detailed",
                    frame_hash=event.frame_hash,
                    model_version=self.model_version,
                    driver_roi_bbox=driver_roi_bbox,
                    plate_conf_pre_qod=analysis["plate_conf_pre"],
                    ocr_text_pre_qod=analysis["ocr_pre"].text,
                    ocr_conf_pre_qod=analysis["ocr_pre"].confidence,
                    behavior_label_pre_qod=analysis["behavior_result_pre"].label,
                    behavior_conf_pre_qod=analysis["behavior_result_pre"].confidence,
                    supporting_objects_pre_qod=(
                        list(analysis["phone_supporting_pre"])
                        + list(analysis["smoking_supporting_pre"])
                        + list(analysis["cabin_supporting_pre"])
                        + list(analysis["helmet_supporting_pre"])
                    ),
                    qod_trigger_reason=decision.reason,
                    qod_requested_at_ms=qod_requested_at_ms,
                    ocr_text_post_qod=ocr_post.text,
                    ocr_conf_post_qod=ocr_post.confidence,
                    behavior_label_post_qod=behavior_post.label,
                    behavior_conf_post_qod=behavior_post.confidence,
                    supporting_objects_post_qod=(
                        phone_supporting_post
                        + smoking_supporting_post
                        + cabin_supporting_post
                        + helmet_supporting_post
                    ),
                    derived_labels=derived_labels,
                    explanation_tags=explanation_tags,
                )
                evidence_records.append(evidence_record)
                if event_callback is not None:
                    event_callback(
                        event,
                        evidence_record,
                        {
                            "frame_index": frame_index,
                            "speed_valid": kinematic_metrics.speed_valid,
                            "speed_status": kinematic_metrics.speed_status,
                            "speed_kmh": kinematic_metrics.speed_kmh,
                            "heading_deg": kinematic_metrics.heading_deg,
                            "calibration_confidence": kinematic_metrics.calibration_confidence,
                            "vehicle_label": track.vehicle_label,
                            "vehicle_type": event.vehicle_type,
                            "vehicle_type_label": event.vehicle_type_label,
                            "vehicle_type_conf": event.vehicle_type_conf,
                            "vehicle_type_model": event.vehicle_type_model,
                            "vehicle_color": event.vehicle_color,
                            "vehicle_color_conf": event.vehicle_color_conf,
                            "weather_label": weather_label,
                            "weather_confidence": weather_confidence,
                            "analysis_scope": "detailed",
                        },
                    )
                frame_events[track.track_id] = event
                if driver_roi_bbox is not None:
                    driver_roi_by_track[track.track_id] = driver_roi_bbox
                if face_anchor_bbox is not None:
                    face_anchor_by_track[track.track_id] = face_anchor_bbox
                if face_anchor_conf is not None:
                    face_anchor_conf_by_track[track.track_id] = float(face_anchor_conf)
                if face_orientation_label is not None and face_orientation_result is not None:
                    face_orientation_by_track[track.track_id] = (face_orientation_label, face_orientation_result)
                if fatigue_metrics is not None and fatigue_metrics.face_present:
                    fatigue_by_track[track.track_id] = fatigue_metrics
                if kinematic_metrics is not None:
                    kinematics_by_track[track.track_id] = kinematic_metrics
                if final_plate_conf is not None:
                    plate_conf_by_track[track.track_id] = float(final_plate_conf)
                combined_supporting = (
                    list(phone_boxes_post)
                    + list(smoking_boxes_post)
                    + list(cabin_boxes_post)
                    + list(helmet_boxes_post)
                )
                if combined_supporting:
                    supporting_objects_by_track[track.track_id] = combined_supporting
                explanation_tags_by_track[track.track_id] = explanation_tags
                pose_kps = analysis["pose_kps"]
                if pose_kps is not None and (analysis["strong_phone_pose"] or analysis["strong_smoking_pose"]):
                    pose_overlay_by_track[track.track_id] = {
                        "kps": pose_kps,
                        "phone": bool(analysis["strong_phone_pose"]),
                        "smoking": bool(analysis["strong_smoking_pose"]),
                        "mouth_roi": analysis["pose_mouth_roi"],
                    }

            for track in selection.visible_tracks:
                if track.track_id in frame_events:
                    continue
                source_vehicle_bbox = self._scale_bbox(track.bbox, low_frame, source_frame) or track.bbox
                self.track_sample_counts[track.track_id] = self.track_sample_counts.get(track.track_id, 0) + 1
                vehicle_type_result = self._vehicle_type_for_track(
                    track=track,
                    frame=source_frame,
                    vehicle_bbox=source_vehicle_bbox,
                    sample_count=self.track_sample_counts[track.track_id],
                )
                vehicle_color, vehicle_color_conf = self._vehicle_color_for_track(
                    track=track,
                    frame=source_frame,
                    vehicle_bbox=source_vehicle_bbox,
                )
                event, evidence_record = self._build_vehicle_only_records(
                    input_name=input_path.name,
                    timestamp_ms=frame_timestamp_ms,
                    track=track,
                    vehicle_bbox=source_vehicle_bbox,
                    frame_hash=frame_hash,
                    vehicle_type_result=vehicle_type_result,
                    vehicle_color=vehicle_color,
                    vehicle_color_conf=vehicle_color_conf,
                    weather_label=weather_label,
                    weather_confidence=weather_confidence,
                )
                events.append(event)
                evidence_records.append(evidence_record)
                frame_events[track.track_id] = event
                explanation_tags_by_track[track.track_id] = list(evidence_record.explanation_tags)
                if event_callback is not None:
                    event_callback(
                        event,
                        evidence_record,
                        {
                            "frame_index": frame_index,
                            "speed_valid": False,
                            "speed_status": "not_analyzed",
                            "speed_kmh": None,
                            "heading_deg": None,
                            "calibration_confidence": None,
                            "vehicle_label": track.vehicle_label,
                            "vehicle_type": event.vehicle_type,
                            "vehicle_type_label": event.vehicle_type_label,
                            "vehicle_type_conf": event.vehicle_type_conf,
                            "vehicle_type_model": event.vehicle_type_model,
                            "vehicle_color": event.vehicle_color,
                            "vehicle_color_conf": event.vehicle_color_conf,
                            "weather_label": weather_label,
                            "weather_confidence": weather_confidence,
                            "analysis_scope": "vehicle_only",
                        },
                    )

            if collect_annotations:
                self.annotated_frames.append(
                    self._draw_annotation(
                        source_frame,
                        visible_tracks=[self._scale_track(track, low_frame, source_frame) for track in selection.visible_tracks],
                        frame_events=frame_events,
                        driver_roi_by_track=driver_roi_by_track,
                        face_anchor_by_track=face_anchor_by_track,
                        face_anchor_conf_by_track=face_anchor_conf_by_track,
                        face_orientation_by_track=face_orientation_by_track,
                        fatigue_by_track=fatigue_by_track,
                        kinematics_by_track=kinematics_by_track,
                        plate_conf_by_track=plate_conf_by_track,
                        supporting_objects_by_track=supporting_objects_by_track,
                        explanation_tags_by_track=explanation_tags_by_track,
                        pose_overlay_by_track=pose_overlay_by_track,
                    )
                )
        capture.release()
        self._poll_async_scene_calibration()
        return events, evidence_records


def write_annotated_video(output_path: Path, frames: list[np.ndarray], fps: float = 10.0, max_long_side: int = 1920) -> None:
    if not frames:
        return
    output_path.parent.mkdir(parents=True, exist_ok=True)
    height, width = frames[0].shape[:2]
    # Downscale the evidence video to ~1080p class so files are ~4x smaller and
    # encoding is faster; the overlay was drawn resolution-proportionally so it
    # stays legible. Detection is unaffected (this is output-only).
    scale = min(1.0, max_long_side / max(height, width))
    out_w = int(round(width * scale))
    out_h = int(round(height * scale))
    out_w -= out_w % 2  # even dims for the codec
    out_h -= out_h % 2
    resize_out = (out_w, out_h) != (width, height)
    writer = cv2.VideoWriter(str(output_path), cv2.VideoWriter_fourcc(*"mp4v"), float(fps), (out_w, out_h))
    for frame in frames:
        if resize_out:
            frame = cv2.resize(frame, (out_w, out_h), interpolation=cv2.INTER_AREA)
        writer.write(frame)
    writer.release()


def run_offline_pipeline(
    input_path: Path,
    config_path: Path,
    output_dir: Path,
    *,
    event_callback: Callable[[EventRecord, EvidenceRecord, dict[str, object]], None] | None = None,
    collect_annotations: bool = True,
    write_annotated: bool = True,
    model_cache: RuntimeModelCache | None = None,
    calibration_mode: Literal["blocking", "none", "async"] = "blocking",
) -> None:
    owns_runtime_cache = model_cache is None
    runtime_cache = model_cache or RuntimeModelCache(project_root=Path.cwd(), config_path=config_path)
    bundle = runtime_cache.get_bundle(config_path)
    config = bundle.config

    vehicle_config = config["vehicle_detector"]
    vehicle_color_config = config.get("vehicle_color_classifier") or {}
    driver_anchor_config = config["driver_anchor"]
    face_orientation_config = config["face_orientation"]
    fatigue_config = config["fatigue"]
    driver_action_config = config.get("driver_action_classifier") or {}
    semantic_action_config = config.get("semantic_action_verifier") or {}
    scene_geometry_config = config["scene_geometry"]
    kinematics_config = config["kinematics"]
    road_plane_speed_config = kinematics_config.get("road_plane_track", {})
    supporting_schedule_config = config["supporting_schedule"]
    plate_schedule_config = config["plate_schedule"]
    phone_config = config["phone_detector"]
    smoking_config = config["smoking_detector"]
    cabin_object_config = config["cabin_object_detector"]
    vehicle_type_config = config.get("vehicle_type_classifier") or {}
    weather_config = config.get("weather_classifier") or {}
    ocr_config = config["ocr_consensus"]
    tracker_config = config["tracker"]
    debug_config = config["debug"]
    if calibration_mode == "blocking":
        scene_calibration = runtime_cache.get_scene_calibration(input_path, bundle)
    elif calibration_mode in {"none", "async"}:
        scene_calibration = _empty_scene_calibration()
    else:
        msg = f"Unknown calibration_mode: {calibration_mode}"
        raise ValueError(msg)
    pipeline = OfflinePipeline(
        vehicle_detector=bundle.vehicle_detector,
        plate_detector=bundle.plate_detector,
        face_anchor_model=bundle.face_anchor_model,
        phone_detector=bundle.phone_detector,
        smoking_detector=bundle.smoking_detector,
        cabin_object_detector=bundle.cabin_object_detector,
        vehicle_color_classifier=bundle.vehicle_color_classifier,
        face_orientation_model=bundle.face_orientation_model,
        fatigue_model=bundle.fatigue_model,
        driver_action_classifier=bundle.driver_action_classifier,
        semantic_action_verifier=bundle.semantic_action_verifier,
        cabin_coco_detector=bundle.cabin_coco_detector,
        pose_estimator=bundle.pose_estimator,
        pose_phone_settings=(config.get("pose_estimator") or {}).get("phone_call"),
        pose_cig_detector=bundle.pose_cig_detector,
        pose_smoking_settings=(config.get("pose_estimator") or {}).get("smoking"),
        helmet_detector=bundle.helmet_detector,
        weather_classifier=bundle.weather_classifier,
        ocr_model=bundle.ocr_model,
        qod_scorer=bundle.qod_scorer,
        model_version=str(config["version"]),
        vehicle_type_classifier=bundle.vehicle_type_classifier,
        vehicle_type_run_interval_frames=int(vehicle_type_config.get("run_interval_frames", 8)),
        scene_calibration=scene_calibration,
        sample_every_n_frames=int(config["pipeline"]["sample_every_n_frames"]),
        max_analyzed_tracks_per_frame=int(config["pipeline"]["max_analyzed_tracks_per_frame"]),
        ocr_stride=int(config["pipeline"]["ocr_stride"]),
        low_quality_width=int(config["pipeline"]["low_quality"]["width"]),
        low_quality_height=int(config["pipeline"]["low_quality"]["height"]),
        high_quality_width=int(config["pipeline"]["high_quality"]["width"]),
        high_quality_height=int(config["pipeline"]["high_quality"]["height"]),
        draw_driver_roi=bool(debug_config["overlay"]["draw_driver_roi"]),
        draw_debug_inset=bool(debug_config["overlay"]["draw_inset"]),
        debug_enabled=bool(debug_config["enabled"]),
        track_high_thresh=float(tracker_config["track_high_thresh"]),
        track_low_thresh=float(tracker_config["track_low_thresh"]),
        new_track_thresh=float(tracker_config["new_track_thresh"]),
        match_thresh=float(tracker_config["match_thresh"]),
        track_buffer=int(tracker_config["track_buffer"]),
        max_candidates_per_frame=int(tracker_config["max_candidates_per_frame"]),
        min_vehicle_area_ratio=float(tracker_config["min_vehicle_area_ratio"]),
        motion_window_frames=int(tracker_config["motion_window_frames"]),
        activation_displacement_px=float(tracker_config["activation_displacement_px"]),
        activation_velocity_px=float(tracker_config["activation_velocity_px"]),
        stationary_displacement_px=float(tracker_config["stationary_displacement_px"]),
        warmup_hits=int(tracker_config["warmup_hits"]),
        lost_ttl_frames=int(tracker_config["lost_ttl_frames"]),
        active_hold_stationary_frames=int(tracker_config["active_hold_stationary_frames"]),
        tracker_weights={key: float(value) for key, value in tracker_config["weights"].items()},
        anchor_hold_frames=int(driver_anchor_config["hold_frames"]),
        min_vehicle_visible_ratio=float(driver_anchor_config["min_vehicle_visible_ratio"]),
        exit_face_min_confidence=float(driver_anchor_config.get("exit_face_min_confidence", 0.50)),
        face_primary_min_confidence=float(driver_anchor_config["min_confidence"]),
        face_search_top_offset_ratio=float(driver_anchor_config["face_search_top_offset_ratio"]),
        face_search_height_ratio=float(driver_anchor_config["face_search_height_ratio"]),
        face_search_side_margin_ratio=float(driver_anchor_config["face_search_side_margin_ratio"]),
        min_face_area_ratio=float(driver_anchor_config["min_face_area_ratio"]),
        max_face_center_y_ratio=float(driver_anchor_config["max_face_center_y_ratio"]),
        anchor_exit_edge_margin_ratio=float(driver_anchor_config["exit_edge_margin_ratio"]),
        anchor_exit_previous_iou_min=float(driver_anchor_config["exit_previous_iou_min"]),
        min_single_face_right_ratio=float(driver_anchor_config["min_single_face_right_ratio"]),
        previous_face_keep_iou_min=float(driver_anchor_config["previous_face_keep_iou_min"]),
        max_face_jump_x_ratio=float(driver_anchor_config["max_face_jump_x_ratio"]),
        max_face_jump_y_ratio=float(driver_anchor_config["max_face_jump_y_ratio"]),
        face_right_bias_weight=float(driver_anchor_config["selection_weights"]["right_bias"]),
        face_previous_iou_weight=float(driver_anchor_config["selection_weights"]["previous_iou"]),
        face_size_weight=float(driver_anchor_config["selection_weights"]["face_size"]),
        face_upper_weight=float(driver_anchor_config["selection_weights"]["upper_position"]),
        driver_roi_width_multiplier=float(driver_anchor_config["action_zone"]["width_multiplier"]),
        driver_roi_height_multiplier=float(driver_anchor_config["action_zone"]["height_multiplier"]),
        driver_roi_vertical_shift=float(driver_anchor_config["action_zone"]["vertical_shift"]),
        phone_required_hits=int(phone_config["required_hits"]),
        phone_window_frames=int(phone_config["window_frames"]),
        phone_confidence_threshold=float(phone_config["score_threshold"]),
        smoking_required_hits=int(smoking_config.get("required_hits", 1)),
        smoking_window_frames=int(smoking_config.get("window_frames", 1)),
        smoking_roi_hold_frames=int(smoking_config.get("roi_hold_frames", 0)),
        face_orientation_interval_frames=int(supporting_schedule_config["face_orientation_interval_frames"]),
        face_orientation_promotion_interval_frames=int(supporting_schedule_config["face_orientation_promotion_interval_frames"]),
        fatigue_interval_frames=int(supporting_schedule_config["fatigue_interval_frames"]),
        fatigue_promotion_interval_frames=int(supporting_schedule_config["fatigue_promotion_interval_frames"]),
        driver_action_interval_frames=int(driver_action_config.get("run_interval_frames", 3)),
        driver_action_window_frames=int(driver_action_config.get("window_frames", 5)),
        driver_action_required_hits=int(driver_action_config.get("required_hits", 2)),
        driver_yawn_window_frames=int(fatigue_config.get("yawning_window_frames", 5)),
        driver_yawn_required_hits=int(fatigue_config.get("yawning_required_hits", 2)),
        cabin_interval_frames=int(supporting_schedule_config["cabin_interval_frames"]),
        cabin_promotion_interval_frames=int(supporting_schedule_config["cabin_promotion_interval_frames"]),
        support_promotion_seconds=float(supporting_schedule_config["support_promotion_seconds"]),
        new_track_boost_seconds=float(supporting_schedule_config["new_track_boost_seconds"]),
        cabin_cache_ttl_seconds=float(supporting_schedule_config["cabin_cache_ttl_seconds"]),
        cabin_cache_max_vehicle_area_ratio=float(supporting_schedule_config["cabin_cache_max_vehicle_area_ratio"]),
        plate_lock_window_frames=int(plate_schedule_config["lock_window_frames"]),
        plate_lock_min_same_text_count=int(plate_schedule_config["lock_min_same_text_count"]),
        plate_lock_min_avg_confidence=float(plate_schedule_config["lock_min_avg_confidence"]),
        plate_lock_min_bbox_iou=float(plate_schedule_config["lock_min_bbox_iou"]),
        plate_unlock_min_confidence=float(plate_schedule_config["unlock_min_confidence"]),
        locked_plate_interval_frames=int(plate_schedule_config["locked_plate_interval_frames"]),
        locked_ocr_interval_frames=int(plate_schedule_config["locked_ocr_interval_frames"]),
        cabin_disabled_labels={str(label) for label in cabin_object_config.get("disabled_labels", [])},
        cabin_exclusion_iou_threshold=float(cabin_object_config["exclusion_iou_threshold"]),
        cabin_min_stable_frames=int(cabin_object_config.get("min_stable_frames", 1)),
        cabin_label_min_stable_frames={
            str(label): int(frames)
            for label, frames in dict(cabin_object_config.get("label_min_stable_frames", {})).items()
        },
        cabin_max_box_area_ratio=(
            float(cabin_object_config["max_box_area_ratio"])
            if cabin_object_config.get("max_box_area_ratio") is not None
            else None
        ),
        cabin_max_box_width_ratio=(
            float(cabin_object_config["max_box_width_ratio"])
            if cabin_object_config.get("max_box_width_ratio") is not None
            else None
        ),
        cabin_max_box_height_ratio=(
            float(cabin_object_config["max_box_height_ratio"])
            if cabin_object_config.get("max_box_height_ratio") is not None
            else None
        ),
        helmet_score_threshold=float((config.get("helmet_detector") or {}).get("score_threshold", 0.35)),
        helmet_required_hits=int((config.get("helmet_detector") or {}).get("required_hits", 2)),
        helmet_window_frames=int((config.get("helmet_detector") or {}).get("window_frames", 5)),
        helmet_run_interval_frames=int((config.get("helmet_detector") or {}).get("run_interval_frames", 3)),
        helmet_vehicle_class_names={
            str(name).strip().lower()
            for name in (config.get("helmet_detector") or {}).get("vehicle_class_names", ["motorcycle"])
            if str(name).strip()
        },
        weather_score_threshold=float(weather_config.get("score_threshold", 0.60)),
        weather_required_hits=int(weather_config.get("required_hits", 2)),
        weather_window_frames=int(weather_config.get("window_frames", 5)),
        weather_run_interval_frames=int(weather_config.get("run_interval_frames", 12)),
        face_orientation_yaw_front_threshold=float(face_orientation_config["yaw_front_threshold_deg"]),
        face_orientation_yaw_center_bias=float(face_orientation_config.get("yaw_center_bias_deg", 0.0)),
        face_orientation_yaw_right_extra_threshold=float(face_orientation_config.get("yaw_right_extra_threshold_deg", 0.0)),
        face_orientation_smoothing_frames=int(face_orientation_config.get("smoothing_frames", 1)),
        attention_min_duration_s=float(face_orientation_config.get("attention_off_center_min_duration_s", 0.7)),
        attention_min_vehicle_area_ratio=float(face_orientation_config.get("attention_min_vehicle_area_ratio", 0.0)),
        looking_back_min_yaw_deg=float(face_orientation_config.get("looking_back_min_yaw_deg", 70.0)),
        looking_back_min_duration_s=float(face_orientation_config.get("looking_back_min_duration_s", 1.0)),
        fatigue_eye_closed_threshold=float(fatigue_config["eye_closed_threshold"]),
        fatigue_perclos_window_seconds=float(fatigue_config["perclos_window_seconds"]),
        fatigue_yellow_perclos_threshold=float(fatigue_config["yellow_perclos_threshold"]),
        fatigue_red_perclos_threshold=float(fatigue_config["red_perclos_threshold"]),
        fatigue_yellow_closure_ms=int(fatigue_config["yellow_closure_ms"]),
        fatigue_red_closure_ms=int(fatigue_config["red_closure_ms"]),
        fatigue_min_perclos_samples=int(fatigue_config.get("min_perclos_samples", 1)),
        fatigue_timestamp_offset_ms=int(time.monotonic() * 1000.0),
        fatigue_yawning_mouth_open_threshold=float(fatigue_config.get("yawning_mouth_open_threshold", 0.30)),
        drinking_object_score_threshold=float(cabin_object_config.get("drinking_object_score_threshold", 0.08)),
        drinking_candidate_score_threshold=float(
            semantic_action_config.get("drinking_candidate_score_threshold", 0.015)
        ),
        trajectory_history_frames=int(kinematics_config["trajectory_history_frames"]),
        speed_window_frames=int(kinematics_config["speed_window_frames"]),
        contact_point_window_frames=int(kinematics_config.get("contact_point_window_frames", 3)),
        max_valid_speed_kmh=(
            None
            if kinematics_config.get("max_valid_speed_kmh") is None
            else float(kinematics_config["max_valid_speed_kmh"])
        ),
        road_plane_speed_enabled=bool(road_plane_speed_config.get("enabled", True)),
        road_plane_min_calibration_confidence=float(
            road_plane_speed_config.get("min_calibration_confidence", 0.70)
        ),
        road_plane_min_observations=int(road_plane_speed_config.get("min_observations", 3)),
        road_plane_window_s=float(road_plane_speed_config.get("window_s", 0.9)),
        road_plane_min_duration_s=float(road_plane_speed_config.get("min_duration_s", 0.3)),
        road_plane_min_displacement_m=float(road_plane_speed_config.get("min_displacement_m", 0.25)),
        road_plane_max_segment_ratio=float(road_plane_speed_config.get("max_segment_ratio", 2.5)),
        road_plane_max_speed_kmh=(
            None
            if road_plane_speed_config.get("max_speed_kmh") is None
            else float(road_plane_speed_config["max_speed_kmh"])
        ),
        road_plane_fallback_after_no_plate_ms=float(
            road_plane_speed_config.get("fallback_after_no_plate_ms", 0.0)
        ),
        side_profile_metric_config=kinematics_config.get("side_profile_metric"),
        dangerous_driving_speed_threshold_kmh=float(
            config.get("derived_label_rules", {}).get("dangerous_driving_speed_threshold_kmh", 12.0)
        ),
        dangerous_min_duration_s=float(
            config.get("derived_label_rules", {}).get("dangerous_driving_min_duration_s", 0.7)
        ),
        object_behavior_dangerous_suppression_s=float(
            config.get("derived_label_rules", {}).get(
                "object_behavior_dangerous_suppression_s",
                2.0,
            )
        ),
        aggregate_risk_label=config.get("derived_label_rules", {}).get("aggregate_risk_label", "safety_risk"),
        aggregate_risk_sources=config.get("derived_label_rules", {}).get("aggregate_risk_sources"),
        weaving_config=config.get("derived_label_rules", {}).get("weaving"),
        plate_metric_config=kinematics_config.get("plate_metric"),
        enable_async_scene_calibration=calibration_mode == "async",
        async_scene_calibration_bootstrap_frames=int(
            scene_geometry_config.get(
                "live_calibration_bootstrap_frames",
                scene_geometry_config["calibration_bootstrap_frames"],
            )
        ),
        async_scene_max_calibration_bootstrap_frames=int(scene_geometry_config["calibration_bootstrap_frames"]),
        async_scene_min_calibration_confidence=float(
            scene_geometry_config.get("live_min_calibration_confidence", scene_geometry_config["min_calibration_confidence"])
        ),
        async_scene_max_attempts=int(scene_geometry_config.get("live_max_calibration_attempts", 4)),
        ocr_consensus_window_frames=int(ocr_config["window_frames"]),
    )
    try:
        events, evidence_records = pipeline.process_video(
            input_path,
            event_callback=event_callback,
            collect_annotations=collect_annotations,
        )
    finally:
        if owns_runtime_cache:
            close_model = getattr(bundle.fatigue_model, "close", None)
            if callable(close_model):
                try:
                    close_model()
                except Exception:  # noqa: BLE001 - cleanup must not mask inference failures.
                    pass
    output_dir.mkdir(parents=True, exist_ok=True)
    write_jsonl(output_dir / "events.jsonl", events)
    write_jsonl(output_dir / "evidence.jsonl", evidence_records)
    with (output_dir / "scene_geometry.json").open("w", encoding="utf-8") as handle:
        json.dump(pipeline.scene_calibration.to_dict(), handle, ensure_ascii=False, indent=2)
    with (output_dir / "fatigue_metrics.jsonl").open("w", encoding="utf-8") as handle:
        for row in pipeline.fatigue_metrics:
            handle.write(f"{json.dumps(row, ensure_ascii=False)}\n")
    with (output_dir / "trajectory_metrics.jsonl").open("w", encoding="utf-8") as handle:
        for row in pipeline.trajectory_metrics:
            handle.write(f"{json.dumps(row, ensure_ascii=False)}\n")
    with (output_dir / "speed_metrics.jsonl").open("w", encoding="utf-8") as handle:
        for row in pipeline.speed_metrics:
            handle.write(f"{json.dumps(row, ensure_ascii=False)}\n")
    if getattr(pipeline, "pose_debug_metrics", None):
        with (output_dir / "pose_debug.jsonl").open("w", encoding="utf-8") as handle:
            for row in pipeline.pose_debug_metrics:
                handle.write(f"{json.dumps(row, ensure_ascii=False)}\n")
    if write_annotated:
        write_annotated_video(output_dir / "annotated.mp4", pipeline.annotated_frames, fps=pipeline.annotated_fps)


def run_live_replay_pipeline(
    input_path: Path,
    config_path: Path,
    output_dir: Path,
    *,
    event_callback: Callable[[EventRecord, EvidenceRecord, dict[str, object]], None] | None = None,
    model_cache: RuntimeModelCache | None = None,
    calibration_mode: Literal["async", "none", "blocking"] = "async",
) -> None:
    run_offline_pipeline(
        input_path=input_path,
        config_path=config_path,
        output_dir=output_dir,
        event_callback=event_callback,
        collect_annotations=False,
        write_annotated=False,
        model_cache=model_cache,
        calibration_mode=calibration_mode,
    )
