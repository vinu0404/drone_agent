from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Float, Integer, String, Text, func, select
from sqlalchemy.orm import Mapped, mapped_column

from common.data_model import PageRequest
from database.manager import Base, DatabaseServiceManager, TimestampMixin, utcnow
from exceptions.db import RecordNotFoundException

MISSION_STATUSES = ("pending", "running", "completed", "failed")


class Mission(TimestampMixin, Base):
    __tablename__ = "missions"
    __table_args__ = (
        CheckConstraint("source in ('text','video')", name="ck_missions_source"),
        CheckConstraint("status in ('pending','running','completed','failed')", name="ck_missions_status"),
        CheckConstraint("replay_speed >= 0", name="ck_missions_speed"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    drone_id: Mapped[str] = mapped_column(String(50), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    source: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="pending")
    replay_speed: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    frame_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str | None] = mapped_column(Text)


class MissionModelService:
    def __init__(self, database_service_manager: DatabaseServiceManager):
        self.db_service = database_service_manager.postgres_db_service()

    def create(self, *, name: str, drone_id: str, source: str, replay_speed: float) -> Mission:
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            obj = Mission(name=name, drone_id=drone_id, source=source, replay_speed=replay_speed, status="pending")
            session.add(obj)
            session.commit()
            session.refresh(obj)
            return obj

    def get_by_id(self, mission_id: int) -> Mission:
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            obj = session.get(Mission, mission_id)
            if obj is None:
                raise RecordNotFoundException(f"Mission {mission_id} not found")
            return obj

    def list_all(self, page: PageRequest) -> tuple[list[Mission], int]:
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            total = session.scalar(select(func.count()).select_from(Mission))
            items = session.scalars(
                select(Mission).order_by(Mission.id.desc()).offset(page.offset).limit(page.page_size)
            ).all()
            return list(items), int(total or 0)

    def set_status(self, mission_id: int, status: str, *, error: str | None = None, frame_count: int | None = None) -> None:
        if status not in MISSION_STATUSES:
            raise ValueError(f"bad status {status}")
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            obj = session.get(Mission, mission_id)
            if obj is None:
                raise RecordNotFoundException(f"Mission {mission_id} not found")
            obj.status = status
            if status == "running" and obj.started_at is None:
                obj.started_at = utcnow()
            if status in ("completed", "failed"):
                obj.ended_at = utcnow()
            if error is not None:
                obj.error = error[:2000]
            if frame_count is not None:
                obj.frame_count = frame_count
            session.commit()

    def mark_interrupted_runs_failed(self) -> int:
        """At startup: missions left 'running' by a previous process can never finish."""
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            rows = session.scalars(select(Mission).where(Mission.status.in_(("pending", "running")))).all()
            for m in rows:
                m.status, m.error, m.ended_at = "failed", "interrupted by a restart", utcnow()
            session.commit()
            return len(rows)
