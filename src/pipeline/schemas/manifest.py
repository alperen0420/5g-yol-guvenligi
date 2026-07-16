"""Canonical manifest kaydi."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from pipeline.schemas.common import BoundingBox


class ManifestRecord(BaseModel):
    sample_id: str = Field(min_length=1)
    source_name: str = Field(min_length=1)
    source_type: Literal["competition", "public", "local"]
    task: Literal["plate_det", "plate_ocr", "behavior"]
    split: Literal["train", "val", "test"]
    file_path: str = Field(min_length=1)
    frame_ts_ms: int = Field(ge=0)
    vehicle_bbox: BoundingBox | None = None
    plate_bbox: BoundingBox | None = None
    plate_text: str | None = None
    behavior_label: Literal["normal", "smoking", "phone_call"] | None = None
    restricted: bool
    license_tag: str = Field(min_length=1)
