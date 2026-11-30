from datetime import datetime
from typing import Any, Literal

from common.data_model import BaseModel, PageRequest, PaginationResponse


class AlertListRequest(PageRequest):
    mission_id: int | None = None
    status: Literal["open", "acknowledged"] | None = None
    severity: Literal["low", "medium", "high", "critical"] | None = None
    rule_id: str | None = None
    start: datetime | None = None
    end: datetime | None = None


class AlertResponse(BaseModel):
    id: int
    mission_id: int
    ts: datetime
    rule_id: str
    severity: str
    zone: str | None
    message: str
    track_key: str | None
    entity_id: int | None
    frame_id: int | None
    status: str
    details: dict[str, Any]


class AlertListResponse(BaseModel):
    items: list[AlertResponse]
    pagination: PaginationResponse
