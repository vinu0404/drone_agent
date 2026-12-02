"""The security analyst agent (LangChain create_agent on LangGraph, ADR-007).

Bounded context (ADR-006):
- tools return capped results (top-k + totals), never raw tables or frames;
- ContextEditingMiddleware clears old tool outputs once the context grows;
- SummarizationMiddleware compresses older chat turns into a summary;
- ToolCallLimitMiddleware caps tool calls per question;
- conversation state lives in Postgres (checkpointer), so API workers stay stateless.
"""

import uuid
from typing import Literal

from langchain.agents import create_agent
from langchain.agents.middleware import (
    ClearToolUsesEdit,
    ContextEditingMiddleware,
    ModelRetryMiddleware,
    SummarizationMiddleware,
    ToolCallLimitMiddleware,
)
from langchain_core.messages import HumanMessage, ToolMessage
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import Field

from alerts.db_models import AlertModelService
from common.config import Settings
from common.data_model import BaseModel
from common.logger import logger, tracer
from common.site import Site
from frames.db_models import FrameModelService
from llm.client import LLMUnavailableError
from missions.models.request import MissionListRequest

SYSTEM_PROMPT = """You are the security analyst for {site_name}, a property patrolled by a docked drone.
You answer the operator's questions about patrol footage, alerts and drone telemetry.

How to work:
- Always use the tools to get facts. Never answer from memory or guess. If the tools return
  nothing relevant, say clearly that it was not found.
- For a whole-patrol question, start with get_summary(level="mission") if it exists, then drill
  down with search_frames, list_frames, get_alerts, count_objects, find_entities or get_telemetry.
- "How many" questions: use count_objects or the totals that tools return, not by counting rows.
- Use look_at_frame only for visual details the index does not contain.
- Times are local ({timezone}); write them as HH:MM (add the date when it matters).
  Tool time arguments are ISO-8601 with offset, e.g. 2026-11-30T23:58:00+05:30.
- Zones on this property: {zones}.
{mission_context}
Answer format (structured output):
- answer: direct and short, grounded only in tool results.
- citations: the frame_id / alert_id / event values you used (kind + id).
- recommendations: 1-3 concrete next steps for the operator (e.g. "Review frame 14 and dispatch
  the guard to the main gate"). If nothing needs action, say what to keep monitoring."""


class Citation(BaseModel):
    kind: Literal["frame", "alert", "event", "summary"]
    id: int


class AgentAnswer(BaseModel):
    answer: str = Field(description="Direct answer, grounded in tool results")
    citations: list[Citation] = Field(default_factory=list, description="Frames/alerts used as evidence")
    recommendations: list[str] = Field(default_factory=list, description="1-3 concrete next steps")


def checkpoint_serde() -> JsonPlusSerializer:
    """Checkpoint serializer that only revives our own answer types (plus LangGraph's safe built-ins),
    so follow-up turns keep working when LangGraph turns strict msgpack loading on by default."""
    return JsonPlusSerializer(allowed_msgpack_modules=[
        (AgentAnswer.__module__, AgentAnswer.__name__), (Citation.__module__, Citation.__name__),
    ])


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    thread_id: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    mission_id: int | None = None


class ChatResponse(AgentAnswer):
    thread_id: str
    tool_calls: int
    dropped_citations: int = 0
    input_tokens: int = 0  # this turn only; shows the context stays bounded as missions grow
    output_tokens: int = 0


def _psycopg_url(sqlalchemy_url: str) -> str:
    return sqlalchemy_url.replace("postgresql+psycopg://", "postgresql://", 1)


