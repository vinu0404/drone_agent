from fastapi import APIRouter, Depends

from common.logger import tracer
from tracking.manager import EntityDetailResponse, EntityListRequest, EntityListResponse, EntityServiceManager


class EntityRestController:
    def __init__(self, service_manager: EntityServiceManager):
        self.service_manager = service_manager

    def prepare(self, router: APIRouter) -> None:
        @router.get("/entities", response_model=EntityListResponse, tags=["entities"])
        def list_entities(req: EntityListRequest = Depends()):
            with tracer.start_as_current_span("EntityRestController.list_entities"):
                return self.service_manager.list_all(req)

        @router.get("/entities/{entity_id}", response_model=EntityDetailResponse, tags=["entities"])
        def get_entity(entity_id: int):
            with tracer.start_as_current_span("EntityRestController.get_entity"):
                return self.service_manager.get(entity_id)
