"""Lightweight vehicle body color estimation for delivery metadata."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from pipeline.exceptions import DependencyMissingError, ModelArtifactError
from pipeline.schemas import BoundingBox


@dataclass(slots=True)
class VehicleColorResult:
    color: str
    confidence: float


COLOR_LABEL_ALIASES = {
    "beyaz": "beyaz",
    "white": "beyaz",
    "siyah": "siyah",
    "black": "siyah",
    "gri": "gri",
    "gray": "gri",
    "grey": "gri",
    "silver": "gri",
    "kirmizi": "kirmizi",
    "red": "kirmizi",
    "pink": "kirmizi",
    "mavi": "mavi",
    "blue": "mavi",
    "purple": "mavi",
    "sari": "sari",
    "yellow": "sari",
    "gold": "sari",
    "yesil": "yesil",
    "green": "yesil",
    "turuncu": "turuncu",
    "orange": "turuncu",
    "kahverengi": "kahverengi",
    "brown": "kahverengi",
    "tan": "kahverengi",
    "beige": "kahverengi",
}


def normalize_vehicle_color_label(label: str | None) -> str | None:
    if label is None:
        return None
    normalized = str(label).strip().lower().replace("-", " ").replace("_", " ")
    normalized = " ".join(normalized.split())
    return COLOR_LABEL_ALIASES.get(normalized)


class VehicleColorClassifierModel:
    def __init__(
        self,
        model_path: str | Path,
        *,
        image_size: int = 224,
        min_confidence: float = 0.05,
    ) -> None:
        try:
            from ultralytics import YOLO
        except ModuleNotFoundError as exc:
            msg = "vehicle color classifier icin ultralytics bagimliligi eksik."
            raise DependencyMissingError(msg) from exc
        model_asset_path = Path(model_path)
        if not model_asset_path.exists():
            msg = f"Vehicle color classifier modeli bulunamadi: {model_asset_path}"
            raise ModelArtifactError(msg)
        self.model = YOLO(str(model_asset_path))
        self.image_size = int(image_size)
        self.min_confidence = float(min_confidence)

    @staticmethod
    def _class_name(names, index: int):  # noqa: ANN001
        if hasattr(names, "get"):
            return names.get(index, index)
        if isinstance(names, (list, tuple)) and 0 <= index < len(names):
            return names[index]
        return index

    def predict_vehicle(self, frame: np.ndarray, vehicle_bbox: BoundingBox | None) -> VehicleColorResult | None:
        if vehicle_bbox is None:
            return None
        crop = frame[vehicle_bbox.y_min:vehicle_bbox.y_max, vehicle_bbox.x_min:vehicle_bbox.x_max]
        if crop.size == 0:
            return None
        prediction = self.model.predict(source=crop, imgsz=self.image_size, verbose=False)[0]
        probs = getattr(prediction, "probs", None)
        if probs is None or getattr(probs, "data", None) is None:
            return None
        scores_array = probs.data.detach().cpu().numpy().astype(float)
        if scores_array.size == 0:
            return None
        official_scores: dict[str, float] = {}
        for index, score in enumerate(scores_array.tolist()):
            raw_label = str(self._class_name(prediction.names, index))
            official = normalize_vehicle_color_label(raw_label)
            if official is None:
                continue
            official_scores[official] = official_scores.get(official, 0.0) + float(score)
        if not official_scores:
            return None
        color, confidence = max(official_scores.items(), key=lambda item: item[1])
        if confidence < self.min_confidence:
            return None
        return VehicleColorResult(color=color, confidence=round(float(confidence), 4))


def estimate_vehicle_color(frame: np.ndarray, vehicle_bbox: BoundingBox) -> VehicleColorResult | None:
    """Estimate the dominant official color label from the central vehicle body crop."""

    crop = _central_body_crop(frame, vehicle_bbox)
    if crop.size == 0:
        return None
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    labels: list[str] = []
    for hue, saturation, value in hsv.reshape(-1, 3):
        label = _classify_hsv_pixel(int(hue), int(saturation), int(value))
        if label is not None:
            labels.append(label)
    if not labels:
        return None
    values, counts = np.unique(np.asarray(labels), return_counts=True)
    best_index = int(np.argmax(counts))
    confidence = float(counts[best_index]) / float(sum(counts))
    return VehicleColorResult(color=str(values[best_index]), confidence=round(confidence, 4))


def _central_body_crop(frame: np.ndarray, bbox: BoundingBox) -> np.ndarray:
    height, width = frame.shape[:2]
    x_min = max(0, min(width, int(bbox.x_min)))
    x_max = max(0, min(width, int(bbox.x_max)))
    y_min = max(0, min(height, int(bbox.y_min)))
    y_max = max(0, min(height, int(bbox.y_max)))
    if x_max <= x_min or y_max <= y_min:
        return frame[0:0, 0:0]
    box_w = x_max - x_min
    box_h = y_max - y_min
    inner_x_min = x_min + int(round(box_w * 0.25))
    inner_x_max = x_max - int(round(box_w * 0.25))
    inner_y_min = y_min + int(round(box_h * 0.30))
    inner_y_max = y_max - int(round(box_h * 0.20))
    if inner_x_max <= inner_x_min or inner_y_max <= inner_y_min:
        return frame[y_min:y_max, x_min:x_max]
    return frame[inner_y_min:inner_y_max, inner_x_min:inner_x_max]


def _classify_hsv_pixel(hue: int, saturation: int, value: int) -> str | None:
    if value < 45:
        return "siyah"
    if saturation < 35:
        if value >= 205:
            return "beyaz"
        return "gri"
    if 5 <= hue <= 20 and value < 170:
        return "kahverengi"
    if hue <= 8 or hue >= 170:
        return "kirmizi"
    if hue <= 22:
        return "turuncu"
    if hue <= 36:
        return "sari"
    if hue <= 85:
        return "yesil"
    if hue <= 132:
        return "mavi"
    if hue >= 160:
        return "kirmizi"
    return None
