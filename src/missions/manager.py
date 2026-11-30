from datetime import datetime
from pathlib import Path

from common.data_model import PaginationResponse
from common.errors import NotFoundError
from common.logger import logger, tracer
from common.site import Site
from events.db_models import EventModelService
from exceptions.db import RecordNotFoundException
from ingest.bundle_loader import load_bundle, resolve_bundle_dir
from ingest.scenario_parser import parse_scenario
from missions.db_models import MissionModelService
from missions.models.request import MissionListRequest, MissionLogsRequest, TextMissionCreateRequest, VideoMissionCreateRequest
from missions.models.response import LogLineResponse, LogListResponse, MissionListResponse, MissionResponse
from pipeline.runner import MissionRunner
from rules.models import RuleSet


class MissionNotFoundError(NotFoundError):
    error_code = "MISSION_NOT_FOUND"


class MissionServiceManager:
    def __init__(self, missions: MissionModelService, events: EventModelService, runner: MissionRunner,
                 site: Site, ruleset_provider, data_dir: Path):
        self.missions, self.events, self.runner = missions, events, runner
        self.site, self.ruleset_provider, self.data_dir = site, ruleset_provider, data_dir

    def start_text_mission(self, req: TextMissionCreateRequest) -> MissionResponse:
        with tracer.start_as_current_span("MissionServiceManager.start_text_mission"):
            start = req.start_date or datetime.now(self.site.timezone).date()
            # shortcut: parsing runs on the event loop (fast: ~1 s for the 2 MB limit); move to a
            # worker if scenarios grow.
            timeline = parse_scenario(req.scenario_text, self.site, req.drone_id, start)  # raises SCENARIO_INVALID
            mission = self.missions.create(name=req.name, drone_id=req.drone_id, source="text", replay_speed=req.replay_speed)
            self.runner.start(mission.id, timeline, self._ruleset(), req.replay_speed)
            logger.info("Mission %s started: %s frames, %s telemetry samples", mission.id, len(timeline.frames), len(timeline.telemetry))
            return MissionResponse.model_validate(mission)

    def start_video_mission(self, req: VideoMissionCreateRequest) -> MissionResponse:
        with tracer.start_as_current_span("MissionServiceManager.start_video_mission"):
            path = resolve_bundle_dir(self.data_dir, req.bundle_dir)
            mission = self.missions.create(name=req.name, drone_id=req.drone_id, source="video", replay_speed=req.replay_speed)
            try:
                timeline = load_bundle(path, self.site, req.drone_id, req.start_time, mission_id_prefix=f"m{mission.id}-")
            except Exception:
                self.missions.set_status(mission.id, "failed", error="bundle could not be loaded")
                raise
            self.runner.start(mission.id, timeline, self._ruleset(), req.replay_speed)
            return MissionResponse.model_validate(mission)

    def get(self, mission_id: int) -> MissionResponse:
        with tracer.start_as_current_span("MissionServiceManager.get"):
            try:
                return MissionResponse.model_validate(self.missions.get_by_id(mission_id))
            except RecordNotFoundException as e:
                raise MissionNotFoundError("Mission not found") from e

    def list_all(self, req: MissionListRequest) -> MissionListResponse:
        with tracer.start_as_current_span("MissionServiceManager.list_all"):
            items, total = self.missions.list_all(req)
            return MissionListResponse(
                items=[MissionResponse.model_validate(m) for m in items],
                pagination=PaginationResponse.build(req.page, req.page_size, total),
            )

    def logs(self, mission_id: int, req: MissionLogsRequest) -> LogListResponse:
        with tracer.start_as_current_span("MissionServiceManager.logs"):
            self.get(mission_id)
            items, total = self.events.list_for_mission(mission_id, req.offset, req.page_size)
            return LogListResponse(
                items=[LogLineResponse.model_validate(e) for e in items],
                pagination=PaginationResponse.build(req.page, req.page_size, total),
            )

    def _ruleset(self) -> RuleSet:
        return self.ruleset_provider()

