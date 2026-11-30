"""The event log: one row per notable change (object appeared, moved, left; drone safety)."""

from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from database.manager import Base, DatabaseServiceManager, TimestampMixin

EVENT_TYPES = ("object_appeared", "zone_entered", "object_left", "telemetry_alert")


class Event(TimestampMixin, Base):
    __tablename__ = "events"
    __table_args__ = (
        CheckConstraint(
            "event_type in ('object_appeared','zone_entered','object_left','telemetry_alert')",
            name="ck_events_type",
        ),
        Index("ix_events_mission_ts", "mission_id", "ts"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mission_id: Mapped[int] = mapped_column(ForeignKey("missions.id", ondelete="CASCADE"), nullable=False)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    event_type: Mapped[str] = mapped_column(String(20), nullable=False)
    track_key: Mapped[str | None] = mapped_column(String(80))
    zone: Mapped[str | None] = mapped_column(String(50))
    frame_id: Mapped[int | None] = mapped_column(ForeignKey("frames.id", ondelete="SET NULL"))
    message: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class EventModelService:
    def __init__(self, database_service_manager: DatabaseServiceManager):
        self.db_service = database_service_manager.postgres_db_service()

    def list_for_mission(self, mission_id: int, offset: int, limit: int,
                         start: datetime | None = None, end: datetime | None = None) -> tuple[list[Event], int]:
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            q = select(Event).where(Event.mission_id == mission_id)
            if start:
                q = q.where(Event.ts >= start)
            if end:
                q = q.where(Event.ts < end)
            total = session.scalar(select(func.count()).select_from(q.subquery()))
            rows = session.scalars(q.order_by(Event.ts, Event.id).offset(offset).limit(limit)).all()
            return list(rows), int(total or 0)

    def time_span(self, mission_id: int) -> tuple[datetime | None, datetime | None]:
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            row = session.execute(
                select(func.min(Event.ts), func.max(Event.ts)).where(Event.mission_id == mission_id)
            ).one()
            return row[0], row[1]

    def by_ids(self, ids: list[int]) -> list[Event]:
        if not ids:
            return []
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            out: list[Event] = []
            for i in range(0, len(ids), 5000):  # keep IN lists bounded
                out += session.scalars(select(Event).where(Event.id.in_(ids[i : i + 5000]))).all()
            return out

    def existing_ids(self, ids: list[int]) -> set[int]:
        if not ids:
            return set()
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            return set(session.scalars(select(Event.id).where(Event.id.in_(ids))).all())
