"""Replays a mission on its own clock and runs every frame/telemetry sample through the
unit of work. Live updates go to the event bus after each commit."""

import asyncio
from datetime import timedelta

from common.logger import logger, tracer
from common.site import Site
from frames.db_models import FrameModelService
from llm.client import LLMClient, LLMUnavailableError
from missions.db_models import MissionModelService
from pipeline.bus import EventBus
from pipeline.models import FrameObservation, MissionTimeline, TelemetrySample
from pipeline.unit_of_work import FrameWriter, ProcessResult
from rules.engine import RuleEngine
from rules.models import RuleSet
from tracking.text_tracker import TextTracker


class EmbeddingIndexer:
    """Fills frames.caption_embedding (derived data). Failures only degrade search."""

    def __init__(self, frames: FrameModelService, llm: LLMClient, batch_size: int):
        self.frames, self.llm, self.batch_size = frames, llm, batch_size

    def index_mission(self, mission_id: int) -> int:
        if not self.llm.available:
            return 0
        done = 0
        while True:
            batch = self.frames.without_embedding(mission_id, self.batch_size)
            if not batch:
                return done
            try:
                vectors = self.llm.embed([caption for _, caption in batch])
            except LLMUnavailableError:
                logger.warning("Embeddings unavailable; mission %s keeps %s frames without vectors", mission_id, len(batch))
                return done
            self.frames.set_embeddings([(fid, vec) for (fid, _), vec in zip(batch, vectors, strict=True)])
            done += len(batch)


class MissionRunner:
    def __init__(self, writer: FrameWriter, missions: MissionModelService, indexer: EmbeddingIndexer,
                 bus: EventBus, site: Site, track_gap: timedelta, max_sleep_s: float = 3.0):
        self.writer, self.missions, self.indexer, self.bus = writer, missions, indexer, bus
        self.site, self.track_gap, self.max_sleep_s = site, track_gap, max_sleep_s
        self._tasks: set[asyncio.Task] = set()

    def start(self, mission_id: int, timeline: MissionTimeline, ruleset: RuleSet, speed: float) -> asyncio.Task:
        task = asyncio.create_task(self.run(mission_id, timeline, ruleset, speed), name=f"mission-{mission_id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def run(self, mission_id: int, timeline: MissionTimeline, ruleset: RuleSet, speed: float) -> None:
        """speed = mission seconds per wall second (0 = as fast as possible).
        Idle gaps longer than max_sleep_s of wall time are compressed so a demo never stalls."""
        loop = asyncio.get_running_loop()
        engine = RuleEngine(ruleset, self.site)
        tracker = TextTracker(key_prefix=f"m{mission_id}-", max_gap=self.track_gap)
        items: list[TelemetrySample | FrameObservation] = sorted(
            [*timeline.telemetry, *timeline.frames], key=lambda x: (x.ts, isinstance(x, FrameObservation))
        )
        with tracer.start_as_current_span("MissionRunner.run"):
            await loop.run_in_executor(None, self.missions.set_status, mission_id, "running")
            self.bus.publish(mission_id, "mission", {"status": "running"})
            frames_done = 0
            last_telemetry: TelemetrySample | None = None
            prev_ts = None
            try:
                for item in items:
                    if speed > 0 and prev_ts is not None:
                        delay = (item.ts - prev_ts).total_seconds() / speed
                        if delay > 0:
                            await asyncio.sleep(min(delay, self.max_sleep_s))
                    prev_ts = item.ts
                    if isinstance(item, TelemetrySample):
                        last_telemetry = item
                        result = await loop.run_in_executor(None, self.writer.process_telemetry, mission_id, item, engine)
                    else:
                        result = await loop.run_in_executor(
                            None, self.writer.process_frame, mission_id, timeline.drone_id, item, tracker, engine, last_telemetry
                        )
                        frames_done += 1
                        if frames_done % self.indexer.batch_size == 0:
                            await loop.run_in_executor(None, self.indexer.index_mission, mission_id)
                    self._publish(mission_id, result)
                for log in await loop.run_in_executor(None, self.writer.close_all, mission_id, tracker):
                    self.bus.publish(mission_id, "log", log)
                await loop.run_in_executor(None, self.indexer.index_mission, mission_id)
                await loop.run_in_executor(None, lambda: self.missions.set_status(mission_id, "completed", frame_count=frames_done))
                self.bus.publish(mission_id, "mission", {"status": "completed", "frame_count": frames_done})
                logger.info("Mission %s completed: %s frames", mission_id, frames_done)
            except asyncio.CancelledError:
                await loop.run_in_executor(None, lambda: self.missions.set_status(mission_id, "failed", error="cancelled", frame_count=frames_done))
                raise
            except Exception as e:  # the mission fails; the API keeps running
                logger.error("Mission %s failed: %s", mission_id, e, exc_info=True)
                await loop.run_in_executor(
                    None, lambda: self.missions.set_status(mission_id, "failed", error=f"{type(e).__name__}: processing failed", frame_count=frames_done)
                )
                self.bus.publish(mission_id, "mission", {"status": "failed"})

    def _publish(self, mission_id: int, result: ProcessResult) -> None:
        if result.telemetry:
            self.bus.publish(mission_id, "telemetry", result.telemetry)
        if result.frame:
            self.bus.publish(mission_id, "frame", result.frame)
        for log in result.logs:
            self.bus.publish(mission_id, "log", log)
        for alert in result.alerts:
            self.bus.publish(mission_id, "alert", alert)

    async def shutdown(self) -> None:
        for t in list(self._tasks):
            t.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
