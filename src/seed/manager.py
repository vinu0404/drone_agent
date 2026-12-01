"""Pre-load demo data on a fresh deployment, so visitors can search and chat straight away.

Runs once at startup when SEED_DEMO_DATA is on and there are no missions yet. Everything is produced
by the real pipeline (the same calls the API makes), not inserted by hand.
"""

import asyncio
from datetime import date, datetime
from pathlib import Path

from common.logger import logger
from context.manager import SummaryServiceManager
from missions.manager import MissionServiceManager
from missions.models.request import MissionListRequest, TextMissionCreateRequest, VideoMissionCreateRequest

DEMO_DATE = date(2026, 11, 30)
DEMO_SCENARIO = "day_and_night_patrol.txt"
DEMO_VIDEOS = [  # (bundle, mission name, local start time)
    ("truck_gate", "Truck at main gate (drone video)", "2026-11-30T23:50:00+05:30"),
    ("okutama_1_1_1", "People in the warehouse yard (drone video)", "2026-11-30T10:00:00+05:30"),
]


class SeedServiceManager:
    def __init__(self, missions: MissionServiceManager, summaries: SummaryServiceManager,
                 scenarios_dir: Path, data_dir: Path, llm_available: bool):
        self.missions, self.summaries = missions, summaries
        self.scenarios_dir, self.data_dir, self.llm_available = scenarios_dir, data_dir, llm_available

    async def seed_if_empty(self) -> None:
        try:
            if self.missions.list_all(MissionListRequest(page=1, page_size=1)).pagination.total_count:
                return
            logger.info("Seeding demo data")
            patrol = self.missions.start_text_mission(TextMissionCreateRequest(
                name="Day and night patrol", drone_id="drone-1", start_date=DEMO_DATE, replay_speed=0,
                scenario_text=(self.scenarios_dir / DEMO_SCENARIO).read_text()))
            await self._wait(patrol.id)
            for bundle, name, start in DEMO_VIDEOS:
                if not (self.data_dir / "bundles" / bundle / "manifest.json").is_file():
                    continue
                m = self.missions.start_video_mission(VideoMissionCreateRequest(
                    name=name, drone_id="drone-2", bundle_dir=f"bundles/{bundle}",
                    start_time=datetime.fromisoformat(start), replay_speed=0))
                await self._wait(m.id)
            if self.llm_available:
                await asyncio.to_thread(self.summaries.build, patrol.id)  # summaries need the LLM
            logger.info("Demo data ready")
        except Exception:
            logger.exception("Seeding demo data failed; the app still works without it")

    async def _wait(self, mission_id: int, timeout_s: float = 600) -> None:
        for _ in range(int(timeout_s)):
            if self.missions.get(mission_id).status in ("completed", "failed"):
                return
            await asyncio.sleep(1)