class AgentServiceManager:
    def __init__(self, settings: Settings, site: Site, tools: list, frame_db: FrameModelService,
                 alert_db: AlertModelService, missions):
        self.settings, self.site, self.tools = settings, site, tools
        self.frame_db, self.alert_db, self.missions = frame_db, alert_db, missions
        self._pool: ConnectionPool | None = None
        self._checkpointer: PostgresSaver | None = None

    # ---- lifecycle -----------------------------------------------------------------------
    def start(self) -> None:
        """Open the checkpoint connection pool and create LangGraph's tables if needed."""
        self._pool = ConnectionPool(
            _psycopg_url(self.settings.database_url), min_size=1, max_size=5, open=True,
            kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
            # hosted Postgres (e.g. Neon) suspends when idle; test connections before handing them out
            check=ConnectionPool.check_connection, max_idle=120,
        )
        self._checkpointer = PostgresSaver(self._pool, serde=checkpoint_serde())
        self._checkpointer.setup()

    def stop(self) -> None:
        if self._pool is not None:
            self._pool.close()

    # ---- chat ----------------------------------------------------------------------------
    def chat(self, req: ChatRequest) -> ChatResponse:
        with tracer.start_as_current_span("AgentServiceManager.chat"):
            if not self.settings.openai_api_key:
                raise LLMUnavailableError("Agent needs OPENAI_API_KEY")
            if self._checkpointer is None:
                raise LLMUnavailableError("Agent is not started")
            thread_id = req.thread_id or uuid.uuid4().hex
            agent = self._build_agent(req.mission_id)
            try:
                result = agent.invoke(
                    {"messages": [HumanMessage(content=req.message)]},
                    config={"configurable": {"thread_id": thread_id}, "recursion_limit": 40},
                )
            except Exception as e:  # provider/network errors after the middleware's retries
                logger.error("Agent run failed: %s", e, exc_info=True)
                raise LLMUnavailableError("The analyst agent is unavailable right now") from e
            answer: AgentAnswer | None = result.get("structured_response")
            if answer is None:
                last = result["messages"][-1]
                answer = AgentAnswer(answer=str(getattr(last, "content", "")) or "No answer.")
            tool_calls = _tool_calls_this_turn(result["messages"])
            tokens_in, tokens_out = _tokens_this_turn(result["messages"])
            valid, dropped = self._verify_citations(answer.citations)
            return ChatResponse(answer=answer.answer, citations=valid, recommendations=answer.recommendations[:3],
                                thread_id=thread_id, tool_calls=tool_calls, dropped_citations=dropped,
                                input_tokens=tokens_in, output_tokens=tokens_out)

    def _build_agent(self, mission_id: int | None):
        model = ChatOpenAI(
            model=self.settings.openai_llm_model,
            api_key=self.settings.openai_api_key.get_secret_value(),
            timeout=self.settings.llm_timeout_s,
            max_retries=0,  # ModelRetryMiddleware owns retries
            use_responses_api=True,
            reasoning={"effort": "low"},
        )
        middleware = [
            ContextEditingMiddleware(edits=[ClearToolUsesEdit(trigger=6000, keep=4)]),
            SummarizationMiddleware(model=model, trigger=("tokens", self.settings.agent_history_max_tokens),
                                    keep=("messages", 12)),
            ToolCallLimitMiddleware(run_limit=self.settings.agent_max_tool_calls, exit_behavior="continue"),
            ModelRetryMiddleware(max_retries=self.settings.llm_max_retries),
        ]
        return create_agent(model=model, tools=self.tools, system_prompt=self._system_prompt(mission_id),
                            middleware=middleware, response_format=AgentAnswer, checkpointer=self._checkpointer)

    def _system_prompt(self, mission_id: int | None) -> str:
        context = ""
        if mission_id is not None:
            try:
                m = self.missions.get(mission_id)
                context = (f"- The operator is looking at mission {m.id} ('{m.name}', drone {m.drone_id}, "
                           f"status {m.status}). Use mission_id={m.id} unless they ask about other missions.\n")
            except Exception:
                context = f"- Mission {mission_id} was requested but does not exist.\n"
        # Name every mission (capped) so a question about another one ("the truck drone video") is routed to it
        # instead of being answered from the mission the operator happens to be viewing.
        recent = self.missions.list_all(MissionListRequest(page=1, page_size=20)).items
        if recent:
            listing = "; ".join(f"{m.id}: '{m.name}' ({m.source})" for m in recent)
            context += (f"- Missions on record (id: name (text patrol or drone video)): {listing}. If the question "
                        f"names a different mission than the one above, use that mission's id.\n")
        zones = ", ".join(f"{z.name} (id {z.id}{', restricted' if z.restricted else ''})" for z in self.site.zones)
        return SYSTEM_PROMPT.format(site_name=self.site.name, timezone=self.site.timezone.key, zones=zones,
                                    mission_context=context)

    def _verify_citations(self, citations: list[Citation]) -> tuple[list[Citation], int]:
        """Keep only citations that point at real rows (the model must not invent evidence)."""
        frames = {c.id for c in citations if c.kind == "frame"}
        alerts = {c.id for c in citations if c.kind == "alert"}
        ok_frames = {f.id for f in self.frame_db.get_many(sorted(frames))}
        ok_alerts = self.alert_db.existing_ids(sorted(alerts))
        valid, seen = [], set()
        for c in citations:
            key = (c.kind, c.id)
            if key in seen:
                continue
            seen.add(key)
            if (c.kind == "frame" and c.id in ok_frames) or (c.kind == "alert" and c.id in ok_alerts) \
                    or c.kind in ("event", "summary"):
                valid.append(c)
        return valid, len(citations) - len(valid)


def _tool_calls_this_turn(messages) -> int:
    last_human = max((i for i, m in enumerate(messages) if isinstance(m, HumanMessage)), default=-1)
    return sum(1 for m in messages[last_human + 1 :] if isinstance(m, ToolMessage))


def _tokens_this_turn(messages) -> tuple[int, int]:
    last_human = max((i for i, m in enumerate(messages) if isinstance(m, HumanMessage)), default=-1)
    tin = tout = 0
    for m in messages[last_human + 1 :]:
        usage = getattr(m, "usage_metadata", None) or {}
        tin += usage.get("input_tokens", 0)
        tout += usage.get("output_tokens", 0)
    return tin, tout
