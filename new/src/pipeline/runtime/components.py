"""Model wrappers for canonical local runtime."""

from __future__ import annotations

import argparse
import csv
import re
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from pipeline.env import create_onnxruntime_session
from pipeline.exceptions import DependencyMissingError, ModelArtifactError
from pipeline.schemas import BoundingBox


@dataclass(slots=True)
class DetectionResult:
    vehicle_bbox: BoundingBox
    vehicle_conf: float
    vehicle_label: str | None = None
    plate_bbox: BoundingBox | None = None
    plate_conf: float | None = None


@dataclass(slots=True)
class OCRResult:
    text: str | None
    confidence: float | None
    bbox: BoundingBox | None = None


@dataclass(slots=True)
class BehaviorResult:
    label: str
    confidence: float


@dataclass(slots=True)
class ObjectDetectionResult:
    label: str
    confidence: float
    bbox: BoundingBox


@dataclass(slots=True)
class VehicleBodyTypeResult:
    vehicle_type: str | None
    confidence: float | None
    display_label: str | None
    model_name: str | None


@dataclass(slots=True)
class WeatherClassificationResult:
    label: str
    confidence: float
    scores: dict[str, float]


@dataclass(slots=True)
class DriverActionClassificationResult:
    label: str
    confidence: float
    scores: dict[str, float]


@dataclass(slots=True)
class FaceAnchorResult:
    bbox: BoundingBox
    confidence: float


@dataclass(slots=True)
class FaceOrientationResult:
    pitch: float
    yaw: float
    roll: float


@dataclass(slots=True)
class FaceFatigueResult:
    face_present: bool
    eye_closed_left: float
    eye_closed_right: float
    eye_closed_mean: float
    mouth_open_score: float = 0.0


@dataclass(slots=True)
class RoadGeometryResult:
    lane_mask: np.ndarray
    drivable_mask: np.ndarray
    working_frame: np.ndarray


@dataclass(slots=True)
class PosePerson:
    """A detected person's COCO-17 keypoints in absolute frame coordinates.

    keypoints is an (17, 3) array of (x, y, confidence). COCO order:
    0 nose, 1/2 eyes, 3/4 ears, 5/6 shoulders, 7/8 elbows, 9/10 wrists,
    11/12 hips, 13/14 knees, 15/16 ankles.
    """

    keypoints: np.ndarray
    box: BoundingBox
    confidence: float


def _resolve_torch_device():
    try:
        import torch
    except ModuleNotFoundError:
        return None, "cpu"
    if torch.cuda.is_available():
        return torch.device("cuda"), "cuda:0"
    return torch.device("cpu"), "cpu"


def _expand_bbox(bbox: BoundingBox, frame_shape: tuple[int, int, int] | tuple[int, int], expand_ratio: float) -> BoundingBox:
    width = bbox.x_max - bbox.x_min
    height = bbox.y_max - bbox.y_min
    expand_x = int(width * expand_ratio)
    expand_y = int(height * expand_ratio)
    max_width = int(frame_shape[1])
    max_height = int(frame_shape[0])
    return BoundingBox(
        x_min=max(0, bbox.x_min - expand_x),
        y_min=max(0, bbox.y_min - expand_y),
        x_max=min(max_width, bbox.x_max + expand_x),
        y_max=min(max_height, bbox.y_max + expand_y),
    )


def _yolopv2_letterbox(
    frame: np.ndarray,
    new_shape: tuple[int, int] = (640, 640),
    *,
    color: tuple[int, int, int] = (114, 114, 114),
    stride: int = 32,
) -> tuple[np.ndarray, tuple[float, float], tuple[float, float]]:
    shape = frame.shape[:2]
    ratio = min(new_shape[0] / float(shape[0]), new_shape[1] / float(shape[1]))
    new_unpad = (int(round(shape[1] * ratio)), int(round(shape[0] * ratio)))
    dw = (new_shape[1] - new_unpad[0]) % stride
    dh = (new_shape[0] - new_unpad[1]) % stride
    dw /= 2.0
    dh /= 2.0
    if shape[::-1] != new_unpad:
        frame = cv2.resize(frame, new_unpad, interpolation=cv2.INTER_LINEAR)
    top = int(round(dh - 0.1))
    bottom = int(round(dh + 0.1))
    left = int(round(dw - 0.1))
    right = int(round(dw + 0.1))
    bordered = cv2.copyMakeBorder(frame, top, bottom, left, right, cv2.BORDER_CONSTANT, value=color)
    return bordered, (ratio, ratio), (dw, dh)


def _yolopv2_split_for_trace_model(torch_module, pred, anchor_grid):  # noqa: ANN001
    def _make_grid(nx: int, ny: int):
        yv, xv = torch_module.meshgrid(
            torch_module.arange(ny, device=pred[0].device),
            torch_module.arange(nx, device=pred[0].device),
            indexing="ij",
        )
        return torch_module.stack((xv, yv), 2).view((1, 1, ny, nx, 2)).float()

    output = []
    strides = [8, 16, 32]
    for index in range(3):
        batch_size, _channels, ny, nx = pred[index].shape
        pred[index] = pred[index].view(batch_size, 3, 85, ny, nx).permute(0, 1, 3, 4, 2).contiguous()
        y = pred[index].sigmoid()
        grid = _make_grid(nx, ny)
        y[..., 0:2] = (y[..., 0:2] * 2.0 - 0.5 + grid) * strides[index]
        y[..., 2:4] = (y[..., 2:4] * 2.0) ** 2 * anchor_grid[index]
        output.append(y.view(batch_size, -1, 85))
    return torch_module.cat(output, 1)


def _yolopv2_driving_area_mask(torch_module, seg):  # noqa: ANN001
    da_predict = seg[:, :, 12:372, :]
    da_seg_mask = torch_module.nn.functional.interpolate(da_predict, scale_factor=2, mode="bilinear")
    _, da_seg_mask = torch_module.max(da_seg_mask, 1)
    return da_seg_mask.int().squeeze().cpu().numpy().astype(np.uint8)


def _yolopv2_lane_line_mask(torch_module, lane):  # noqa: ANN001
    ll_predict = lane[:, :, 12:372, :]
    ll_seg_mask = torch_module.nn.functional.interpolate(ll_predict, scale_factor=2, mode="bilinear")
    ll_seg_mask = torch_module.round(ll_seg_mask).squeeze(1)
    return ll_seg_mask.int().squeeze().cpu().numpy().astype(np.uint8)


class YoloDetectorModel:
    def __init__(
        self,
        model_path: str | Path,
        score_threshold: float,
        *,
        class_names: set[str] | None = None,
        image_size: int = 1280,
    ) -> None:
        try:
            from ultralytics import YOLO
        except ModuleNotFoundError as exc:
            msg = "ultralytics bagimliligi eksik."
            raise DependencyMissingError(msg) from exc
        _device, device_name = _resolve_torch_device()
        self.device_name = device_name
        self.score_threshold = score_threshold
        self.class_names = {name.lower() for name in class_names} if class_names is not None else None
        self.image_size = image_size
        self.model = YOLO(str(model_path))

    def predict(self, frame) -> list[ObjectDetectionResult]:  # noqa: ANN001
        prediction = self.model.predict(
            source=frame,
            conf=self.score_threshold,
            imgsz=self.image_size,
            device=self.device_name,
            half=self.device_name.startswith("cuda"),
            verbose=False,
        )[0]
        names = prediction.names
        detections: list[ObjectDetectionResult] = []
        if prediction.boxes is None:
            return detections
        for box in prediction.boxes:
            confidence = float(box.conf.item())
            if confidence < self.score_threshold:
                continue
            cls_index = int(box.cls.item())
            label = str(names.get(cls_index, cls_index)).lower()
            if self.class_names is not None and label not in self.class_names:
                continue
            x_min, y_min, x_max, y_max = map(int, box.xyxy[0].tolist())
            if x_max <= x_min or y_max <= y_min:
                continue
            detections.append(
                ObjectDetectionResult(
                    label=label,
                    confidence=confidence,
                    bbox=BoundingBox(x_min=x_min, y_min=y_min, x_max=x_max, y_max=y_max),
                )
            )
        return detections


