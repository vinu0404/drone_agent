from typing import Literal

from fastapi import APIRouter, Depends

from common.data_model import PageRequest
from common.logger import tracer
from context.manager import BuildResponse, SummaryListResponse, SummaryServiceManager
from usage.manager import UsageServiceManager


class SummaryRestController:
    def __init__(self, service_manager: SummaryServiceManager, usage: UsageServiceManager):
        self.service_manager, self.usage = service_manager, usage

    def prepare(self, router: APIRouter) -> None:
        @router.post("/missions/{mission_id}/summaries/build", response_model=BuildResponse, tags=["summaries"])
        def build(mission_id: int):
            # sync def: FastAPI runs it in a worker thread, so the LLM calls don't block the event loop
            with tracer.start_as_current_span("SummaryRestController.build"):
                self.usage.consume("ai")
                return self.service_manager.build(mission_id)

        @router.get("/missions/{mission_id}/summaries", response_model=SummaryListResponse, tags=["summaries"])
        def list_summaries(mission_id: int, level: Literal["window", "segment", "mission", "one_line"] | None = None,
                           page: PageRequest = Depends()):
            with tracer.start_as_current_span("SummaryRestController.list_summaries"):
                return self.service_manager.list_summaries(mission_id, level, page)
