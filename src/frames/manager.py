from pathlib import Path

from common.data_model import PaginationResponse
from common.errors import NotFoundError
from common.logger import tracer
from common.site import Site
from exceptions.db import RecordNotFoundException
from frames.db_models import Frame, FrameFilter, FrameModelService
from frames.models.schemas import FrameListRequest, FrameListResponse, FrameResponse, ObjectResponse


class FrameNotFoundError(NotFoundError):
    error_code = "FRAME_NOT_FOUND"


class FrameServiceManager:
    def __init__(self, frames: FrameModelService, site: Site, data_dir: Path):
        self.frames, self.site, self.data_dir = frames, site, data_dir

    def to_response(self, f: Frame) -> FrameResponse:
        return FrameResponse(
            id=f.id, mission_id=f.mission_id, frame_no=f.frame_no, ts=f.ts, zone=f.zone,
            zone_name=self.site.zone_name(f.zone), caption=f.caption, source=f.source,
            image_url=f"/api/v1/frames/{f.id}/image" if f.image_path else None,
            lat=f.lat, lon=f.lon, alt_m=f.alt_m,
            objects=[ObjectResponse.model_validate(o) for o in f.observations],
        )

    def list_all(self, req: FrameListRequest) -> FrameListResponse:
        with tracer.start_as_current_span("FrameServiceManager.list_all"):
            flt = FrameFilter(req.mission_id, req.start, req.end, self._zone(req.zone), req.object_class, req.label, req.color)
            rows, total = self.frames.list_filtered(flt, req.offset, req.page_size)
            return FrameListResponse(
                items=[self.to_response(f) for f in rows],
                pagination=PaginationResponse.build(req.page, req.page_size, total),
            )

    def get(self, frame_id: int) -> FrameResponse:
        with tracer.start_as_current_span("FrameServiceManager.get"):
            return self.to_response(self._get_row(frame_id))

    def image_path(self, frame_id: int) -> Path:
        with tracer.start_as_current_span("FrameServiceManager.image_path"):
            row = self._get_row(frame_id)
            if not row.image_path:
                raise NotFoundError("This frame has no image", error_code="IMAGE_NOT_FOUND")
            path = Path(row.image_path).resolve()
            base = self.data_dir.resolve()
            if base not in path.parents or not path.is_file():
                raise NotFoundError("Image file not available", error_code="IMAGE_NOT_FOUND")
            return path

    def _get_row(self, frame_id: int) -> Frame:
        try:
            return self.frames.get_by_id(frame_id)
        except RecordNotFoundException as e:
            raise FrameNotFoundError("Frame not found") from e

    def _zone(self, zone: str | None) -> str | None:
        """Accept a zone id or any alias ('gate' -> main_gate)."""
        if not zone:
            return None
        return self.site.resolve_zone(zone) or zone
