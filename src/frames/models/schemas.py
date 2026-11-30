from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from common.data_model import BaseModel, PageRequest, PaginationResponse

ObjectClassFilter = Literal["person", "vehicle", "animal", "other"]


class FrameListRequest(PageRequest):
    mission_id: int | None = None
    start: datetime | None = None
    end: datetime | None = None
    zone: str | None = Field(default=None, max_length=50)
    object_class: ObjectClassFilter | None = None
    label: str | None = Field(default=None, max_length=50)
    color: str | None = Field(default=None, max_length=20)


class ObjectResponse(BaseModel):
    track_key: str
    object_class: str
    label: str
    attributes: dict[str, Any]
    confidence: float | None = None
    bbox: list[float] | None = None


class FrameResponse(BaseModel):
    id: int
    mission_id: int
    frame_no: int
    ts: datetime
    zone: str | None
    zone_name: str
    caption: str
    source: str
    image_url: str | None
    lat: float | None = None
    lon: float | None = None
    alt_m: float | None = None
    objects: list[ObjectResponse]


class FrameListResponse(BaseModel):
    items: list[FrameResponse]
    pagination: PaginationResponse
