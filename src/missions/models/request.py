from datetime import date, datetime

from pydantic import Field

from common.data_model import BaseModel, PageRequest


class TextMissionCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    drone_id: str = Field(min_length=1, max_length=50, pattern=r"^[A-Za-z0-9_.-]+$")
    scenario_text: str = Field(min_length=1, max_length=2_000_000)
    start_date: date | None = None
    replay_speed: float = Field(default=0.0, ge=0, le=10_000)


class VideoMissionCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    drone_id: str = Field(min_length=1, max_length=50, pattern=r"^[A-Za-z0-9_.-]+$")
    bundle_dir: str = Field(min_length=1, max_length=300)
    start_time: datetime
    replay_speed: float = Field(default=1.0, ge=0, le=10_000)


class MissionListRequest(PageRequest):
    pass


class MissionLogsRequest(PageRequest):
    page_size: int = Field(default=50, ge=1, le=100)