class YoloFaceDetectorModel:
    def __init__(self, model_path: str | Path, score_threshold: float, *, image_size: int = 960) -> None:
        try:
            from ultralytics import YOLO
        except ModuleNotFoundError as exc:
            msg = "ultralytics bagimliligi eksik."
            raise DependencyMissingError(msg) from exc
        model_asset_path = Path(model_path)
        if not model_asset_path.exists():
            msg = f"YOLO face modeli bulunamadi: {model_asset_path}"
            raise ModelArtifactError(msg)
        _device, device_name = _resolve_torch_device()
        self.device_name = device_name
        self.score_threshold = score_threshold
        self.image_size = image_size
        self.model = YOLO(str(model_asset_path))

    def detect_roi(self, frame, roi_bbox: BoundingBox | None) -> list[FaceAnchorResult]:  # noqa: ANN001
        return self.detect_rois([(frame, roi_bbox)], batch_size=1)[0]

    def detect_rois(
        self,
        items: list[tuple[np.ndarray, BoundingBox | None]],
        *,
        batch_size: int = 8,
    ) -> list[list[FaceAnchorResult]]:
        """Run face inference in bounded batches while preserving frame coordinates."""

        detections: list[list[FaceAnchorResult]] = [[] for _item in items]
        prepared: list[tuple[int, np.ndarray, BoundingBox]] = []
        for index, (frame, roi_bbox) in enumerate(items):
            if roi_bbox is None:
                continue
            crop = frame[roi_bbox.y_min:roi_bbox.y_max, roi_bbox.x_min:roi_bbox.x_max]
            if crop.size == 0:
                continue
            prepared.append((index, crop, roi_bbox))
        chunk_size = max(1, int(batch_size))
        for start in range(0, len(prepared), chunk_size):
            chunk = prepared[start:start + chunk_size]
            predictions = self.model.predict(
                source=[crop for _index, crop, _roi in chunk],
                conf=self.score_threshold,
                imgsz=self.image_size,
                device=self.device_name,
                half=self.device_name.startswith("cuda"),
                batch=len(chunk),
                verbose=False,
            )
            for (item_index, crop, roi_bbox), prediction in zip(chunk, predictions, strict=True):
                detections[item_index] = self._prediction_results(prediction, crop.shape, roi_bbox)
        return detections

    def _prediction_results(
        self,
        prediction,  # noqa: ANN001
        crop_shape: tuple[int, ...],
        roi_bbox: BoundingBox,
    ) -> list[FaceAnchorResult]:
        detections: list[FaceAnchorResult] = []
        if prediction.boxes is None:
            return detections
        crop_height, crop_width = crop_shape[:2]
        for box in prediction.boxes:
            confidence = float(box.conf.item())
            if confidence < self.score_threshold:
                continue
            x_min, y_min, x_max, y_max = map(int, box.xyxy[0].tolist())
            x_min = max(0, x_min)
            y_min = max(0, y_min)
            x_max = min(crop_width, x_max)
            y_max = min(crop_height, y_max)
            if x_max <= x_min or y_max <= y_min:
                continue
            detections.append(
                FaceAnchorResult(
                    bbox=BoundingBox(
                        x_min=roi_bbox.x_min + x_min,
                        y_min=roi_bbox.y_min + y_min,
                        x_max=roi_bbox.x_min + x_max,
                        y_max=roi_bbox.y_min + y_max,
                    ),
                    confidence=confidence,
                )
            )
        return detections


class DetectorModel:
    def __init__(
        self,
        model_path: str | Path,
        score_threshold: float,
        class_names: list[str],
        image_size: int = 1280,
    ) -> None:
        self.model = YoloDetectorModel(
            model_path,
            score_threshold,
            class_names=set(class_names),
            image_size=image_size,
        )

    def predict(self, frame) -> list[DetectionResult]:  # noqa: ANN001
        detections = self.model.predict(frame)
        return [
            DetectionResult(
                vehicle_bbox=detection.bbox,
                vehicle_conf=detection.confidence,
                vehicle_label=detection.label,
            )
            for detection in detections
        ]


