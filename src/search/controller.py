from fastapi import APIRouter, Depends

from common.logger import tracer
from search.manager import SearchRequest, SearchResponse, SearchServiceManager


class SearchRestController:
    def __init__(self, service_manager: SearchServiceManager):
        self.service_manager = service_manager

    def prepare(self, router: APIRouter) -> None:
        @router.get("/search", response_model=SearchResponse, tags=["search"])
        def search(req: SearchRequest = Depends()):
            with tracer.start_as_current_span("SearchRestController.search"):
                return self.service_manager.search(req)
