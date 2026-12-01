"""Agent tools. Each tool has a narrow purpose, validates its arguments, calls a manager (never
raw SQL) and returns compact JSON capped at `limit` rows plus totals, so tool output, and
with it the LLM context, stays bounded however long the mission is (ADR-006)."""

import functools
import json
from datetime import datetime
from typing import Literal

from langchain.tools import tool
from pydantic import ValidationError

from alerts.manager import AlertServiceManager
from alerts.models.schemas import AlertListRequest
from common.data_model import PageRequest
from common.errors import AppError
from common.site import Site
from common.timeutil import hhmm
from context.manager import SummaryServiceManager
from frames.db_models import FrameModelService
from frames.manager import FrameServiceManager
from frames.models.schemas import FrameListRequest
from llm.client import LLMClient
from missions.manager import MissionServiceManager
from missions.models.request import MissionListRequest
from search.manager import SearchRequest, SearchServiceManager
from telemetry.db_models import TelemetryModelService
from tracking.manager import EntityListRequest, EntityServiceManager


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    ts = datetime.fromisoformat(value)
    if ts.tzinfo is None:
        raise ValueError(f"time '{value}' needs a UTC offset, e.g. 2026-11-30T23:58:00+05:30")
    return ts


def _dump(obj) -> str:
    return json.dumps(obj, default=str, ensure_ascii=False)


