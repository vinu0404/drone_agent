from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from common.data_model import BaseModel, PageRequest, PaginationResponse
from common.errors import NotFoundError
from common.logger import tracer
from exceptions.db import RecordNotFoundException
from tracking.db_models import TrackingModelService


class EntityListRequest(PageRequest):
    object_class: Literal["person", "vehicle", "animal", "other"] | None = None
    min_visits: int | None = Field(default=None, ge=1)


class EntityResponse(BaseModel):
    id: int
    object_class: str
    label: str
    attributes: dict[str, Any]
    first_seen: datetime
    last_seen: datetime
    visit_count: int


class VisitResponse(BaseModel):
    track_key: str
    mission_id: int
    first_seen: datetime
    last_seen: datetime
    first_zone: str | None
    last_zone: str | None
    best_frame_id: int | None


class EntityDetailResponse(EntityResponse):
    visits: list[VisitResponse]


class EntityListResponse(BaseModel):
    items: list[EntityResponse]
    pagination: PaginationResponse


class EntityServiceManager:
    def __init__(self, tracking: TrackingModelService):
        self.tracking = tracking

    def list_all(self, req: EntityListRequest) -> EntityListResponse:
        with tracer.start_as_current_span("EntityServiceManager.list_all"):
            rows, total = self.tracking.list_entities(req.object_class, req.min_visits, req)
            return EntityListResponse(
                items=[EntityResponse.model_validate(e) for e in rows],
                pagination=PaginationResponse.build(req.page, req.page_size, total),
            )

    def get(self, entity_id: int, mission_id: int | None = None) -> EntityDetailResponse:
        with tracer.start_as_current_span("EntityServiceManager.get"):
            try:
                entity = self.tracking.get_entity(entity_id)
            except RecordNotFoundException as e:
                raise NotFoundError("Entity not found", error_code="ENTITY_NOT_FOUND") from e
            visits = [VisitResponse.model_validate(t) for t in self.tracking.visits(entity_id, mission_id=mission_id)]
            return EntityDetailResponse(**EntityResponse.model_validate(entity).model_dump(), visits=visits)

    def visit_counts_in_mission(self, mission_id: int, entity_ids: list[int] | None = None) -> dict[int, int]:
        with tracer.start_as_current_span("EntityServiceManager.visit_counts_in_mission"):
            return self.tracking.visit_counts_in_mission(mission_id, entity_ids)

    def find(self, text: str, limit: int) -> list[EntityResponse]:
        with tracer.start_as_current_span("EntityServiceManager.find"):
            return [EntityResponse.model_validate(e) for e in self.tracking.find_entities_by_text(text, limit)]
