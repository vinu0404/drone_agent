"""Writes one frame (or one telemetry sample) and everything it causes in ONE transaction:
frame, observations, track upserts, entity links, events and alerts. Either all of it is
stored or none of it, so the index, the log and the alerts never disagree.

This is the pipeline's unit of work; it writes rows owned by several modules on purpose
(one transaction per frame is a requirement, see DESIGN.md data flow).
"""

import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from alerts.db_models import Alert
from common.site import Site
from database.manager import DatabaseServiceManager
from events import formatter
from events.db_models import Event
from frames.db_models import Frame, Observation
from pipeline.models import FrameObservation, TelemetrySample
from rules.engine import AlertDraft, RuleEngine
from rules.models import RepeatVisitRule
from telemetry.db_models import Telemetry
from tracking.db_models import Entity, Track
from tracking.naming import entity_signature, subject
from tracking.text_tracker import TextTracker, TrackState, TrackUpdate


@dataclass
class ProcessResult:
    """What happened, for the live stream (plain dicts, safe to send as JSON)."""

    frame: dict[str, Any] | None = None
    telemetry: dict[str, Any] | None = None
    logs: list[dict[str, Any]] = field(default_factory=list)
    alerts: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ReidConfig:
    similarity_threshold: float = 0.85  # cosine similarity for video re-ID; calibrated in eval


