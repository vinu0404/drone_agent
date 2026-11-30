"""Hybrid frame search: full-text + vector + object filters, merged with reciprocal-rank fusion.

Three legs, each ranks frame ids independently:
  text   - Postgres full-text on captions (exact words, e.g. "hoodie", "F150")
  vector - cosine similarity of caption embeddings (meaning, e.g. "someone hanging around")
  object - objects parsed from the query ("blue truck" -> label~truck, color=blue) matched
           against the observations table, so a "Ford F150" frame is found by "truck" even
           when its caption never says "truck".
RRF score = sum over legs of 1 / (k + rank). Legs that fail (no embeddings) are skipped and
the response says it is degraded.
"""

from datetime import datetime

from pydantic import Field

from common.data_model import BaseModel
from common.logger import logger, tracer
from common.site import Site
from frames.db_models import FrameFilter, FrameModelService
from frames.manager import FrameServiceManager
from frames.models.schemas import FrameResponse, ObjectClassFilter
from ingest.description_parser import parse_description
from llm.client import LLMClient, LLMUnavailableError

RRF_K = 60
LEG_LIMIT = 100


class SearchRequest(BaseModel):
    q: str = Field(min_length=1, max_length=300)
    mission_id: int | None = None
    start: datetime | None = None
    end: datetime | None = None
    zone: str | None = Field(default=None, max_length=50)
    object_class: ObjectClassFilter | None = None
    limit: int = Field(default=10, ge=1, le=50)


class SearchHit(FrameResponse):
    score: float
    matched_by: list[str]


class SearchResponse(BaseModel):
    query: str
    results: list[SearchHit]
    total_candidates: int
    degraded: bool = False


class SearchServiceManager:
    def __init__(self, frames: FrameModelService, frame_manager: FrameServiceManager, llm: LLMClient, site: Site):
        self.frames, self.frame_manager, self.llm, self.site = frames, frame_manager, llm, site

    def search(self, req: SearchRequest) -> SearchResponse:
        with tracer.start_as_current_span("SearchServiceManager.search"):
            zone = (self.site.resolve_zone(req.zone) or req.zone) if req.zone else None
            base = FrameFilter(req.mission_id, req.start, req.end, zone, req.object_class)
            legs: dict[str, list[int]] = {"text": self.frames.fulltext_ids(req.q, base, LEG_LIMIT)}

            degraded = False
            if self.llm.available:
                try:
                    vec = self.llm.embed([req.q])[0]
                    legs["vector"] = self.frames.vector_ids(vec, base, LEG_LIMIT)
                except LLMUnavailableError:
                    logger.warning("Search running without the vector leg")
                    degraded = True
            else:
                degraded = True

            for obj in parse_description(req.q)[:3]:
                flt = FrameFilter(req.mission_id, req.start, req.end, zone,
                                  req.object_class or obj.object_class,
                                  obj.label if obj.label not in {"vehicle", "person"} else None,
                                  obj.attributes.get("color"))
                legs.setdefault("object", [])
                for fid in self.frames.filtered_ids(flt, LEG_LIMIT):
                    if fid not in legs["object"]:
                        legs["object"].append(fid)

            scores: dict[int, float] = {}
            matched: dict[int, list[str]] = {}
            for leg, ids in legs.items():
                for rank, fid in enumerate(ids, start=1):
                    scores[fid] = scores.get(fid, 0.0) + 1.0 / (RRF_K + rank)
                    matched.setdefault(fid, []).append(leg)
            ranked = sorted(scores, key=lambda fid: scores[fid], reverse=True)[: req.limit]
            rows = self.frames.get_many(ranked)
            hits = [
                SearchHit(**self.frame_manager.to_response(f).model_dump(), score=round(scores[f.id], 5), matched_by=matched[f.id])
                for f in rows
            ]
            return SearchResponse(query=req.q, results=hits, total_candidates=len(scores), degraded=degraded)