class VehicleBodyTypeClassifier:
    DISPLAY_LABELS = {
        "bus": "Bus",
        "car": "Car",
        "convertible": "Convertible",
        "coupe": "Coupe",
        "hatchback": "Hatchback",
        "kamyon": "Kamyon",
        "minivan": "Minivan",
        "minibus": "Minibus",
        "motorcycle": "Motorcycle",
        "panelvan": "Panelvan",
        "pickup": "Pickup",
        "roadster": "Roadster",
        "sedan": "Sedan",
        "suv": "SUV",
        "truck": "Truck",
        "van": "Van",
        "wagon": "Wagon",
    }
    STYLE_KEYWORDS = [
        ("pickup", ("pickup", "crew cab", "regular cab", "extended cab", "quad cab", "supercab", "club cab", "sut")),
        ("minivan", ("minivan",)),
        ("hatchback", ("hatchback",)),
        ("suv", ("suv", "crossover")),
        ("van", ("cargo van", "passenger van", " van")),
        ("wagon", ("wagon",)),
        ("convertible", ("convertible",)),
        ("roadster", ("roadster",)),
        ("coupe", ("coupe",)),
        ("sedan", ("sedan",)),
        ("truck", ("truck", "lorry")),
    ]
    OFFICIAL_TYPE_ALIASES = {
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
        "pick_up": "pickup",
        "pick-up": "pickup",
        "minibus": "minibus",
        "bus": "minibus",
        "minivan": "minibus",
        "panelvan": "panelvan",
        "panel_van": "panelvan",
        "van": "panelvan",
        "cargo_van": "panelvan",
        "kamyon": "kamyon",
        "truck": "kamyon",
        "lorry": "kamyon",
    }

    def __init__(
        self,
        model_id: str,
        *,
        enabled: bool = True,
        classify_vehicle_labels: set[str] | None = None,
        min_confidence: float = 0.05,
        checkpoint_dir: str | Path | None = None,
        body_type_labels_path: str | Path | None = None,
        coarse_truck_fallback_max_confidence: float = 0.0,
    ) -> None:
        self.enabled = bool(enabled)
        self.model_id = model_id
        self.classify_vehicle_labels = classify_vehicle_labels or {"car", "truck"}
        self.min_confidence = float(min_confidence)
        self.checkpoint_dir = Path(checkpoint_dir) if checkpoint_dir is not None else None
        self.coarse_truck_fallback_max_confidence = float(coarse_truck_fallback_max_confidence)
        self.model = None
        self.processor = None
        self.backend: str | None = None
        self.class_labels: dict[int, str] | None = None
        self.body_type_by_class_id = self._load_body_type_labels(body_type_labels_path)
        self.device, _device_name = _resolve_torch_device()

    @classmethod
    def _load_body_type_labels(cls, body_type_labels_path: str | Path | None) -> dict[int, str]:
        if body_type_labels_path is None:
            return {}
        labels_path = Path(body_type_labels_path)
        if not labels_path.exists():
            msg = f"Vehicle body-type label dosyasi bulunamadi: {labels_path}"
            raise ModelArtifactError(msg)
        body_type_by_class_id: dict[int, str] = {}
        with labels_path.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                raw_class_id = row.get("global_class_id", "")
                raw_body_type = row.get("body_type", "")
                if not raw_class_id or not raw_body_type:
                    continue
                body_type = cls._official_body_type(str(raw_body_type).strip().lower())
                if body_type is None:
                    continue
                if body_type not in cls.DISPLAY_LABELS:
                    msg = f"Desteklenmeyen vehicle body type '{raw_body_type}' in {labels_path}"
                    raise ModelArtifactError(msg)
                body_type_by_class_id[int(raw_class_id)] = body_type
        return body_type_by_class_id

    @classmethod
    def fallback(cls, coarse_label: str | None, confidence: float | None = None) -> VehicleBodyTypeResult:
        normalized = cls._normalize_coarse_label(coarse_label)
        vehicle_type = normalized if normalized in {"car", "truck", "bus", "motorcycle"} else None
        return VehicleBodyTypeResult(
            vehicle_type=vehicle_type,
            confidence=confidence if vehicle_type is not None else None,
            display_label=cls.DISPLAY_LABELS.get(vehicle_type) if vehicle_type is not None else None,
            model_name="yolo-coco" if vehicle_type is not None else None,
        )

    @staticmethod
    def _normalize_coarse_label(label: str | None) -> str | None:
        if not label:
            return None
        normalized = str(label).strip().lower().replace(" ", "_")
        aliases = {
            "bike": "motorcycle",
            "motorbike": "motorcycle",
            "lorry": "truck",
        }
        return aliases.get(normalized, normalized)

    @classmethod
    def _body_type_from_label(cls, raw_label: str | None) -> str | None:
        if not raw_label:
            return None
        label = f" {str(raw_label).strip().lower().replace('_', ' ')} "
        for vehicle_type, keywords in cls.STYLE_KEYWORDS:
            if any(keyword in label for keyword in keywords):
                return cls._official_body_type(vehicle_type)
        return None

    @classmethod
    def _official_body_type(cls, value: str | None) -> str | None:
        if not value:
            return None
        normalized = str(value).strip().lower().replace(" ", "_")
        return cls.OFFICIAL_TYPE_ALIASES.get(normalized)

    @classmethod
    def _display_label(cls, vehicle_type: str | None) -> str | None:
        if vehicle_type is None:
            return None
        return cls.DISPLAY_LABELS.get(vehicle_type, vehicle_type.replace("_", " ").title())

    def _label_for_index(self, class_index: int) -> str:
        if self.class_labels is not None:
            return str(self.class_labels.get(int(class_index), ""))
        labels = self.model.config.id2label
        return str(labels.get(class_index) or labels.get(str(class_index), ""))

    def _body_type_for_class_index(self, class_index: int) -> str | None:
        body_type = self.body_type_by_class_id.get(int(class_index))
        if body_type is not None:
            return body_type
        return self._body_type_from_label(self._label_for_index(class_index))

    def _should_use_coarse_truck_fallback(self, coarse_label: str | None, confidence_value: float) -> bool:
        return (
            coarse_label == "truck"
            and self.coarse_truck_fallback_max_confidence > 0.0
            and confidence_value < self.coarse_truck_fallback_max_confidence
        )

    def _body_type_scores(self, scores) -> dict[str, float]:  # noqa: ANN001
        body_type_scores: dict[str, float] = {}
        for class_index, score in enumerate(scores.detach().cpu().tolist()):
            vehicle_type = self._body_type_for_class_index(class_index)
            if vehicle_type is None:
                continue
            body_type_scores[vehicle_type] = body_type_scores.get(vehicle_type, 0.0) + float(score)
        return body_type_scores

    def _load(self) -> None:
        if self.model is not None and self.processor is not None:
            return
        if self.model_id == "Jordo23/vehicle-classifier":
            self._load_jordo23()
            return
        self._load_transformers()

    def _load_transformers(self) -> None:
        try:
            import torch
            from transformers import AutoImageProcessor, AutoModelForImageClassification, ViTImageProcessor
        except ModuleNotFoundError as exc:
            msg = "transformers/torch bagimliligi eksik."
            raise DependencyMissingError(msg) from exc
        try:
            self.processor = AutoImageProcessor.from_pretrained(self.model_id, local_files_only=True)
        except ValueError:
            self.processor = ViTImageProcessor.from_pretrained(self.model_id, local_files_only=True)
        self.model = AutoModelForImageClassification.from_pretrained(self.model_id, local_files_only=True)
        if self.device is not None:
            self.model.to(self.device)
        self.model.eval()
        self._torch = torch
        self.backend = "transformers"

    def _load_jordo23(self) -> None:
        try:
            import torch
            import timm
            from huggingface_hub import snapshot_download
            from torchvision import transforms
        except ModuleNotFoundError as exc:
            msg = "Jordo23 vehicle classifier icin torch/timm/torchvision/huggingface_hub bagimliligi eksik."
            raise DependencyMissingError(msg) from exc
        snapshot_dir = self.checkpoint_dir
        if snapshot_dir is None:
            snapshot_dir = Path(snapshot_download(self.model_id, local_files_only=True))
        if not snapshot_dir.is_dir():
            msg = f"Jordo23 vehicle classifier dizini bulunamadi: {snapshot_dir}"
            raise ModelArtifactError(msg)
        checkpoint_path = snapshot_dir / "vehicle_classifier.pth"
        if not checkpoint_path.exists():
            msg = f"Jordo23 vehicle classifier agirliklari bulunamadi: {checkpoint_path}"
            raise ModelArtifactError(msg)
        checkpoint = torch.load(checkpoint_path, map_location="cpu", weights_only=False)
        state_dict = checkpoint.get("model_state") if isinstance(checkpoint, dict) else checkpoint
        if state_dict is None:
            msg = f"Jordo23 checkpoint beklenen model_state alanini icermiyor: {checkpoint_path}"
            raise ModelArtifactError(msg)
        num_classes = int(checkpoint.get("num_classes", 8949)) if isinstance(checkpoint, dict) else 8949
        architecture = str(checkpoint.get("architecture", "efficientnet_b4")) if isinstance(checkpoint, dict) else "efficientnet_b4"
        self.model = timm.create_model(architecture, pretrained=False, num_classes=num_classes)
        self.model.load_state_dict(state_dict)
        if self.device is not None:
            self.model.to(self.device)
        self.model.eval()
        class_mapping = checkpoint.get("class_mapping") if isinstance(checkpoint, dict) else None
        if class_mapping:
            self.class_labels = {int(index): str(label) for index, label in class_mapping.items()}
        else:
            mapping_path = snapshot_dir / "class_mapping.csv"
            with mapping_path.open(encoding="utf-8", newline="") as handle:
                self.class_labels = {
                    int(row["global_class_id"]): str(row["class_name"])
                    for row in csv.DictReader(handle)
                }
        image_size = 380
        if isinstance(checkpoint, dict):
            image_size = int(((checkpoint.get("config") or {}).get("data") or {}).get("image_size", image_size))
        self.processor = transforms.Compose(
            [
                transforms.Resize((image_size, image_size)),
                transforms.ToTensor(),
                transforms.Normalize(mean=[0.485, 0.456, 0.406], std=[0.229, 0.224, 0.225]),
            ]
        )
        self._torch = torch
        self.backend = "jordo23"

    def predict_vehicle(
        self,
        frame,
        vehicle_bbox: BoundingBox | None,
        *,
        coarse_label: str | None,
        coarse_confidence: float | None = None,
    ) -> VehicleBodyTypeResult:  # noqa: ANN001
        coarse = self._normalize_coarse_label(coarse_label)
        if not self.enabled or coarse not in self.classify_vehicle_labels or vehicle_bbox is None:
            return self.fallback(coarse, coarse_confidence)
        crop = frame[vehicle_bbox.y_min:vehicle_bbox.y_max, vehicle_bbox.x_min:vehicle_bbox.x_max]
        if crop.size == 0:
            return self.fallback(coarse, coarse_confidence)
        self._load()
        rgb_crop = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
        image = Image.fromarray(rgb_crop)
        if self.backend == "jordo23":
            inputs = self.processor(image).unsqueeze(0)
            if self.device is not None:
                inputs = inputs.to(self.device)
            with self._torch.no_grad():
                logits = self.model(inputs)
                scores = self._torch.softmax(logits, dim=-1)[0]
        else:
            inputs = self.processor(images=image, return_tensors="pt")
            if self.device is not None:
                inputs = {key: value.to(self.device) for key, value in inputs.items()}
            with self._torch.no_grad():
                logits = self.model(**inputs).logits
                scores = self._torch.softmax(logits, dim=-1)[0]
        body_type_scores = self._body_type_scores(scores)
        if not body_type_scores:
            return self.fallback(coarse, coarse_confidence)
        vehicle_type, confidence_value = max(body_type_scores.items(), key=lambda item: item[1])
        if self._should_use_coarse_truck_fallback(coarse, confidence_value):
            return self.fallback(coarse, coarse_confidence)
        if confidence_value < self.min_confidence:
            return self.fallback(coarse, coarse_confidence)
        return VehicleBodyTypeResult(
            vehicle_type=vehicle_type,
            confidence=confidence_value,
            display_label=self._display_label(vehicle_type),
            model_name=self.model_id,
        )


