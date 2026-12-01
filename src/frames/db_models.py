"""The frame-by-frame index: frames (one row per frame) and observations (one row per object)."""

from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Computed,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    select,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship, selectinload

from database.manager import Base, DatabaseServiceManager, TimestampMixin
from exceptions.db import RecordNotFoundException

EMBEDDING_DIM = 1536  # text-embedding-3-small; must match the migration


class Frame(TimestampMixin, Base):
    __tablename__ = "frames"
    __table_args__ = (
        UniqueConstraint("mission_id", "frame_no", name="uq_frames_mission_frame"),
        Index("ix_frames_mission_ts", "mission_id", "ts"),
        Index("ix_frames_drone_ts", "drone_id", "ts"),
        Index("ix_frames_caption_tsv", "caption_tsv", postgresql_using="gin"),
        Index(
            "ix_frames_caption_embedding", "caption_embedding", postgresql_using="hnsw",
            postgresql_ops={"caption_embedding": "vector_cosine_ops"},
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mission_id: Mapped[int] = mapped_column(ForeignKey("missions.id", ondelete="CASCADE"), nullable=False)
    drone_id: Mapped[str] = mapped_column(String(50), nullable=False)
    frame_no: Mapped[int] = mapped_column(Integer, nullable=False)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    zone: Mapped[str | None] = mapped_column(String(50))
    lat: Mapped[float | None] = mapped_column(Float)
    lon: Mapped[float | None] = mapped_column(Float)
    alt_m: Mapped[float | None] = mapped_column(Float)
    caption: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(10), nullable=False)
    image_path: Mapped[str | None] = mapped_column(String(500))
    is_keyframe: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    caption_tsv = mapped_column(TSVECTOR, Computed("to_tsvector('english', coalesce(caption, ''))", persisted=True))
    caption_embedding = mapped_column(Vector(EMBEDDING_DIM), nullable=True)

    observations: Mapped[list["Observation"]] = relationship(
        back_populates="frame", cascade="all, delete-orphan", order_by="Observation.id"
    )


class Observation(TimestampMixin, Base):
    __tablename__ = "observations"
    __table_args__ = (
        CheckConstraint("object_class in ('person','vehicle','animal','other')", name="ck_observations_class"),
        Index("ix_observations_mission_ts", "mission_id", "ts"),
        Index("ix_observations_class_ts", "object_class", "ts"),
        Index("ix_observations_track", "track_key"),
        Index("ix_observations_attributes", "attributes", postgresql_using="gin"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    frame_id: Mapped[int] = mapped_column(ForeignKey("frames.id", ondelete="CASCADE"), nullable=False)
    mission_id: Mapped[int] = mapped_column(ForeignKey("missions.id", ondelete="CASCADE"), nullable=False)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    zone: Mapped[str | None] = mapped_column(String(50))
    track_key: Mapped[str] = mapped_column(String(80), nullable=False)
    object_class: Mapped[str] = mapped_column(String(10), nullable=False)
    label: Mapped[str] = mapped_column(String(80), nullable=False)
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    confidence: Mapped[float | None] = mapped_column(Float)
    bbox: Mapped[list | None] = mapped_column(JSONB)

    frame: Mapped[Frame] = relationship(back_populates="observations")


class FrameFilter:
    """Structured filters shared by the list endpoint, search and agent tools."""

    def __init__(self, mission_id=None, start=None, end=None, zone=None, object_class=None, label=None, color=None):
        self.mission_id, self.start, self.end, self.zone = mission_id, start, end, zone
        self.object_class, self.label, self.color = object_class, label, color

    @property
    def needs_objects(self) -> bool:
        return bool(self.object_class or self.label or self.color)

    def apply(self, q):
        if self.mission_id is not None:
            q = q.where(Frame.mission_id == self.mission_id)
        if self.start is not None:
            q = q.where(Frame.ts >= self.start)
        if self.end is not None:
            q = q.where(Frame.ts <= self.end)
        if self.zone:
            q = q.where(Frame.zone == self.zone)
        if self.needs_objects:
            sub = select(Observation.frame_id)
            if self.object_class:
                sub = sub.where(Observation.object_class == self.object_class)
            if self.label:
                sub = sub.where(Observation.label.ilike(f"%{_escape_like(self.label)}%", escape="\\"))
            if self.color:
                sub = sub.where(Observation.attributes["color"].astext == self.color.lower())
            q = q.where(Frame.id.in_(sub))
        return q


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class FrameModelService:
    def __init__(self, database_service_manager: DatabaseServiceManager):
        self.db_service = database_service_manager.postgres_db_service()

    def get_by_id(self, frame_id: int) -> Frame:
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            obj = session.scalars(
                select(Frame).options(selectinload(Frame.observations)).where(Frame.id == frame_id)
            ).first()
            if obj is None:
                raise RecordNotFoundException(f"Frame {frame_id} not found")
            return obj

    def get_many(self, frame_ids: list[int]) -> list[Frame]:
        if not frame_ids:
            return []
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            rows = session.scalars(
                select(Frame).options(selectinload(Frame.observations)).where(Frame.id.in_(frame_ids))
            ).all()
            by_id = {f.id: f for f in rows}
            return [by_id[i] for i in frame_ids if i in by_id]

    def list_filtered(self, flt: FrameFilter, offset: int, limit: int) -> tuple[list[Frame], int]:
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            total = session.scalar(flt.apply(select(func.count(Frame.id))))
            rows = session.scalars(
                flt.apply(select(Frame).options(selectinload(Frame.observations)))
                .order_by(Frame.ts, Frame.id)
                .offset(offset)
                .limit(limit)
            ).all()
            return list(rows), int(total or 0)

    # ---- search legs (each returns ordered frame ids) ------------------------------------
    def fulltext_ids(self, query: str, flt: FrameFilter, limit: int) -> list[int]:
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            tsq = func.websearch_to_tsquery("english", query)
            q = flt.apply(
                select(Frame.id).where(Frame.caption_tsv.op("@@")(tsq))
                .order_by(func.ts_rank(Frame.caption_tsv, tsq).desc(), Frame.ts)
            )
            return list(session.scalars(q.limit(limit)).all())

    def vector_ids(self, embedding: list[float], flt: FrameFilter, limit: int, max_distance: float = 0.75) -> list[int]:
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            dist = Frame.caption_embedding.cosine_distance(embedding)
            q = flt.apply(
                select(Frame.id).where(Frame.caption_embedding.is_not(None), dist <= max_distance).order_by(dist)
            )
            return list(session.scalars(q.limit(limit)).all())

    def filtered_ids(self, flt: FrameFilter, limit: int) -> list[int]:
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            return list(session.scalars(flt.apply(select(Frame.id)).order_by(Frame.ts).limit(limit)).all())

    def count_matching(self, flt: FrameFilter) -> int:
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            return int(session.scalar(flt.apply(select(func.count(Frame.id)))) or 0)

    # ---- embeddings (derived data) -------------------------------------------------------
    def without_embedding(self, mission_id: int, limit: int) -> list[tuple[int, str]]:
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            rows = session.execute(
                select(Frame.id, Frame.caption)
                .where(Frame.mission_id == mission_id, Frame.caption_embedding.is_(None))
                .order_by(Frame.id)
                .limit(limit)
            ).all()
            return [(r[0], r[1]) for r in rows]

    def set_embeddings(self, pairs: list[tuple[int, list[float]]]) -> None:
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            for frame_id, emb in pairs:
                obj = session.get(Frame, frame_id)
                if obj is not None:
                    obj.caption_embedding = emb
            session.commit()

    # ---- aggregates for the agent --------------------------------------------------------
    def count_observations(self, mission_id: int | None, group_by: str, object_class: str | None,
                           start: datetime | None, end: datetime | None, limit: int) -> list[tuple[Any, int, int, int]]:
        """Per group: (value, distinct identities, tracks/visits, sightings).

        Distinct identities count a re-identified vehicle/person once even if it visited twice
        (entity id when known, else the track)."""
        from tracking.db_models import Track  # local import: frames must not depend on tracking at import time

        columns = {
            "object_class": Observation.object_class,
            "label": Observation.label,
            "zone": Observation.zone,
            "color": Observation.attributes["color"].astext,
            "hour": func.date_trunc("hour", Observation.ts),
        }
        col = columns[group_by]
        identity = func.coalesce(func.cast(Track.entity_id, String), Observation.track_key)
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            q = (select(col, func.count(func.distinct(identity)), func.count(func.distinct(Observation.track_key)),
                        func.count(Observation.id))
                 .select_from(Observation).outerjoin(Track, Track.track_key == Observation.track_key))
            if mission_id is not None:
                q = q.where(Observation.mission_id == mission_id)
            if object_class:
                q = q.where(Observation.object_class == object_class)
            if start:
                q = q.where(Observation.ts >= start)
            if end:
                q = q.where(Observation.ts <= end)
            q = q.group_by(col).order_by(func.count(func.distinct(identity)).desc()).limit(limit)
            return [(r[0], int(r[1]), int(r[2]), int(r[3])) for r in session.execute(q).all()]
