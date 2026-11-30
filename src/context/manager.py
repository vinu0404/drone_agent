"""Context management: the summary pyramid.

    window  (1 min of mission time)  <- built from that minute's events and alerts
    segment (10 windows)             <- built from window summaries
    mission                          <- built from segment summaries (chunked again if long)
    one_line                         <- one sentence from the mission summary (video summary)

Each window is summarised once and never again (unique (mission, level, start)), so the cost
of keeping summaries grows linearly with mission length, and any question about a long
mission can start from a summary that fits a fixed token budget (ADR-006).
"""

from datetime import datetime, timedelta

from pydantic import Field

from alerts.db_models import AlertModelService
from common.data_model import BaseModel, PageRequest, PaginationResponse
from common.errors import ConflictError
from common.logger import logger, tracer
from common.site import Site
from common.timeutil import hhmm
from context.checker import check_summary
from context.db_models import Summary, SummaryModelService
from events.db_models import EventModelService
from llm.client import LLMClient
from missions.manager import MissionServiceManager

MAX_EVENTS_PER_WINDOW = 150
SEGMENT_SIZE = 10
MAX_ROLLUP_INPUTS = 20

WINDOW_PROMPT = """You write the security log summary for one minute of a drone patrol.
Lines starting with "ALERT [severity]" are alerts raised by the security rules; every other line
is an ordinary sighting and must never be called an alert.
Use ONLY the lines given. Keep the exact times (HH:MM), zone names and object descriptions.
Write 1-3 plain sentences, alerts first (say the severity in words, without the bracket tags).
Never guess at intent and never add objects or places."""

ROLLUP_PROMPT = """You combine consecutive drone-patrol summaries (each starts with its time) into one summary.
Use ONLY what the summaries say; keep times, zone names and object descriptions exact.
Only events the summaries call alerts are alerts. Never call an ordinary sighting an alert.
Order: alerts first in time order, then repeat visitors, then routine activity in one sentence.
Plain prose, no bracket tags, at most {max_sentences} sentences."""

ONE_LINE_PROMPT = """Write ONE sentence (max 30 words) summarising this drone patrol for a property owner.
Use only facts from the summary."""


class SummaryText(BaseModel):
    summary: str = Field(description="The summary text")


class SummaryResponse(BaseModel):
    id: int
    level: str
    start_ts: datetime
    end_ts: datetime
    text: str
    event_ids: list[int]
    verified: bool


class SummaryListResponse(BaseModel):
    items: list[SummaryResponse]
    pagination: PaginationResponse


class BuildResponse(BaseModel):
    windows_built: int
    mission_summary: str
    one_line: str