def build_tools(*, site: Site, missions: MissionServiceManager, frames: FrameServiceManager, frame_db: FrameModelService,
                search: SearchServiceManager, alerts: AlertServiceManager, entities: EntityServiceManager,
                summaries: SummaryServiceManager, telemetry: TelemetryModelService, llm: LLMClient, max_rows: int):
    tz = site.timezone

    def cap(limit: int) -> int:
        return max(1, min(int(limit), max_rows))

    def frame_brief(f) -> dict:
        return {"frame_id": f.id, "mission_id": f.mission_id, "time": hhmm(f.ts, tz), "ts": f.ts.isoformat(),
                "zone": site.zone_name(f.zone), "caption": f.caption,
                "objects": [{"label": o.label, "class": o.object_class, "attributes": o.attributes, "track": o.track_key}
                            for o in f.objects][:10]}

    def guarded(fn):
        """Turn bad arguments and app errors into a message the model can act on."""
        @functools.wraps(fn)  # keeps the signature and docstring the tool schema is built from
        def wrapper(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except (ValueError, ValidationError) as e:
                return _dump({"error": f"invalid arguments: {e}"})
            except AppError as e:
                return _dump({"error": e.message, "error_code": e.error_code})
        return wrapper

    @tool
    @guarded
    def list_missions(limit: int = 10) -> str:
        """List recent patrol missions (id, name, drone, status, frame count). Use to find mission ids."""
        page = missions.list_all(MissionListRequest(page=1, page_size=cap(limit)))
        return _dump({"total": page.pagination.total_count, "missions": [
            {"mission_id": m.id, "name": m.name, "drone_id": m.drone_id, "status": m.status,
             "frames": m.frame_count, "source": m.source} for m in page.items]})

    @tool
    @guarded
    def search_frames(query: str, mission_id: int | None = None, zone: str | None = None,
                      object_class: Literal["person", "vehicle", "animal", "other"] | None = None,
                      start: str | None = None, end: str | None = None, limit: int = 8) -> str:
        """Find frames by meaning or words, e.g. 'person climbing the fence', 'blue pickup truck'.
        Ranked best first. start/end are ISO-8601 with offset."""
        res = search.search(SearchRequest(q=query, mission_id=mission_id, zone=zone, object_class=object_class,
                                          start=_parse_time(start), end=_parse_time(end), limit=cap(limit)))
        return _dump({"candidates": res.total_candidates, "degraded": res.degraded,
                      "frames": [{**frame_brief(h), "matched_by": h.matched_by} for h in res.results]})

    @tool
    @guarded
    def list_frames(mission_id: int | None = None, object_class: Literal["person", "vehicle", "animal", "other"] | None = None,
                    label: str | None = None, color: str | None = None, zone: str | None = None,
                    start: str | None = None, end: str | None = None, limit: int = 15) -> str:
        """Exact filter over the frame index in time order, e.g. all frames with a truck (label='truck'),
        all frames with people at the gate. Returns the total count and the first `limit` frames."""
        page = frames.list_all(FrameListRequest(page=1, page_size=cap(limit), mission_id=mission_id,
                                                object_class=object_class, label=label, color=color, zone=zone,
                                                start=_parse_time(start), end=_parse_time(end)))
        return _dump({"total_frames": page.pagination.total_count, "frames": [frame_brief(f) for f in page.items]})

    @tool
    @guarded
    def get_alerts(mission_id: int | None = None, rule_id: str | None = None,
                   severity: Literal["low", "medium", "high", "critical"] | None = None,
                   start: str | None = None, end: str | None = None, limit: int = 15) -> str:
        """Security and drone-safety alerts, newest first. rule_id examples: loitering,
        restricted_zone_entry, night_activity, repeated_vehicle, low_battery, gps_lost."""
        page = alerts.list_all(AlertListRequest(page=1, page_size=cap(limit), mission_id=mission_id, rule_id=rule_id,
                                                severity=severity, start=_parse_time(start), end=_parse_time(end)))
        return _dump({"total_alerts": page.pagination.total_count, "alerts": [
            {"alert_id": a.id, "time": hhmm(a.ts, tz), "ts": a.ts.isoformat(), "rule": a.rule_id, "severity": a.severity,
             "message": a.message, "frame_id": a.frame_id, "entity_id": a.entity_id, "status": a.status} for a in page.items]})

    @tool
    @guarded
    def count_objects(group_by: Literal["object_class", "label", "zone", "color", "hour"], mission_id: int | None = None,
                      object_class: Literal["person", "vehicle", "animal", "other"] | None = None,
                      start: str | None = None, end: str | None = None) -> str:
        """Counts for 'how many' questions. Per group: distinct_objects (a re-identified vehicle or person
        counts once even if it came back), visits (separate appearances) and sightings (frames)."""
        rows = frame_db.count_observations(mission_id, group_by, object_class, _parse_time(start), _parse_time(end), max_rows)
        out = []
        for value, identities, tracks, sightings in rows:
            if group_by == "hour" and value is not None:
                value = value.astimezone(tz).strftime("%Y-%m-%d %H:00")
            elif group_by == "zone":
                value = site.zone_name(value)
            out.append({"group": value, "distinct_objects": identities, "visits": tracks, "sightings": sightings})
        return _dump({"group_by": group_by, "counts": out})

    @tool
    @guarded
    def find_entities(description: str = "", mission_id: int | None = None,
                      object_class: Literal["person", "vehicle"] | None = None,
                      min_visits: int | None = None, limit: int = 10) -> str:
        """People/vehicles re-identified across visits. description filters by words in the name,
        e.g. 'blue ford'. With mission_id, visit counts are for that mission only (use this for
        'today'/'this patrol' questions); without it they are all-time. min_visits=2 = repeat visitors."""
        if description:
            found = [e for e in entities.find(description, 50) if not object_class or e.object_class == object_class]
        else:
            found = entities.list_all(EntityListRequest(page=1, page_size=100, object_class=object_class)).items
        in_mission = entities.visit_counts_in_mission(mission_id, [e.id for e in found]) if mission_id else {}
        rows = []
        for e in found:
            visits = in_mission.get(e.id, 0) if mission_id else e.visit_count
            if (mission_id and visits == 0) or (min_visits and visits < min_visits):
                continue
            rows.append({"entity_id": e.id, "name": e.label, "class": e.object_class,
                         "visits" + ("_in_mission" if mission_id else ""): visits, "visits_all_time": e.visit_count})
        rows.sort(key=lambda r: -(r.get("visits_in_mission") or r.get("visits") or 0))
        return _dump({"scope": f"mission {mission_id}" if mission_id else "all missions", "entities": rows[: cap(limit)]})

    @tool
    @guarded
    def entity_history(entity_id: int, mission_id: int | None = None) -> str:
        """Visits of one re-identified person/vehicle: when, where, and the best frame of each visit.
        Pass mission_id to list only that mission's visits."""
        e = entities.get(entity_id, mission_id=mission_id)
        return _dump({"entity_id": e.id, "name": e.label, "visits_all_time": e.visit_count,
                      "scope": f"mission {mission_id}" if mission_id else "all missions", "visits": [
            {"mission_id": v.mission_id, "from": hhmm(v.first_seen, tz), "to": hhmm(v.last_seen, tz),
             "date": v.first_seen.astimezone(tz).date().isoformat(), "first_zone": site.zone_name(v.first_zone),
             "last_zone": site.zone_name(v.last_zone), "frame_id": v.best_frame_id} for v in e.visits[:max_rows]]})

    @tool
    @guarded
    def get_summary(mission_id: int, level: Literal["one_line", "mission", "segment", "window"] = "mission",
                    page: int = 1) -> str:
        """Pre-built summaries of a mission. Start with 'mission' (whole patrol), drill into 'segment'
        (10 min) or 'window' (1 min) pages for detail. Empty if summaries were not built yet."""
        res = summaries.list_summaries(mission_id, level, PageRequest(page=max(1, page), page_size=min(10, max_rows)))
        return _dump({"level": level, "page": res.pagination.current_page, "total_pages": res.pagination.total_pages,
                      "summaries": [{"from": hhmm(s.start_ts, tz), "to": hhmm(s.end_ts, tz), "text": s.text,
                                     "verified": s.verified} for s in res.items]})

    @tool
    @guarded
    def get_telemetry(mission_id: int, start: str | None = None, end: str | None = None, limit: int = 20) -> str:
        """Drone telemetry samples (position, zone, altitude, battery, GPS, link) in time order."""
        rows = telemetry.list_range(mission_id, _parse_time(start), _parse_time(end), cap(limit))
        return _dump({"samples": [{"time": hhmm(t.ts, tz), "zone": site.zone_name(t.zone), "alt_m": t.alt_m,
                                   "battery_pct": t.battery_pct, "gps_fix": t.gps_fix, "link_rssi_dbm": t.link_rssi_dbm}
                                  for t in rows]})

    @tool
    @guarded
    def look_at_frame(frame_id: int, question: str) -> str:
        """Ask a vision model a question about one stored frame image, for details the index does
        not have (e.g. 'what is the person holding?'). Text-simulated frames have no image."""
        f = frames.get(frame_id)
        if not f.image_url:
            return _dump({"frame_id": frame_id, "answer": None,
                          "note": "This frame is text-simulated and has no image. Its description is: " + f.caption})
        answer = llm.ask_about_image(frames.image_path(frame_id), question[:500])
        return _dump({"frame_id": frame_id, "answer": answer})

    return [list_missions, search_frames, list_frames, get_alerts, count_objects, find_entities, entity_history,
            get_summary, get_telemetry, look_at_frame]
