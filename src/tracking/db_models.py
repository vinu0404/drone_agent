"""Tracks (one object followed across frames in one visit) and entities (the same person or
vehicle re-identified across visits)."""

from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from common.data_model import PageRequest
from database.manager import Base, DatabaseServiceManager, TimestampMixin
from exceptions.db import RecordNotFoundException

REID_DIM = 768  # SigLIP2-base image embedding; must match the migration


class Entity(TimestampMixin, Base):
    __tablename__ = "entities"
    __table_args__ = (
        CheckConstraint("object_class in ('person','vehicle','animal','other')", name="ck_entities_class"),
        Index("ix_entities_class_signature", "object_class", "signature"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    object_class: Mapped[str] = mapped_column(String(10), nullable=False)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    signature: Mapped[str | None] = mapped_column(String(200))
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    visit_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    embedding = mapped_column(Vector(REID_DIM), nullable=True)


class Track(TimestampMixin, Base):
    __tablename__ = "tracks"
    __table_args__ = (Index("ix_tracks_mission_last_seen", "mission_id", "last_seen"), Index("ix_tracks_entity", "entity_id"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mission_id: Mapped[int] = mapped_column(ForeignKey("missions.id", ondelete="CASCADE"), nullable=False)
    track_key: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    object_class: Mapped[str] = mapped_column(String(10), nullable=False)
    label: Mapped[str] = mapped_column(String(80), nullable=False)
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    first_zone: Mapped[str | None] = mapped_column(String(50))
    last_zone: Mapped[str | None] = mapped_column(String(50))
    entity_id: Mapped[int | None] = mapped_column(ForeignKey("entities.id", ondelete="SET NULL"))
    best_frame_id: Mapped[int | None] = mapped_column(ForeignKey("frames.id", ondelete="SET NULL"))
    observation_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    embedding = mapped_column(Vector(REID_DIM), nullable=True)


class TrackingModelService:
    def __init__(self, database_service_manager: DatabaseServiceManager):
        self.db_service = database_service_manager.postgres_db_service()

    def list_entities(self, object_class: str | None, min_visits: int | None, page: PageRequest) -> tuple[list[Entity], int]:
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            q = select(Entity)
            if object_class:
                q = q.where(Entity.object_class == object_class)
            if min_visits:
                q = q.where(Entity.visit_count >= min_visits)
            total = session.scalar(select(func.count()).select_from(q.subquery()))
            rows = session.scalars(
                q.order_by(Entity.visit_count.desc(), Entity.last_seen.desc()).offset(page.offset).limit(page.page_size)
            ).all()
            return list(rows), int(total or 0)

    def get_entity(self, entity_id: int) -> Entity:
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            obj = session.get(Entity, entity_id)
            if obj is None:
                raise RecordNotFoundException(f"Entity {entity_id} not found")
            return obj

    def visits(self, entity_id: int, limit: int = 100, mission_id: int | None = None) -> list[Track]:
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            q = select(Track).where(Track.entity_id == entity_id)
            if mission_id is not None:
                q = q.where(Track.mission_id == mission_id)
            return list(session.scalars(q.order_by(Track.first_seen).limit(limit)).all())

    def visit_counts_in_mission(self, mission_id: int, entity_ids: list[int] | None = None) -> dict[int, int]:
        """entity_id -> number of visits (tracks) in one mission."""
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            q = select(Track.entity_id, func.count(Track.id)).where(Track.mission_id == mission_id, Track.entity_id.is_not(None))
            if entity_ids is not None:
                q = q.where(Track.entity_id.in_(entity_ids))
            return {eid: int(n) for eid, n in session.execute(q.group_by(Track.entity_id)).all()}

    def find_entities_by_text(self, text: str, limit: int) -> list[Entity]:
        """Entities whose label contains every word of `text` (e.g. 'blue ford')."""
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            q = select(Entity)
            for word in text.lower().split()[:6]:
                safe = word.replace("\\", "").replace("%", "").replace("_", "")
                if safe:
                    q = q.where(Entity.label.ilike(f"%{safe}%"))
            return list(session.scalars(q.order_by(Entity.visit_count.desc()).limit(limit)).all())