class SummaryServiceManager:
    def __init__(self, summaries: SummaryModelService, events: EventModelService, alerts: AlertModelService,
                 missions: MissionServiceManager, llm: LLMClient, site: Site, window_s: int):
        self.summaries, self.events, self.alerts, self.missions = summaries, events, alerts, missions
        self.llm, self.site, self.window = llm, site, timedelta(seconds=window_s)

    def list_summaries(self, mission_id: int, level: str | None, page: PageRequest) -> SummaryListResponse:
        with tracer.start_as_current_span("SummaryServiceManager.list"):
            self.missions.get(mission_id)
            rows, total = self.summaries.page_for_mission(mission_id, level, page.offset, page.page_size)
            return SummaryListResponse(items=[SummaryResponse.model_validate(s) for s in rows],
                                       pagination=PaginationResponse.build(page.page, page.page_size, total))

    def build(self, mission_id: int) -> BuildResponse:
        with tracer.start_as_current_span("SummaryServiceManager.build"):
            mission = self.missions.get(mission_id)
            if mission.status != "completed":
                raise ConflictError("Mission must be completed before it is summarised", error_code="MISSION_NOT_COMPLETED")
            first, last = self.events.time_span(mission_id)
            if first is None:
                one = "Patrol completed with no activity recorded."
                return BuildResponse(windows_built=0, mission_summary=one, one_line=one)

            built = self._build_windows(mission_id, first, last)
            windows = self.summaries.list_for_mission(mission_id, "window")
            segments = self._rollup(mission_id, "segment", windows, SEGMENT_SIZE, max_sentences=4)
            mission_text, mission_ids = self._mission_level(mission_id, segments)
            one_line = self._one_line(mission_id, mission_text, first, last, mission_ids)
            return BuildResponse(windows_built=built, mission_summary=mission_text, one_line=one_line)

    # ---- levels --------------------------------------------------------------------------
    def _build_windows(self, mission_id: int, first: datetime, last: datetime) -> int:
        done = self.summaries.existing_starts(mission_id, "window")
        start = first.replace(second=0, microsecond=0)
        built = 0
        while start <= last:
            end = start + self.window
            if start not in done:
                events, _ = self.events.list_for_mission(mission_id, 0, MAX_EVENTS_PER_WINDOW + 1, start, end)
                alerts = self.alerts.in_range(mission_id, start, end)
                if events or alerts:
                    self._summarise_window(mission_id, start, end, events, alerts)
                    built += 1
            start = end
        return built

    def _summarise_window(self, mission_id, start, end, events, alerts) -> None:
        lines = [f"ALERT [{a.severity}] {a.message}" for a in alerts]
        lines += [e.message for e in events[:MAX_EVENTS_PER_WINDOW]]
        if len(events) > MAX_EVENTS_PER_WINDOW:
            lines.append("(more events in this minute were not listed)")
        user = f"Minute starting {hhmm(start, self.site.timezone)}.\nEvents:\n" + "\n".join(f"- {l}" for l in lines)
        text, verified, usage = self._generate(WINDOW_PROMPT, user)
        self.summaries.upsert(mission_id=mission_id, level="window", start_ts=start, end_ts=end, text=text,
                              event_ids=[e.id for e in events], verified=verified, model=self.llm.chat_model, **usage)

    def _rollup(self, mission_id: int, level: str, children: list[Summary], size: int, max_sentences: int) -> list[Summary]:
        out = []
        for i in range(0, len(children), size):
            group = children[i : i + size]
            ids = sorted({eid for c in group for eid in c.event_ids})
            user = "\n".join(f"- [{self._stamp(c.start_ts)}] {c.text}" for c in group)
            text, verified, usage = self._generate(ROLLUP_PROMPT.format(max_sentences=max_sentences), user)
            out.append(self.summaries.upsert(mission_id=mission_id, level=level, start_ts=group[0].start_ts,
                                             end_ts=group[-1].end_ts, text=text, event_ids=ids, verified=verified,
                                             model=self.llm.chat_model, **usage))
        return out

    def _mission_level(self, mission_id: int, segments: list[Summary]) -> tuple[str, list[int]]:
        level_inputs = segments
        while len(level_inputs) > MAX_ROLLUP_INPUTS:  # very long missions: chunk again
            level_inputs = self._rollup(mission_id, "segment", level_inputs, MAX_ROLLUP_INPUTS, max_sentences=5)
        ids = sorted({eid for s in level_inputs for eid in s.event_ids})
        user = "\n".join(f"- [{self._stamp(s.start_ts)} to {self._stamp(s.end_ts)}] {s.text}" for s in level_inputs)
        text, verified, usage = self._generate(ROLLUP_PROMPT.format(max_sentences=6), user)
        self.summaries.upsert(mission_id=mission_id, level="mission", start_ts=level_inputs[0].start_ts,
                              end_ts=level_inputs[-1].end_ts, text=text, event_ids=ids, verified=verified,
                              model=self.llm.chat_model, **usage)
        return text, ids

    def _one_line(self, mission_id: int, mission_text: str, first: datetime, last: datetime, ids: list[int]) -> str:
        text, verified, usage = self._generate(ONE_LINE_PROMPT, mission_text)
        self.summaries.upsert(mission_id=mission_id, level="one_line", start_ts=first, end_ts=last, text=text,
                              event_ids=[], verified=verified, model=self.llm.chat_model, **usage)
        return text

    # ---- helpers -------------------------------------------------------------------------
    def _stamp(self, ts: datetime) -> str:
        """Date + time, so rollups order events correctly across midnight."""
        return ts.astimezone(self.site.timezone).strftime("%d %b %H:%M")

    def _generate(self, system: str, user: str) -> tuple[str, bool, dict]:
        """One LLM call, checked against its own input; one retry with the checker's feedback,
        else stored with verified=False."""
        parsed, usage = self.llm.structured(system, user, SummaryText)
        problems = check_summary(parsed.summary, user, self.site)
        if problems:
            logger.warning("Summary failed check (%s); retrying once", problems)
            retry_user = f"{user}\n\nYour previous summary was rejected: {'; '.join(problems)}. Fix it."
            parsed, usage2 = self.llm.structured(system, retry_user, SummaryText)
            usage = {k: (usage.get(k) or 0) + (usage2.get(k) or 0) for k in ("input_tokens", "output_tokens")}
            problems = check_summary(parsed.summary, user, self.site)
        return parsed.summary.strip(), not problems, usage