class PlateDetectorModel:
    def __init__(
        self,
        model_path: str | Path,
        score_threshold: float,
        *,
        image_size: int = 960,
    ) -> None:
        if not Path(model_path).exists():
            msg = f"Plate detector modeli bulunamadi: {model_path}"
            raise ModelArtifactError(msg)
        self.model = YoloDetectorModel(model_path, score_threshold, class_names=None, image_size=image_size)

    def predict_vehicle(self, frame, vehicle_bbox: BoundingBox) -> ObjectDetectionResult | None:  # noqa: ANN001
        crop = frame[vehicle_bbox.y_min:vehicle_bbox.y_max, vehicle_bbox.x_min:vehicle_bbox.x_max]
        if crop.size == 0:
            return None
        detections = self.model.predict(crop)
        if not detections:
            return None
        crop_height, crop_width = crop.shape[:2]
        best_detection = None
        best_score = -1.0
        for detection in detections:
            bbox = detection.bbox
            width_ratio = (bbox.x_max - bbox.x_min) / max(1.0, float(crop_width))
            height_ratio = (bbox.y_max - bbox.y_min) / max(1.0, float(crop_height))
            aspect_ratio = (bbox.x_max - bbox.x_min) / max(1.0, float(bbox.y_max - bbox.y_min))
            if width_ratio < 0.08 or height_ratio < 0.03:
                continue
            geometry_score = min(1.0, max(0.0, (aspect_ratio - 1.2) / 4.0))
            lower_bias = bbox.y_max / max(1.0, float(crop_height))
            score = detection.confidence + (0.15 * geometry_score) + (0.1 * lower_bias)
            if score > best_score:
                best_score = score
                best_detection = detection
        if best_detection is None:
            return None
        absolute_bbox = BoundingBox(
            x_min=vehicle_bbox.x_min + best_detection.bbox.x_min,
            y_min=vehicle_bbox.y_min + best_detection.bbox.y_min,
            x_max=vehicle_bbox.x_min + best_detection.bbox.x_max,
            y_max=vehicle_bbox.y_min + best_detection.bbox.y_max,
        )
        return ObjectDetectionResult(
            label="license_plate",
            confidence=best_detection.confidence,
            bbox=absolute_bbox,
        )


class PhoneDetectorModel:
    def __init__(
        self,
        model_path: str | Path,
        score_threshold: float,
        *,
        image_size: int = 960,
        class_name: str = "cell phone",
    ) -> None:
        self.model = YoloDetectorModel(
            model_path,
            score_threshold,
            class_names={class_name},
            image_size=image_size,
        )

    def predict_roi(self, frame, roi_bbox: BoundingBox | None) -> list[ObjectDetectionResult]:  # noqa: ANN001
        if roi_bbox is None:
            return []
        crop = frame[roi_bbox.y_min:roi_bbox.y_max, roi_bbox.x_min:roi_bbox.x_max]
        if crop.size == 0:
            return []
        detections = self.model.predict(crop)
        results: list[ObjectDetectionResult] = []
        for detection in detections:
            absolute_bbox = BoundingBox(
                x_min=roi_bbox.x_min + detection.bbox.x_min,
                y_min=roi_bbox.y_min + detection.bbox.y_min,
                x_max=roi_bbox.x_min + detection.bbox.x_max,
                y_max=roi_bbox.y_min + detection.bbox.y_max,
            )
            results.append(
                ObjectDetectionResult(
                    label=detection.label,
                    confidence=detection.confidence,
                    bbox=absolute_bbox,
                )
            )
        return results


class HelmetDetectorModel:
    def __init__(
        self,
        model_path: str | Path,
        score_threshold: float,
        *,
        image_size: int = 640,
        present_class_names: list[str] | tuple[str, ...] | None = None,
        absent_class_names: list[str] | tuple[str, ...] | None = None,
    ) -> None:
        if not Path(model_path).exists():
            msg = f"Helmet detector modeli bulunamadi: {model_path}"
            raise ModelArtifactError(msg)
        self.model = YoloDetectorModel(model_path, score_threshold, class_names=None, image_size=image_size)
        self.present_class_names = {
            self._normalize_class_name(name)
            for name in (present_class_names or ("helmet",))
        }
        self.absent_class_names = {
            self._normalize_class_name(name)
            for name in (absent_class_names or ("no_helmet", "no helmet"))
        }

    @staticmethod
    def _normalize_class_name(name: str) -> str:
        return str(name).strip().lower().replace("-", "_").replace(" ", "_")

    def _canonical_label(self, raw_label: str) -> str | None:
        normalized = self._normalize_class_name(raw_label)
        if normalized in self.present_class_names:
            return "helmet:present"
        if normalized in self.absent_class_names:
            return "helmet:absent"
        return None

    def predict_vehicle(self, frame, vehicle_bbox: BoundingBox | None) -> list[ObjectDetectionResult]:  # noqa: ANN001
        if vehicle_bbox is None:
            return []
        crop = frame[vehicle_bbox.y_min:vehicle_bbox.y_max, vehicle_bbox.x_min:vehicle_bbox.x_max]
        if crop.size == 0:
            return []
        detections = self.model.predict(crop)
        results: list[ObjectDetectionResult] = []
        for detection in detections:
            label = self._canonical_label(detection.label)
            if label is None:
                continue
            absolute_bbox = BoundingBox(
                x_min=vehicle_bbox.x_min + detection.bbox.x_min,
                y_min=vehicle_bbox.y_min + detection.bbox.y_min,
                x_max=vehicle_bbox.x_min + detection.bbox.x_max,
                y_max=vehicle_bbox.y_min + detection.bbox.y_max,
            )
            results.append(
                ObjectDetectionResult(
                    label=label,
                    confidence=detection.confidence,
                    bbox=absolute_bbox,
                )
            )
        return results


class WeatherClassifierModel:
    def __init__(
        self,
        model_path: str | Path,
        score_threshold: float,
        *,
        image_size: int = 224,
        class_names: list[str] | tuple[str, ...] | None = None,
        class_aliases: dict[str, str] | None = None,
    ) -> None:
        try:
            from ultralytics import YOLO
        except ModuleNotFoundError as exc:
            msg = "ultralytics bagimliligi eksik."
            raise DependencyMissingError(msg) from exc
        if not Path(model_path).exists():
            msg = f"Weather classifier modeli bulunamadi: {model_path}"
            raise ModelArtifactError(msg)
        _device, device_name = _resolve_torch_device()
        self.device_name = device_name
        self.score_threshold = float(score_threshold)
        self.image_size = int(image_size)
        self.class_names = {
            self._normalize_class_name(name)
            for name in (class_names or ())
            if str(name).strip()
        }
        self.class_aliases = {
            self._normalize_class_name(source): self._normalize_class_name(target)
            for source, target in (class_aliases or {}).items()
        }
        self.model = YOLO(str(model_path))

    @staticmethod
    def _normalize_class_name(name: str) -> str:
        return str(name).strip().lower().replace("-", "_").replace(" ", "_")

    @staticmethod
    def _class_name(names, index: int):  # noqa: ANN001
        if hasattr(names, "get"):
            return names.get(index, index)
        if isinstance(names, (list, tuple)) and 0 <= index < len(names):
            return names[index]
        return index

    def _canonical_label(self, raw_label: str, confidence: float) -> str:
        normalized = self._normalize_class_name(raw_label)
        normalized = self.class_aliases.get(normalized, normalized)
        if confidence < self.score_threshold:
            return "weather:unknown"
        if self.class_names and normalized not in self.class_names:
            return "weather:unknown"
        return f"weather:{normalized}"

    def predict_frame(self, frame) -> WeatherClassificationResult | None:  # noqa: ANN001
        if frame is None or frame.size == 0:
            return None
        prediction = self.model.predict(
            source=frame,
            imgsz=self.image_size,
            device=self.device_name,
            half=self.device_name.startswith("cuda"),
            verbose=False,
        )[0]
        probs = getattr(prediction, "probs", None)
        if probs is None or getattr(probs, "data", None) is None:
            return None
        scores_array = probs.data.detach().cpu().numpy().astype(float)
        if scores_array.size == 0:
            return None
        names = prediction.names
        scores = {
            self._normalize_class_name(str(self._class_name(names, index))): float(score)
            for index, score in enumerate(scores_array.tolist())
        }
        best_index = int(np.argmax(scores_array))
        raw_label = str(self._class_name(names, best_index))
        confidence = float(scores_array[best_index])
        return WeatherClassificationResult(
            label=self._canonical_label(raw_label, confidence),
            confidence=confidence,
            scores=scores,
        )


