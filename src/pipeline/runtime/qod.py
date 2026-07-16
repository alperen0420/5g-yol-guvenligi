"""QoD skorlamasi."""

from __future__ import annotations

from dataclasses import dataclass

from pipeline.config import load_yaml


@dataclass(slots=True)
class QodDecision:
    triggered: bool
    reason: str
    state: str


class QodScorer:
    def __init__(self, config_path: str) -> None:
        self.config = load_yaml(config_path)

    def decide(
        self,
        plate_conf: float | None,
        plate_area_ratio: float | None,
        blur_variance: float,
        behavior_label: str,
        behavior_conf: float,
        ocr_conf: float | None,
        ocr_unstable: bool,
    ) -> QodDecision:
        rules = self.config["rules"]
        if behavior_label in {"smoking", "phone_call"} and rules["behavior_conf_low"] <= behavior_conf <= rules["behavior_conf_high"]:
            return QodDecision(True, "borderline_behavior", "requested")
        if plate_conf is not None and plate_conf < rules["low_plate_conf"]:
            return QodDecision(True, "low_plate_conf", "requested")
        if plate_area_ratio is not None and plate_area_ratio < rules["small_plate_ratio"]:
            return QodDecision(True, "small_plate", "requested")
        if blur_variance < rules["blur_variance"]:
            return QodDecision(True, "high_blur", "requested")
        if ocr_unstable and (ocr_conf is None or ocr_conf < rules["ocr_conf_instability"]):
            return QodDecision(True, "ocr_instability", "requested")
        return QodDecision(False, "none", "off")

