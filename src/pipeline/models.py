"""The one observation format shared by text scenarios and processed video (ADR-001)."""

from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from common.data_model import BaseModel

ObjectClass = Literal["person", "vehicle", "animal", "other"]


class TelemetrySample(BaseModel):
    ts: datetime
    drone_id: str
    lat: float
    lon: float
    alt_m: float = 0.0
    heading_deg: float | None = None
    speed_mps: float | None = None
    battery_pct: float | None = Field(default=None, ge=0, le=100)
    gps_fix: bool = True
    link_rssi_dbm: float | None = None
    zone: str | None = None


class ObjectObservation(BaseModel):
    object_class: ObjectClass
    label: str  # e.g. "pickup truck", "person"
    attributes: dict[str, Any] = Field(default_factory=dict)  # color, make, model, clothing, activity…
    confidence: float | None = None
    bbox: list[float] | None = None  # [x1, y1, x2, y2] in pixels (video only)
    track_key: str | None = None  # set by ByteTrack (video) or the text tracker
    embedding: list[float] | None = None  # SigLIP crop embedding (video only)


class FrameObservation(BaseModel):
    frame_no: int
    ts: datetime
    caption: str
    zone: str | None = None  # from the description, else from telemetry
    objects: list[ObjectObservation] = Field(default_factory=list)
    image_path: str | None = None
    is_keyframe: bool = True
    source: Literal["text", "video"] = "text"


class MissionTimeline(BaseModel):
    """Everything a mission replays, already sorted by time."""

    drone_id: str
    telemetry: list[TelemetrySample]
    frames: list[FrameObservation]