class DriverActionClassifierModel:
    def __init__(
        self,
        model_path: str | Path,
        *,
        class_aliases: dict[str, str] | None = None,
        score_thresholds: dict[str, float] | None = None,
    ) -> None:
        try:
            import torch
            from torchvision import models
            from torchvision import transforms
        except ModuleNotFoundError as exc:
            msg = "driver action classifier icin torch/torchvision bagimliligi eksik."
            raise DependencyMissingError(msg) from exc
        model_asset_path = Path(model_path)
        if not model_asset_path.exists():
            msg = f"Driver action classifier modeli bulunamadi: {model_asset_path}"
            raise ModelArtifactError(msg)
        self.torch = torch
        self.transforms = transforms
        self.device, self.device_name = _resolve_torch_device()
        checkpoint = torch.load(model_asset_path, map_location="cpu", weights_only=False)
        if not isinstance(checkpoint, dict):
            msg = f"Driver action checkpoint dict olmali: {model_asset_path}"
            raise ModelArtifactError(msg)
        classes = checkpoint.get("classes")
        state_dict = checkpoint.get("state_dict")
        if not isinstance(classes, list) or not classes or state_dict is None:
            msg = f"Driver action checkpoint beklenen alanlari icermiyor: {model_asset_path}"
            raise ModelArtifactError(msg)
        architecture = str(checkpoint.get("arch", "mobilenet_v3_small"))
        if architecture != "mobilenet_v3_small":
            msg = f"Desteklenmeyen driver action mimarisi: {architecture}"
            raise ModelArtifactError(msg)
        self.classes = [self._normalize_class_name(item) for item in classes]
        self.class_aliases = {
            self._normalize_class_name(source): self._normalize_class_name(target)
            for source, target in (class_aliases or {}).items()
        }
        checkpoint_thresholds = {
            self._normalize_class_name(label): float(value)
            for label, value in dict(checkpoint.get("thresholds") or {}).items()
        }
        self.score_thresholds = checkpoint_thresholds | {
            self._normalize_class_name(label): float(value)
            for label, value in (score_thresholds or {}).items()
        }
        image_size = int(checkpoint.get("image_size", 224))
        normalization = checkpoint.get("normalization") or {}
        mean = normalization.get("mean", [0.485, 0.456, 0.406])
        std = normalization.get("std", [0.229, 0.224, 0.225])
        self.processor = transforms.Compose(
            [
                transforms.Resize((image_size, image_size)),
                transforms.ToTensor(),
                transforms.Normalize(mean=mean, std=std),
            ]
        )
        self.model = models.mobilenet_v3_small(weights=None, num_classes=len(self.classes))
        self.model.load_state_dict(state_dict)
        if self.device is not None:
            self.model.to(self.device)
        self.model.eval()

    @staticmethod
    def _normalize_class_name(name: str) -> str:
        return str(name).strip().lower().replace("-", "_").replace(" ", "_")

    def _canonical_label(self, raw_label: str) -> str:
        normalized = self._normalize_class_name(raw_label)
        return self.class_aliases.get(normalized, normalized)

    def predict_roi(self, frame, roi_bbox: BoundingBox | None) -> DriverActionClassificationResult | None:  # noqa: ANN001
        if roi_bbox is None:
            return None
        crop = frame[roi_bbox.y_min:roi_bbox.y_max, roi_bbox.x_min:roi_bbox.x_max]
        if crop.size == 0:
            return None
        rgb_crop = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
        inputs = self.processor(Image.fromarray(rgb_crop)).unsqueeze(0)
        if self.device is not None:
            inputs = inputs.to(self.device)
        with self.torch.no_grad():
            logits = self.model(inputs)
            scores_array = self.torch.softmax(logits, dim=-1)[0].detach().cpu().numpy().astype(float)
        if scores_array.size == 0:
            return None
        scores = {
            self._canonical_label(label): float(scores_array[index])
            for index, label in enumerate(self.classes)
        }
        best_index = int(np.argmax(scores_array))
        raw_label = self.classes[best_index]
        confidence = float(scores_array[best_index])
        canonical = self._canonical_label(raw_label)
        if canonical == "normal":
            return None
        threshold = self.score_thresholds.get(raw_label, self.score_thresholds.get(canonical, 0.5))
        if confidence < threshold:
            return None
        return DriverActionClassificationResult(
            label=canonical,
            confidence=confidence,
            scores=scores,
        )


class ClipSemanticActionVerifierModel:
    """Zero-shot semantic verifier for candidate-gated driver actions.

    The verifier is intentionally not an action detector. The runtime invokes
    it only after an independent object detector has produced a compatible
    candidate, such as a bottle close to the driver's face.
    """

    def __init__(
        self,
        model_path: str | Path,
        *,
        prompts: dict[str, list[str]],
        score_thresholds: dict[str, float] | None = None,
        min_margin: float = 0.10,
    ) -> None:
        try:
            import clip
            import torch
        except ModuleNotFoundError as exc:
            msg = "CLIP semantik eylem dogrulayicisi icin clip/torch bagimliligi eksik."
            raise DependencyMissingError(msg) from exc
        model_asset_path = Path(model_path)
        if not model_asset_path.exists():
            msg = f"CLIP semantik eylem modeli bulunamadi: {model_asset_path}"
            raise ModelArtifactError(msg)
        normalized_prompts = {
            self._normalize_class_name(label): [str(prompt).strip() for prompt in values if str(prompt).strip()]
            for label, values in prompts.items()
        }
        normalized_prompts = {label: values for label, values in normalized_prompts.items() if values}
        if len(normalized_prompts) < 2:
            msg = "CLIP semantik eylem dogrulayicisi en az iki etiket istemi gerektirir."
            raise ModelArtifactError(msg)

        self.clip = clip
        self.torch = torch
        self.device, self.device_name = _resolve_torch_device()
        self.model, self.processor = clip.load(
            str(model_asset_path),
            device=self.device_name,
            jit=False,
        )
        self.model.eval()
        self.labels = list(normalized_prompts)
        self.score_thresholds = {
            self._normalize_class_name(label): float(value)
            for label, value in (score_thresholds or {}).items()
        }
        self.min_margin = max(0.0, float(min_margin))
        text_features = []
        with torch.no_grad():
            for label in self.labels:
                tokens = clip.tokenize(normalized_prompts[label]).to(self.device)
                features = self.model.encode_text(tokens)
                features = features / features.norm(dim=-1, keepdim=True).clamp_min(1e-12)
                mean_features = features.mean(dim=0)
                text_features.append(mean_features / mean_features.norm().clamp_min(1e-12))
        self.text_features = torch.stack(text_features, dim=0)

    @staticmethod
    def _normalize_class_name(name: str) -> str:
        return str(name).strip().lower().replace("-", "_").replace(" ", "_")

    def predict_roi(self, frame, roi_bbox: BoundingBox | None) -> DriverActionClassificationResult | None:  # noqa: ANN001
        if roi_bbox is None:
            return None
        crop = frame[roi_bbox.y_min:roi_bbox.y_max, roi_bbox.x_min:roi_bbox.x_max]
        if crop.size == 0:
            return None
        rgb_crop = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
        image = self.processor(Image.fromarray(rgb_crop)).unsqueeze(0).to(self.device)
        with self.torch.no_grad():
            image_features = self.model.encode_image(image)
            image_features = image_features / image_features.norm(dim=-1, keepdim=True).clamp_min(1e-12)
            probabilities = (100.0 * image_features @ self.text_features.T).softmax(dim=-1)[0]
        values = probabilities.detach().cpu().numpy().astype(float)
        if values.size == 0:
            return None
        scores = {label: float(values[index]) for index, label in enumerate(self.labels)}
        ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
        label, confidence = ranked[0]
        runner_up = ranked[1][1] if len(ranked) > 1 else 0.0
        threshold = self.score_thresholds.get(label, 0.50)
        if confidence < threshold or (confidence - runner_up) < self.min_margin:
            return None
        return DriverActionClassificationResult(
            label=label,
            confidence=confidence,
            scores=scores,
        )


