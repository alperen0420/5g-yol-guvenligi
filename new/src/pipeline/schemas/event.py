"""Runtime event ve evidence kayitlari."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from pipeline.schemas.common import BoundingBox


class SupportingObjectRecord(BaseModel):
    label: str = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)
    bbox: BoundingBox


class EventRecord(BaseModel):
    event_id: str = Field(min_length=1)
    video_or_stream_id: str = Field(min_length=1)
    ts_ms: int = Field(ge=0)
    track_id: str = Field(min_length=1)
    analysis_scope: Literal["vehicle_only", "detailed"] = "detailed"
    vehicle_bbox: BoundingBox
    vehicle_label: str | None = None
    vehicle_conf: float | None = Field(default=None, ge=0.0, le=1.0)
    vehicle_type: str | None = None
    vehicle_type_label: str | None = None
    vehicle_type_conf: float | None = Field(default=None, ge=0.0, le=1.0)
    vehicle_type_model: str | None = None
    vehicle_color: str | None = None
    vehicle_color_conf: float | None = Field(default=None, ge=0.0, le=1.0)
    plate_bbox: BoundingBox | None = None
    plate_text: str | None = None
    ocr_conf: float | None = Field(default=None, ge=0.0, le=1.0)
    behavior_label: Literal["normal", "smoking", "phone_call"]
    behavior_conf: float = Field(ge=0.0, le=1.0)
    qod_state: Literal["off", "requested", "active", "cooldown"]
    qod_trigger_reason: Literal[
        "none",
        "low_plate_conf",
        "small_plate",
        "high_blur",
        "borderline_behavior",
        "ocr_instability",
    ]
    derived_labels: list[str] = Field(default_factory=list)
    derived_confidences: dict[str, float] = Field(default_factory=dict)
    frame_hash: str = Field(min_length=1)
    model_version: str = Field(min_length=1)


class EvidenceRecord(BaseModel):
    event_id: str = Field(min_length=1)
    track_id: str = Field(min_length=1)
    timestamp_ms: int = Field(ge=0)
    analysis_scope: Literal["vehicle_only", "detailed"] = "detailed"
    frame_hash: str = Field(min_length=1)
    model_version: str = Field(min_length=1)
    driver_roi_bbox: BoundingBox | None = None
    plate_conf_pre_qod: float | None = Field(default=None, ge=0.0, le=1.0)
    ocr_text_pre_qod: str | None = None
    ocr_conf_pre_qod: float | None = Field(default=None, ge=0.0, le=1.0)
    behavior_label_pre_qod: str | None = None
    behavior_conf_pre_qod: float | None = Field(default=None, ge=0.0, le=1.0)
    supporting_objects_pre_qod: list[SupportingObjectRecord] = Field(default_factory=list)
    qod_trigger_reason: str = Field(min_length=1)
    qod_requested_at_ms: int | None = Field(default=None, ge=0)
    ocr_text_post_qod: str | None = None
    ocr_conf_post_qod: float | None = Field(default=None, ge=0.0, le=1.0)
    behavior_label_post_qod: str | None = None
    behavior_conf_post_qod: float | None = Field(default=None, ge=0.0, le=1.0)
    supporting_objects_post_qod: list[SupportingObjectRecord] = Field(default_factory=list)
    derived_labels: list[str] = Field(default_factory=list)
    explanation_tags: list[str] = Field(default_factory=list)