class FrameWriter:
    def __init__(self, db: DatabaseServiceManager, site: Site, reid: ReidConfig | None = None):
        self.db_service = db.postgres_db_service()
        self.site = site
        self.reid = reid or ReidConfig()

    # ---- telemetry -----------------------------------------------------------------------
    def process_telemetry(self, mission_id: int, sample: TelemetrySample, engine: RuleEngine) -> ProcessResult:
        started = time.perf_counter()
        with self.db_service.get_custom_db_contxt_session() as session:
            session.add(Telemetry(mission_id=mission_id, **sample.model_dump()))
            drafts = engine.on_telemetry(sample)
            result = ProcessResult(telemetry=_telemetry_dict(sample))
            for d in drafts:
                ev = Event(mission_id=mission_id, ts=d.ts, event_type="telemetry_alert", zone=d.zone,
                           message=d.message, payload={"rule_id": d.rule_id, **d.details})
                session.add(ev)
                alert = _alert_row(mission_id, d, frame_id=None)
                session.add(alert)
                session.flush()
                result.logs.append(_event_dict(ev))
                result.alerts.append(_alert_dict(alert))
            session.commit()
            for a in result.alerts:
                a["latency_ms"] = round((time.perf_counter() - started) * 1000, 2)
            return result

    # ---- frames --------------------------------------------------------------------------
    def process_frame(self, mission_id: int, drone_id: str, frame: FrameObservation, tracker: TextTracker,
                      engine: RuleEngine, last_telemetry: TelemetrySample | None) -> ProcessResult:
        ts = frame.ts
        started = time.perf_counter()
        with self.db_service.get_custom_db_contxt_session() as session:
            result = ProcessResult()
            # 1. tracks that went quiet before this frame
            for gone in tracker.expire(ts):
                result.logs.append(self._close_track(session, mission_id, gone))

            # 2. the frame itself
            zone = frame.zone or (last_telemetry.zone if last_telemetry else None)
            row = Frame(
                mission_id=mission_id, drone_id=drone_id, frame_no=frame.frame_no, ts=ts, zone=zone,
                lat=last_telemetry.lat if last_telemetry else None, lon=last_telemetry.lon if last_telemetry else None,
                alt_m=last_telemetry.alt_m if last_telemetry else None, caption=frame.caption, source=frame.source,
                image_path=frame.image_path, is_keyframe=frame.is_keyframe,
            )
            session.add(row)
            session.flush()

            # 3. tracking + observations
            updates = tracker.update(frame.objects, ts, zone)
            for obj in frame.objects:
                session.add(Observation(
                    frame_id=row.id, mission_id=mission_id, ts=ts, zone=zone, track_key=obj.track_key,
                    object_class=obj.object_class, label=obj.label, attributes=obj.attributes,
                    confidence=obj.confidence, bbox=obj.bbox,
                ))
            embeddings = {o.track_key: o.embedding for o in frame.objects if o.embedding}

            # 4. tracks, entities, events, alerts
            for u in updates:
                track_row = self._upsert_track(session, mission_id, u, row.id, embeddings.get(u.track.track_key))
                if u.track.entity_id is None:
                    busy = {t.entity_id for t in tracker.active.values() if t.entity_id is not None}
                    self._resolve_entity(session, u.track, track_row, ts, busy)
                if u.is_new:
                    result.logs.append(self._event(session, mission_id, "object_appeared", u.track, ts, row.id,
                                                   formatter.appeared(u.track, ts, self.site)))
                elif u.zone_changed:
                    result.logs.append(self._event(session, mission_id, "zone_entered", u.track, ts, row.id,
                                                   formatter.moved(u.track, u.previous_zone, ts, self.site)))
                visits = self._visits_for_repeat_rules(session, engine, u.track, ts)
                for d in engine.on_track_update(u, ts, visits):
                    alert = _alert_row(mission_id, d, frame_id=row.id)
                    session.add(alert)
                    session.flush()
                    result.alerts.append(_alert_dict(alert))

            session.commit()
            processing_ms = round((time.perf_counter() - started) * 1000, 2)
            for a in result.alerts:
                a["latency_ms"] = processing_ms  # alert is committed with its frame
            result.frame = {"processing_ms": processing_ms,
                "id": row.id, "frame_no": row.frame_no, "ts": ts.isoformat(), "zone": zone,
                "zone_name": self.site.zone_name(zone), "caption": row.caption, "has_image": bool(row.image_path),
                "objects": [
                    {"track_key": o.track_key, "object_class": o.object_class, "label": o.label,
                     "attributes": o.attributes, "bbox": o.bbox,
                     "name": subject(o.object_class, o.label, o.attributes, detailed=True)}
                    for o in frame.objects
                ],
            }
            return result

    def close_all(self, mission_id: int, tracker: TextTracker) -> list[dict[str, Any]]:
        """End of mission: every open track 'leaves' at its last sighting."""
        with self.db_service.get_custom_db_contxt_session() as session:
            logs = [self._close_track(session, mission_id, t) for t in list(tracker.active.values())]
            tracker.active.clear()
            session.commit()
            return logs

    # ---- helpers -------------------------------------------------------------------------
    def _close_track(self, session: Session, mission_id: int, t: TrackState) -> dict[str, Any]:
        return self._event(session, mission_id, "object_left", t, t.last_seen, None, formatter.left(t, self.site))

    def _event(self, session: Session, mission_id: int, kind: str, t: TrackState, ts: datetime,
               frame_id: int | None, message: str) -> dict[str, Any]:
        ev = Event(mission_id=mission_id, ts=ts, event_type=kind, track_key=t.track_key, zone=t.zone,
                   frame_id=frame_id, message=message,
                   payload={"object_class": t.object_class, "label": t.label, "attributes": t.attributes,
                            "entity_id": t.entity_id})
        session.add(ev)
        session.flush()
        return _event_dict(ev)

    def _upsert_track(self, session: Session, mission_id: int, u: TrackUpdate, frame_id: int,
                      embedding: list[float] | None) -> Track:
        t = u.track
        row = session.scalars(select(Track).where(Track.track_key == t.track_key)).first()
        if row is None:
            row = Track(mission_id=mission_id, track_key=t.track_key, object_class=t.object_class, label=t.label,
                        attributes=dict(t.attributes), first_seen=t.first_seen, last_seen=t.last_seen,
                        first_zone=t.first_zone, last_zone=t.zone, best_frame_id=frame_id,
                        observation_count=t.observation_count, embedding=embedding)
            session.add(row)
            session.flush()
        else:
            row.label, row.attributes = t.label, dict(t.attributes)
            row.last_seen, row.last_zone, row.observation_count = t.last_seen, t.zone, t.observation_count
            if embedding is not None and row.embedding is None:
                row.embedding = embedding
        return row

    def _resolve_entity(self, session: Session, t: TrackState, track_row: Track, ts: datetime,
                        busy_entities: set[int]) -> None:
        """Link this track to a known person/vehicle (a new visit) or create a new identity.

        Video tracks with an embedding: nearest entity of the same class with cosine
        similarity >= threshold AND no attribute conflict. Text tracks: same attribute
        signature. Objects with nothing distinctive get no entity. An entity that already has
        another track visible right now is not reused: two look-alike people standing side by
        side are two identities.
        """
        entity: Entity | None = None
        sig = entity_signature(t.object_class, t.label, t.attributes)
        if track_row.embedding is not None:
            dist = Entity.embedding.cosine_distance(track_row.embedding)
            for cand in session.scalars(
                select(Entity).where(Entity.object_class == t.object_class, Entity.embedding.is_not(None),
                                     dist <= 1 - self.reid.similarity_threshold).order_by(dist).limit(5)
            ):
                if cand.id not in busy_entities and not _conflict(cand.attributes, t.attributes):
                    entity = cand
                    break
        elif sig is not None:
            q = select(Entity).where(Entity.object_class == t.object_class, Entity.signature == sig)
            if busy_entities:
                q = q.where(Entity.id.not_in(busy_entities))
            entity = session.scalars(q.order_by(Entity.last_seen.desc())).first()
        else:
            return  # nothing distinctive yet; retried on the next sighting

        if entity is None:
            entity = Entity(object_class=t.object_class, label=subject(t.object_class, t.label, t.attributes, detailed=True),
                            signature=sig, attributes=dict(t.attributes), first_seen=ts, last_seen=ts, visit_count=0,
                            embedding=track_row.embedding)
            session.add(entity)
            session.flush()
        entity.visit_count += 1
        entity.last_seen = max(entity.last_seen, ts)
        t.entity_id = entity.id
        track_row.entity_id = entity.id
        session.flush()

    def _visits_for_repeat_rules(self, session: Session, engine: RuleEngine, t: TrackState,
                                 ts: datetime) -> dict[str, int]:
        if t.entity_id is None:
            return {}
        counts: dict[str, int] = {}
        for rule in engine.rules:
            if isinstance(rule, RepeatVisitRule):
                since = ts - timedelta(hours=rule.window_hours)
                counts[rule.id] = int(session.scalar(
                    select(func.count(Track.id)).where(Track.entity_id == t.entity_id, Track.first_seen >= since)
                ) or 0)
        return counts