class YoloWorldCabinObjectModel:
    def __init__(
        self,
        model_path: str | Path,
        prompts: list[str],
        score_threshold: float,
        *,
        image_size: int = 960,
    ) -> None:
        try:
            from ultralytics import YOLOWorld
        except ModuleNotFoundError as exc:
            msg = "ultralytics bagimliligi eksik."
            raise DependencyMissingError(msg) from exc
        _device, device_name = _resolve_torch_device()
        self.device_name = device_name
        self.score_threshold = score_threshold
        self.image_size = image_size
        self.prompts = list(prompts)
        self.model = YOLOWorld(str(model_path))
        self.model.set_classes(self.prompts)

    def predict_roi(
        self,
        frame,  # noqa: ANN001
        roi_bbox: BoundingBox | None,
        *,
        score_threshold: float | None = None,
    ) -> list[ObjectDetectionResult]:
        if roi_bbox is None:
            return []
        crop = frame[roi_bbox.y_min:roi_bbox.y_max, roi_bbox.x_min:roi_bbox.x_max]
        if crop.size == 0:
            return []
        threshold = self.score_threshold if score_threshold is None else float(score_threshold)
        prediction = self.model.predict(
            source=crop,
            conf=threshold,
            imgsz=self.image_size,
            device=self.device_name,
            half=self.device_name.startswith("cuda"),
            verbose=False,
        )[0]
        detections: list[ObjectDetectionResult] = []
        if prediction.boxes is None:
            return detections
        names = prediction.names
        for box in prediction.boxes:
            confidence = float(box.conf.item())
            if confidence < threshold:
                continue
            cls_index = int(box.cls.item())
            label = str(names.get(cls_index, cls_index)).lower()
            x_min, y_min, x_max, y_max = map(int, box.xyxy[0].tolist())
            if x_max <= x_min or y_max <= y_min:
                continue
            detections.append(
                ObjectDetectionResult(
                    label=label,
                    confidence=confidence,
                    bbox=BoundingBox(
                        x_min=roi_bbox.x_min + x_min,
                        y_min=roi_bbox.y_min + y_min,
                        x_max=roi_bbox.x_min + x_max,
                        y_max=roi_bbox.y_min + y_max,
                    ),
                )
            )
        return detections


class RoiObjectDetectorModel:
    """Class-filtered YOLO detector whose output is mapped back to frame coordinates."""

    def __init__(
        self,
        model_path: str | Path,
        score_threshold: float,
        *,
        class_names: set[str],
        image_size: int = 960,
    ) -> None:
        if not Path(model_path).exists():
            msg = f"ROI nesne modeli bulunamadi: {model_path}"
            raise ModelArtifactError(msg)
        self.model = YoloDetectorModel(
            model_path,
            score_threshold,
            class_names=class_names,
            image_size=image_size,
        )

    def predict_roi(self, frame, roi_bbox: BoundingBox | None) -> list[ObjectDetectionResult]:  # noqa: ANN001
        if roi_bbox is None:
            return []
        crop = frame[roi_bbox.y_min:roi_bbox.y_max, roi_bbox.x_min:roi_bbox.x_max]
        if crop.size == 0:
            return []
        detections = self.model.predict(crop)
        return [
            ObjectDetectionResult(
                label=detection.label,
                confidence=detection.confidence,
                bbox=BoundingBox(
                    x_min=roi_bbox.x_min + detection.bbox.x_min,
                    y_min=roi_bbox.y_min + detection.bbox.y_min,
                    x_max=roi_bbox.x_min + detection.bbox.x_max,
                    y_max=roi_bbox.y_min + detection.bbox.y_max,
                ),
            )
            for detection in detections
        ]


class PoseEstimatorModel:
    """YOLO pose estimator returning COCO-17 keypoints per person in a ROI.

    Used to detect distraction GESTURES (hand-to-ear for phone calls,
    hand-to-mouth for smoking) when the object itself is occluded or too small
    for object detection - the dominant case in fixed-camera driver footage.
    """

    def __init__(
        self,
        model_path: str | Path,
        score_threshold: float = 0.25,
        *,
        image_size: int = 640,
    ) -> None:
        try:
            from ultralytics import YOLO
        except ModuleNotFoundError as exc:
            msg = "ultralytics bagimliligi eksik."
            raise DependencyMissingError(msg) from exc
        if not Path(model_path).exists():
            msg = f"Pose modeli bulunamadi: {model_path}"
            raise ModelArtifactError(msg)
        _device, device_name = _resolve_torch_device()
        self.device_name = device_name
        self.score_threshold = score_threshold
        self.image_size = image_size
        self.model = YOLO(str(model_path))

    def predict_roi(self, frame, roi_bbox: BoundingBox | None) -> list[PosePerson]:  # noqa: ANN001
        if roi_bbox is None:
            return []
        crop = frame[roi_bbox.y_min:roi_bbox.y_max, roi_bbox.x_min:roi_bbox.x_max]
        if crop.size == 0:
            return []
        prediction = self.model.predict(
            source=crop,
            conf=self.score_threshold,
            imgsz=self.image_size,
            device=self.device_name,
            half=self.device_name.startswith("cuda"),
            verbose=False,
        )[0]
        if prediction.keypoints is None or prediction.boxes is None or len(prediction.boxes) == 0:
            return []
        keypoint_data = prediction.keypoints.data.cpu().numpy()  # (n, 17, 3)
        xyxy = prediction.boxes.xyxy.cpu().numpy()
        confs = prediction.boxes.conf.cpu().numpy()
        crop_h, crop_w = crop.shape[:2]
        people: list[PosePerson] = []
        for index in range(len(xyxy)):
            kp = keypoint_data[index].astype(float).copy()
            kp[:, 0] += roi_bbox.x_min
            kp[:, 1] += roi_bbox.y_min
            x_min = roi_bbox.x_min + max(0, int(xyxy[index][0]))
            y_min = roi_bbox.y_min + max(0, int(xyxy[index][1]))
            x_max = roi_bbox.x_min + min(crop_w, int(xyxy[index][2]))
            y_max = roi_bbox.y_min + min(crop_h, int(xyxy[index][3]))
            if x_max <= x_min or y_max <= y_min:
                continue
            people.append(
                PosePerson(
                    keypoints=kp,
                    box=BoundingBox(x_min=x_min, y_min=y_min, x_max=x_max, y_max=y_max),
                    confidence=float(confs[index]),
                )
            )
        return people


class SixDRepNetFaceOrientationModel:
    def __init__(self, *, face_expand_ratio: float = 0.35, model_path: str | Path | None = None) -> None:
        try:
            import importlib.util
            import sys

            package_spec = importlib.util.find_spec("sixdrepnet")
            if package_spec is None or package_spec.origin is None:
                raise ModuleNotFoundError("sixdrepnet")
            package_dir = str(Path(package_spec.origin).resolve().parent)
            if package_dir not in sys.path:
                sys.path.insert(0, package_dir)
            from sixdrepnet import SixDRepNet
        except ModuleNotFoundError as exc:
            msg = "sixdrepnet bagimliligi eksik."
            raise DependencyMissingError(msg) from exc
        _device, device_name = _resolve_torch_device()
        self.device_name = device_name
        self.face_expand_ratio = face_expand_ratio
        gpu_id = 0 if device_name.startswith("cuda") else -1
        # A bundled local weight avoids the package's first-run download
        # (offline judge environments); with no local file the package falls
        # back to its own download path.
        dict_path = ""
        if model_path is not None and Path(model_path).exists():
            dict_path = str(model_path)
        self.model = SixDRepNet(gpu_id=gpu_id, dict_path=dict_path)

    def _expanded_face_bbox(
        self,
        face_bbox: BoundingBox,
        frame_shape: tuple[int, int, int] | tuple[int, int],
        *,
        region_bbox: BoundingBox | None = None,
    ) -> BoundingBox:
        expanded = _expand_bbox(face_bbox, frame_shape, self.face_expand_ratio)
        if region_bbox is None:
            return expanded
        return BoundingBox(
            x_min=max(region_bbox.x_min, expanded.x_min),
            y_min=max(region_bbox.y_min, expanded.y_min),
            x_max=min(region_bbox.x_max, expanded.x_max),
            y_max=min(region_bbox.y_max, expanded.y_max),
        )

    def predict_face(
        self,
        frame,
        face_bbox: BoundingBox | None,
        *,
        region_bbox: BoundingBox | None = None,
    ) -> FaceOrientationResult | None:  # noqa: ANN001
        if face_bbox is None:
            return None
        crop_bbox = self._expanded_face_bbox(face_bbox, frame.shape, region_bbox=region_bbox)
        crop = frame[crop_bbox.y_min:crop_bbox.y_max, crop_bbox.x_min:crop_bbox.x_max]
        if crop.size == 0:
            return None
        pitch, yaw, roll = self.model.predict(crop)
        return FaceOrientationResult(
            pitch=float(pitch[0]),
            yaw=float(yaw[0]),
            roll=float(roll[0]),
        )


