from fastapi import APIRouter, Depends, status

from common.logger import tracer
from missions.manager import MissionServiceManager
from missions.models.request import MissionListRequest, MissionLogsRequest, TextMissionCreateRequest, VideoMissionCreateRequest
from missions.models.response import LogListResponse, MissionListResponse, MissionResponse
from usage.manager import UsageServiceManager


class MissionRestController:
    """HTTP only. Errors are AppErrors raised by the manager and rendered by the global handlers."""

    def __init__(self, service_manager: MissionServiceManager, usage: UsageServiceManager):
        self.service_manager, self.usage = service_manager, usage

    def prepare(self, router: APIRouter) -> None:
        @router.post("/missions", response_model=MissionResponse, status_code=status.HTTP_202_ACCEPTED, tags=["missions"])
        async def start_text_mission(payload: TextMissionCreateRequest):
            # async so the background replay task is created on the running event loop
            with tracer.start_as_current_span("MissionRestController.start_text_mission"):
                self.usage.consume("missions")
                return self.service_manager.start_text_mission(payload)

        @router.post("/missions/video", response_model=MissionResponse, status_code=status.HTTP_202_ACCEPTED, tags=["missions"])
        async def start_video_mission(payload: VideoMissionCreateRequest):
            with tracer.start_as_current_span("MissionRestController.start_video_mission"):
                self.usage.consume("missions")
                return self.service_manager.start_video_mission(payload)

        @router.get("/missions", response_model=MissionListResponse, tags=["missions"])
        def list_missions(req: MissionListRequest = Depends()):
            with tracer.start_as_current_span("MissionRestController.list_missions"):
                return self.service_manager.list_all(req)

        @router.get("/missions/{mission_id}", response_model=MissionResponse, tags=["missions"])
        def get_mission(mission_id: int):
            with tracer.start_as_current_span("MissionRestController.get_mission"):
                return self.service_manager.get(mission_id)

        @router.get("/missions/{mission_id}/logs", response_model=LogListResponse, tags=["missions"])
        def mission_logs(mission_id: int, req: MissionLogsRequest = Depends()):
            with tracer.start_as_current_span("MissionRestController.mission_logs"):
                return self.service_manager.logs(mission_id, req)
