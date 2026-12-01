"""FastAPI entry point: wiring (constructor injection), lifespan, health checks."""

import asyncio
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

from fastapi import APIRouter, FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from agent.controller import AgentRestController
from agent.manager import AgentServiceManager
from agent.tools import build_tools
from alerts.controller import AlertRestController
from alerts.db_models import AlertModelService
from alerts.manager import AlertServiceManager
from common.config import Settings, get_settings
from common.errors import error_body, register_error_handlers
from common.logger import CorrelationIdMiddleware, configure_logging, logger
from common.site import load_site
from context.controller import SummaryRestController
from context.db_models import SummaryModelService
from context.manager import SummaryServiceManager
from dashboard.controller import DashboardController
from database.manager import DatabaseServiceManager
from events.db_models import EventModelService
from frames.controller import FrameRestController
from frames.db_models import FrameModelService
from frames.manager import FrameServiceManager
from llm.client import LLMClient
from missions.controller import MissionRestController
from missions.db_models import MissionModelService
from missions.manager import MissionServiceManager
from pipeline.bus import EventBus
from pipeline.controller import StreamRestController
from pipeline.runner import EmbeddingIndexer, MissionRunner
from pipeline.unit_of_work import FrameWriter
from rules.controller import RuleRestController
from rules.engine import load_rules
from rules.generator import RuleGenerator
from search.controller import SearchRestController
from search.manager import SearchServiceManager
from telemetry.db_models import TelemetryModelService
from tracking.controller import EntityRestController
from tracking.db_models import TrackingModelService
from tracking.manager import EntityServiceManager
from usage.db_models import UsageModelService
from usage.manager import UsageServiceManager
from seed.manager import SeedServiceManager


class AppContainer:
    """Builds every service once. Nothing here is a global: tests build their own."""

    def __init__(self, settings: Settings, llm: LLMClient | None = None):
        self.settings = settings
        self.site = load_site(settings.site_config_path)
        self.ruleset = load_rules(settings.rules_path)  # fail fast on a bad rules file
        self.db = DatabaseServiceManager(settings.database_url, settings.db_pool_size, settings.db_connect_timeout_s)
        self.llm = llm or LLMClient(settings)  # tests pass a fake
        self.bus = EventBus()

        self.mission_db = MissionModelService(self.db)
        self.event_db = EventModelService(self.db)
        self.frame_db = FrameModelService(self.db)
        self.alert_db = AlertModelService(self.db)
        self.tracking_db = TrackingModelService(self.db)
        self.telemetry_db = TelemetryModelService(self.db)

        self.writer = FrameWriter(self.db, self.site)
        self.indexer = EmbeddingIndexer(self.frame_db, self.llm, settings.embed_batch_size)
        self.runner = MissionRunner(self.writer, self.mission_db, self.indexer, self.bus, self.site,
                                    timedelta(seconds=settings.text_track_max_gap_s))

        self.missions = MissionServiceManager(self.mission_db, self.event_db, self.runner, self.site,
                                              lambda: self.ruleset, settings.data_dir)
        self.alerts = AlertServiceManager(self.alert_db)
        self.frames = FrameServiceManager(self.frame_db, self.site, settings.data_dir)
        self.search = SearchServiceManager(self.frame_db, self.frames, self.llm, self.site)
        self.entities = EntityServiceManager(self.tracking_db)
        self.summaries = SummaryServiceManager(SummaryModelService(self.db), self.event_db, self.alert_db,
                                               self.missions, self.llm, self.site, settings.summary_window_s)
        self.rule_generator = RuleGenerator(self.llm, self.site)
        tools = build_tools(site=self.site, missions=self.missions, frames=self.frames, frame_db=self.frame_db,
                            search=self.search, alerts=self.alerts, entities=self.entities, summaries=self.summaries,
                            telemetry=self.telemetry_db, llm=self.llm, max_rows=settings.agent_tool_result_limit)
        self.agent = AgentServiceManager(settings, self.site, tools, self.frame_db, self.alert_db, self.missions)
        self.usage = UsageServiceManager(UsageModelService(self.db), settings.daily_ai_limit, settings.daily_mission_limit)

    def register(self, router: APIRouter) -> None:
        MissionRestController(self.missions, self.usage).prepare(router)
        AlertRestController(self.alerts).prepare(router)
        FrameRestController(self.frames).prepare(router)
        SearchRestController(self.search).prepare(router)
        EntityRestController(self.entities).prepare(router)
        StreamRestController(self.bus).prepare(router)
        SummaryRestController(self.summaries, self.usage).prepare(router)
        RuleRestController(self.rule_generator, lambda: self.ruleset, self.usage).prepare(router)
        AgentRestController(self.agent, self.usage).prepare(router)

    def db_ok(self) -> bool:
        try:
            with self.db.postgres_db_service().engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return True
        except Exception:
            logger.warning("Readiness check: database unreachable", exc_info=True)
            return False


def create_app(settings: Settings | None = None, llm: LLMClient | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_format)
    container = AppContainer(settings, llm)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        interrupted = container.mission_db.mark_interrupted_runs_failed()
        if interrupted:
            logger.warning("Marked %s interrupted missions as failed", interrupted)
        container.agent.start()
        seeding = None
        if settings.seed_demo_data:
            seeder = SeedServiceManager(container.missions, container.summaries, Path("scenarios"),
                                        settings.data_dir, container.llm.available)
            seeding = asyncio.create_task(seeder.seed_if_empty())
        logger.info("Drone Security Analyst Agent ready (site: %s, %s rules)", container.site.name, len(container.ruleset.rules))
        yield
        if seeding and not seeding.done():
            seeding.cancel()
        await container.runner.shutdown()
        container.agent.stop()
        container.db.dispose()

    app = FastAPI(title="Drone Security Analyst Agent", version="1.0.0", lifespan=lifespan)
    app.state.container = container
    app.add_middleware(CorrelationIdMiddleware)
    register_error_handlers(app)

    @app.get("/health", tags=["health"])
    def health():
        return {"status": "ok"}

    @app.get("/ready", tags=["health"])
    def ready():
        if not container.db_ok():
            return JSONResponse(status_code=503, content=error_body("Database unreachable", "NOT_READY"))
        return {"status": "ready", "db": "ok"}

    router = APIRouter(prefix="/api/v1")
    container.register(router)
    app.include_router(router)

    ui = APIRouter()
    DashboardController(container, Path("scenarios")).prepare(ui)
    app.include_router(ui)
    app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "dashboard" / "static")), name="static")
    return app


app = create_app()