class MediaPipeFaceFatigueModel:
    def __init__(
        self,
        *,
        model_path: str | Path,
        face_expand_ratio: float = 0.35,
        min_face_detection_confidence: float = 0.5,
        min_face_presence_confidence: float = 0.5,
        min_tracking_confidence: float = 0.5,
    ) -> None:
        try:
            import mediapipe as mp
            from mediapipe.tasks import python
            from mediapipe.tasks.python import vision
        except ModuleNotFoundError as exc:
            msg = "mediapipe bagimliligi eksik."
            raise DependencyMissingError(msg) from exc
        model_asset_path = Path(model_path)
        if not model_asset_path.exists():
            msg = f"Fatigue modeli bulunamadi: {model_asset_path}"
            raise ModelArtifactError(msg)
        self.face_expand_ratio = face_expand_ratio
        self.mp = mp
        self.vision = vision
        self.landmarker = vision.FaceLandmarker.create_from_options(
            vision.FaceLandmarkerOptions(
                base_options=python.BaseOptions(model_asset_path=str(model_asset_path)),
                running_mode=vision.RunningMode.VIDEO,
                num_faces=1,
                output_face_blendshapes=True,
                output_facial_transformation_matrixes=False,
                min_face_detection_confidence=min_face_detection_confidence,
                min_face_presence_confidence=min_face_presence_confidence,
                min_tracking_confidence=min_tracking_confidence,
            )
        )

    def close(self) -> None:
        """Release MediaPipe resources before interpreter shutdown."""

        landmarker = getattr(self, "landmarker", None)
        if landmarker is None:
            return
        self.landmarker = None
        landmarker.close()

    def _expanded_face_bbox(
        self,
        face_bbox: BoundingBox,
        frame_shape: tuple[int, int, int] | tuple[int, int],
        *,
        region_bbox: BoundingBox | None = None,
    ) -> BoundingBox:
        expanded = _expand_bbox(face_bbox, frame_shape, self.face_expand_ratio)
        if region_bbox is None:
            return expanded
        return BoundingBox(
            x_min=max(region_bbox.x_min, expanded.x_min),
            y_min=max(region_bbox.y_min, expanded.y_min),
            x_max=min(region_bbox.x_max, expanded.x_max),
            y_max=min(region_bbox.y_max, expanded.y_max),
        )

    def predict_face(
        self,
        frame,
        face_bbox: BoundingBox | None,
        *,
        timestamp_ms: int,
        region_bbox: BoundingBox | None = None,
    ) -> FaceFatigueResult | None:  # noqa: ANN001
        if face_bbox is None or self.landmarker is None:
            return None
        crop_bbox = self._expanded_face_bbox(face_bbox, frame.shape, region_bbox=region_bbox)
        crop = frame[crop_bbox.y_min:crop_bbox.y_max, crop_bbox.x_min:crop_bbox.x_max]
        if crop.size == 0:
            return None
        rgb_crop = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
        mp_image = self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=rgb_crop)
        result = self.landmarker.detect_for_video(mp_image, int(timestamp_ms))
        if not result.face_blendshapes:
            return None
        blendshape_scores = {item.category_name: float(item.score) for item in result.face_blendshapes[0]}
        left = float(blendshape_scores.get("eyeBlinkLeft", 0.0))
        right = float(blendshape_scores.get("eyeBlinkRight", 0.0))
        jaw_open = float(blendshape_scores.get("jawOpen", 0.0))
        lower_down = (
            float(blendshape_scores.get("mouthLowerDownLeft", 0.0))
            + float(blendshape_scores.get("mouthLowerDownRight", 0.0))
        ) / 2.0
        mouth_close = float(blendshape_scores.get("mouthClose", 0.0))
        mouth_open_score = max(0.0, jaw_open + (0.5 * lower_down) - (0.25 * mouth_close))
        return FaceFatigueResult(
            face_present=True,
            eye_closed_left=left,
            eye_closed_right=right,
            eye_closed_mean=(left + right) / 2.0,
            mouth_open_score=mouth_open_score,
        )


class FaceAnchorModel:
    def __init__(self, model_path: str | Path, min_confidence: float, image_size: int = 640) -> None:
        try:
            from insightface.model_zoo.scrfd import SCRFD
        except ModuleNotFoundError as exc:
            msg = "insightface bagimliligi eksik."
            raise DependencyMissingError(msg) from exc
        model_asset_path = Path(model_path)
        if not model_asset_path.exists():
            msg = f"Driver anchor modeli bulunamadi: {model_asset_path}"
            raise ModelArtifactError(msg)
        self.min_confidence = min_confidence
        self.image_size = max(160, int(image_size))
        session = create_onnxruntime_session(model_asset_path)
        self.face_detection = SCRFD(model_file=str(model_asset_path), session=session)
        ctx_id = 0 if "CUDAExecutionProvider" in session.get_providers() else -1
        self.face_detection.prepare(
            ctx_id=ctx_id,
            input_size=(self.image_size, self.image_size),
            det_thresh=min_confidence,
        )

    def detect_roi(self, frame, roi_bbox: BoundingBox | None) -> list[FaceAnchorResult]:  # noqa: ANN001
        if roi_bbox is None:
            return []
        crop = frame[roi_bbox.y_min:roi_bbox.y_max, roi_bbox.x_min:roi_bbox.x_max]
        if crop.size == 0:
            return []
        detections: list[FaceAnchorResult] = []
        result, _kps = self.face_detection.detect(crop, max_num=0)
        if result is None or len(result) == 0:
            return detections
        crop_height, crop_width = crop.shape[:2]
        for detection in result:
            score = float(detection[4])
            if score < self.min_confidence:
                continue
            x_min = max(0, int(detection[0]))
            y_min = max(0, int(detection[1]))
            x_max = min(crop_width, int(detection[2]))
            y_max = min(crop_height, int(detection[3]))
            if x_max <= x_min or y_max <= y_min:
                continue
            detections.append(
                FaceAnchorResult(
                    bbox=BoundingBox(
                        x_min=roi_bbox.x_min + x_min,
                        y_min=roi_bbox.y_min + y_min,
                        x_max=roi_bbox.x_min + x_max,
                        y_max=roi_bbox.y_min + y_max,
                    ),
                    confidence=score,
                )
            )
        return detections


