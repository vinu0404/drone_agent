from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from database.manager import Base, DatabaseServiceManager, TimestampMixin
from exceptions.db import RecordNotFoundException


class Alert(TimestampMixin, Base):
    __tablename__ = "alerts"
    __table_args__ = (
        CheckConstraint("severity in ('low','medium','high','critical')", name="ck_alerts_severity"),
        CheckConstraint("status in ('open','acknowledged')", name="ck_alerts_status"),
        Index("ix_alerts_mission_ts", "mission_id", "ts"),
        Index("ix_alerts_status_ts", "status", "ts"),
        Index("ix_alerts_rule", "rule_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mission_id: Mapped[int] = mapped_column(ForeignKey("missions.id", ondelete="CASCADE"), nullable=False)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    rule_id: Mapped[str] = mapped_column(String(50), nullable=False)
    severity: Mapped[str] = mapped_column(String(10), nullable=False)
    zone: Mapped[str | None] = mapped_column(String(50))
    message: Mapped[str] = mapped_column(Text, nullable=False)
    track_key: Mapped[str | None] = mapped_column(String(80))
    entity_id: Mapped[int | None] = mapped_column(ForeignKey("entities.id", ondelete="SET NULL"))
    frame_id: Mapped[int | None] = mapped_column(ForeignKey("frames.id", ondelete="SET NULL"))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(15), nullable=False, default="open")
    dedup_key: Mapped[str] = mapped_column(String(300), nullable=False)


class AlertFilter:
    def __init__(self, mission_id=None, status=None, severity=None, rule_id=None, start=None, end=None):
        self.mission_id, self.status, self.severity = mission_id, status, severity
        self.rule_id, self.start, self.end = rule_id, start, end

    def apply(self, q):
        if self.mission_id is not None:
            q = q.where(Alert.mission_id == self.mission_id)
        if self.status:
            q = q.where(Alert.status == self.status)
        if self.severity:
            q = q.where(Alert.severity == self.severity)
        if self.rule_id:
            q = q.where(Alert.rule_id == self.rule_id)
        if self.start:
            q = q.where(Alert.ts >= self.start)
        if self.end:
            q = q.where(Alert.ts <= self.end)
        return q


class AlertModelService:
    def __init__(self, database_service_manager: DatabaseServiceManager):
        self.db_service = database_service_manager.postgres_db_service()

    def list_filtered(self, flt: AlertFilter, offset: int, limit: int) -> tuple[list[Alert], int]:
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            total = session.scalar(flt.apply(select(func.count(Alert.id))))
            rows = session.scalars(flt.apply(select(Alert)).order_by(Alert.ts.desc(), Alert.id.desc()).offset(offset).limit(limit)).all()
            return list(rows), int(total or 0)

    def acknowledge(self, alert_id: int) -> Alert:
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            obj = session.get(Alert, alert_id)
            if obj is None:
                raise RecordNotFoundException(f"Alert {alert_id} not found")
            obj.status = "acknowledged"
            session.commit()
            session.refresh(obj)
            return obj

    def existing_ids(self, ids: list[int]) -> set[int]:
        if not ids:
            return set()
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            return set(session.scalars(select(Alert.id).where(Alert.id.in_(ids))).all())

    def in_range(self, mission_id: int, start: datetime, end: datetime) -> list[Alert]:
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            return list(session.scalars(
                select(Alert).where(Alert.mission_id == mission_id, Alert.ts >= start, Alert.ts < end).order_by(Alert.ts)
            ).all())