def _conflict(a: dict, b: dict) -> bool:
    return any(k in a and k in b and str(a[k]).lower() != str(b[k]).lower() for k in ("color", "make", "model"))


def _alert_row(mission_id: int, d: AlertDraft, frame_id: int | None) -> Alert:
    return Alert(mission_id=mission_id, ts=d.ts, rule_id=d.rule_id, severity=d.severity, zone=d.zone,
                 message=d.message, track_key=d.track_key, entity_id=d.entity_id, frame_id=frame_id,
                 details=d.details, status="open", dedup_key=d.dedup_key)


def _alert_dict(a: Alert) -> dict[str, Any]:
    return {"id": a.id, "ts": a.ts.isoformat(), "rule_id": a.rule_id, "severity": a.severity, "zone": a.zone,
            "message": a.message, "frame_id": a.frame_id, "track_key": a.track_key, "entity_id": a.entity_id}


def _event_dict(e: Event) -> dict[str, Any]:
    return {"id": e.id, "ts": e.ts.isoformat(), "event_type": e.event_type, "zone": e.zone,
            "track_key": e.track_key, "frame_id": e.frame_id, "message": e.message}


def _telemetry_dict(s: TelemetrySample) -> dict[str, Any]:
    d = s.model_dump()
    d["ts"] = s.ts.isoformat()
    return d