class LocalSmokingDetectorModel:
    def __init__(
        self,
        model_path: str | Path,
        score_threshold: float,
        *,
        image_size: int = 512,
    ) -> None:
        self.model = YoloDetectorModel(
            model_path,
            score_threshold,
            class_names={"cigarette"},
            image_size=image_size,
        )

    def predict_roi(self, frame, roi_bbox: BoundingBox | None) -> list[ObjectDetectionResult]:  # noqa: ANN001
        if roi_bbox is None:
            return []
        crop = frame[roi_bbox.y_min:roi_bbox.y_max, roi_bbox.x_min:roi_bbox.x_max]
        if crop.size == 0:
            return []
        detections = self.model.predict(crop)
        results: list[ObjectDetectionResult] = []
        for detection in detections:
            results.append(
                ObjectDetectionResult(
                    label=detection.label,
                    confidence=detection.confidence,
                    bbox=BoundingBox(
                        x_min=roi_bbox.x_min + detection.bbox.x_min,
                        y_min=roi_bbox.y_min + detection.bbox.y_min,
                        x_max=roi_bbox.x_min + detection.bbox.x_max,
                        y_max=roi_bbox.y_min + detection.bbox.y_max,
                    ),
                )
            )
        if len(results) <= 1:
            return results
        return [max(results, key=lambda item: item.confidence)]


class YoloPv2RoadGeometryModel:
    def __init__(
        self,
        model_path: str | Path,
        *,
        image_size: int = 640,
        working_width: int = 1280,
        working_height: int = 720,
    ) -> None:
        try:
            import torch
        except ModuleNotFoundError as exc:
            msg = "torch bagimliligi eksik."
            raise DependencyMissingError(msg) from exc
        model_asset_path = Path(model_path)
        if not model_asset_path.exists():
            msg = f"YOLOPv2 modeli bulunamadi: {model_asset_path}"
            raise ModelArtifactError(msg)
        self.torch = torch
        self.device, self.device_name = _resolve_torch_device()
        self.image_size = max(320, int(image_size))
        self.working_width = max(640, int(working_width))
        self.working_height = max(360, int(working_height))
        self.model = torch.jit.load(str(model_asset_path), map_location=self.device)
        self.model = self.model.to(self.device)
        self.half = self.device_name.startswith("cuda")
        if self.half:
            self.model.half()
        self.model.eval()

    def predict_frame(self, frame: np.ndarray) -> RoadGeometryResult:
        working_frame = cv2.resize(
            frame,
            (self.working_width, self.working_height),
            interpolation=cv2.INTER_LINEAR,
        )
        boxed, _ratio, _pad = _yolopv2_letterbox(working_frame, (self.image_size, self.image_size))
        image = boxed[:, :, ::-1].transpose(2, 0, 1)
        image = np.ascontiguousarray(image)
        tensor = self.torch.from_numpy(image).to(self.device)
        tensor = tensor.half() if self.half else tensor.float()
        tensor /= 255.0
        if tensor.ndimension() == 3:
            tensor = tensor.unsqueeze(0)
        with self.torch.no_grad():
            (pred_and_anchor, seg, lane) = self.model(tensor)
        pred, anchor_grid = pred_and_anchor
        _ = _yolopv2_split_for_trace_model(self.torch, pred, anchor_grid)
        drivable_mask = _yolopv2_driving_area_mask(self.torch, seg)
        lane_mask = _yolopv2_lane_line_mask(self.torch, lane)
        if working_frame.shape[:2] != frame.shape[:2]:
            drivable_mask = cv2.resize(
                drivable_mask,
                (frame.shape[1], frame.shape[0]),
                interpolation=cv2.INTER_NEAREST,
            )
            lane_mask = cv2.resize(
                lane_mask,
                (frame.shape[1], frame.shape[0]),
                interpolation=cv2.INTER_NEAREST,
            )
        return RoadGeometryResult(
            lane_mask=(lane_mask > 0).astype(np.uint8),
            drivable_mask=(drivable_mask > 0).astype(np.uint8),
            working_frame=working_frame,
        )


class PaddleOCROnnxModel:
    def __init__(
        self,
        allowlist: str | None,
        min_text_length: int,
        max_text_length: int,
        min_confidence: float,
        bbox_expand_ratio: float,
        clahe_clip_limit: float,
        bilateral_diameter: int,
        upscale_factor: float,
        det_model_path: str | Path | None = None,
        rec_model_path: str | Path | None = None,
        rec_char_dict_path: str | Path | None = None,
    ) -> None:
        det_model = Path(det_model_path) if det_model_path is not None else None
        rec_model = Path(rec_model_path) if rec_model_path is not None else None
        dict_path = Path(rec_char_dict_path) if rec_char_dict_path is not None else None
        for required_path in [rec_model, dict_path]:
            if required_path is not None and not required_path.exists():
                msg = f"PaddleOCR artefakti bulunamadi: {required_path}"
                raise ModelArtifactError(msg)
        try:
            from onnx_ocr.predict_rec import TextRecognizer
            from onnx_ocr.utils import infer_args
        except ModuleNotFoundError as exc:
            msg = "onnx-paddleocr bagimliligi eksik."
            raise DependencyMissingError(msg) from exc
        parser = infer_args()
        inference_args_dict = {action.dest: action.default for action in parser._actions}
        params = argparse.Namespace(**inference_args_dict)
        # Build the canonical ORT session ourselves so the package default
        # cannot switch providers implicitly.
        params.use_gpu = False
        params.use_angle_cls = False
        params.drop_score = min_confidence
        params.rec_model_dir = str(rec_model)
        params.rec_char_dict_path = str(dict_path)
        self.engine = TextRecognizer(params)
        self.engine.rec_onnx_session = create_onnxruntime_session(rec_model)
        self.engine.rec_input_name = self.engine.get_input_name(self.engine.rec_onnx_session)
        self.engine.rec_output_name = self.engine.get_output_name(self.engine.rec_onnx_session)
        self.allowlist = allowlist
        self.min_text_length = min_text_length
        self.max_text_length = max_text_length
        self.min_confidence = min_confidence
        self.bbox_expand_ratio = bbox_expand_ratio
        self.clahe_clip_limit = clahe_clip_limit
        self.bilateral_diameter = bilateral_diameter
        self.upscale_factor = upscale_factor
        self.regex_pattern = re.compile(r"^[0-9]{2}[A-Z]{1,3}[0-9]{2,4}$")

    def predict_plate(self, frame, plate_bbox: BoundingBox | None) -> OCRResult:  # noqa: ANN001
        if plate_bbox is None:
            return OCRResult(text=None, confidence=None, bbox=None)
        crop_bbox = _expand_bbox(plate_bbox, frame.shape, self.bbox_expand_ratio)
        crop = frame[crop_bbox.y_min:crop_bbox.y_max, crop_bbox.x_min:crop_bbox.x_max]
        if crop.size == 0:
            return OCRResult(text=None, confidence=None, bbox=plate_bbox)
        processed = self._preprocess(crop)
        try:
            results = self.engine([processed])
        except Exception:
            return OCRResult(text=None, confidence=None, bbox=plate_bbox)
        if not results:
            return OCRResult(text=None, confidence=None, bbox=plate_bbox)
        best_text = None
        best_confidence = None
        best_score = -1.0
        for item in results:
            if not isinstance(item, (list, tuple)) or len(item) < 2:
                continue
            text = str(item[0])
            confidence = float(item[1])
            normalized_text = re.sub(r"[^A-Z0-9]", "", text.upper())
            if self.allowlist is not None:
                normalized_text = "".join(ch for ch in normalized_text if ch in self.allowlist)
            if not (self.min_text_length <= len(normalized_text) <= self.max_text_length):
                continue
            if confidence < self.min_confidence:
                continue
            regex_bonus = 0.2 if self.regex_pattern.match(normalized_text) else 0.0
            alnum_bonus = 0.1 if any(ch.isdigit() for ch in normalized_text) and any(ch.isalpha() for ch in normalized_text) else 0.0
            score = confidence + regex_bonus + alnum_bonus
            if score > best_score:
                best_score = score
                best_text = normalized_text
                best_confidence = confidence
        return OCRResult(text=best_text, confidence=best_confidence, bbox=plate_bbox)

    def _preprocess(self, crop: np.ndarray) -> np.ndarray:
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        clahe = cv2.createCLAHE(clipLimit=self.clahe_clip_limit, tileGridSize=(8, 8))
        gray = clahe.apply(gray)
        gray = cv2.bilateralFilter(gray, self.bilateral_diameter, 75, 75)
        if self.upscale_factor > 1.0:
            gray = cv2.resize(
                gray,
                None,
                fx=self.upscale_factor,
                fy=self.upscale_factor,
                interpolation=cv2.INTER_CUBIC,
            )
        return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
