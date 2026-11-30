from datetime import datetime

from common.data_model import BaseModel, PaginationResponse


class MissionResponse(BaseModel):
    id: int
    name: str
    drone_id: str
    source: str
    status: str
    replay_speed: float
    frame_count: int
    started_at: datetime | None
    ended_at: datetime | None
    error: str | None
    created_at: datetime


class MissionListResponse(BaseModel):
    items: list[MissionResponse]
    pagination: PaginationResponse


class LogLineResponse(BaseModel):
    id: int
    ts: datetime
    event_type: str
    zone: str | None
    track_key: str | None
    frame_id: int | None
    message: str


class LogListResponse(BaseModel):
    items: list[LogLineResponse]
    pagination: PaginationResponse
