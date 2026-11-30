from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse

from common.logger import tracer
from frames.manager import FrameServiceManager
from frames.models.schemas import FrameListRequest, FrameListResponse, FrameResponse


class FrameRestController:
    def __init__(self, service_manager: FrameServiceManager):
        self.service_manager = service_manager

    def prepare(self, router: APIRouter) -> None:
        @router.get("/frames", response_model=FrameListResponse, tags=["frames"])
        def list_frames(req: FrameListRequest = Depends()):
            with tracer.start_as_current_span("FrameRestController.list_frames"):
                return self.service_manager.list_all(req)

        @router.get("/frames/{frame_id}", response_model=FrameResponse, tags=["frames"])
        def get_frame(frame_id: int):
            with tracer.start_as_current_span("FrameRestController.get_frame"):
                return self.service_manager.get(frame_id)

        @router.get("/frames/{frame_id}/image", tags=["frames"], response_class=FileResponse)
        def frame_image(frame_id: int):
            with tracer.start_as_current_span("FrameRestController.frame_image"):
                return FileResponse(self.service_manager.image_path(frame_id), media_type="image/jpeg")
