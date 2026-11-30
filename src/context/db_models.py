"""Summary pyramid storage: window -> segment -> mission -> one_line."""

from datetime import datetime

from sqlalchemy import ARRAY, Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, func, select
from sqlalchemy.orm import Mapped, mapped_column

from database.manager import Base, DatabaseServiceManager, TimestampMixin

LEVELS = ("window", "segment", "mission", "one_line")


class Summary(TimestampMixin, Base):
    __tablename__ = "summaries"
    __table_args__ = (
        CheckConstraint("level in ('window','segment','mission','one_line')", name="ck_summaries_level"),
        UniqueConstraint("mission_id", "level", "start_ts", name="uq_summaries_mission_level_start"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mission_id: Mapped[int] = mapped_column(ForeignKey("missions.id", ondelete="CASCADE"), nullable=False)
    level: Mapped[str] = mapped_column(String(10), nullable=False)
    start_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    event_ids: Mapped[list[int]] = mapped_column(ARRAY(Integer), nullable=False, default=list)
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    model: Mapped[str] = mapped_column(String(60), nullable=False)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)


class SummaryModelService:
    def __init__(self, database_service_manager: DatabaseServiceManager):
        self.db_service = database_service_manager.postgres_db_service()

    def list_for_mission(self, mission_id: int, level: str | None, offset: int = 0, limit: int = 1000) -> list[Summary]:
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            q = select(Summary).where(Summary.mission_id == mission_id)
            if level:
                q = q.where(Summary.level == level)
            return list(session.scalars(q.order_by(Summary.start_ts, Summary.id).offset(offset).limit(limit)).all())

    def page_for_mission(self, mission_id: int, level: str | None, offset: int, limit: int) -> tuple[list[Summary], int]:
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            q = select(Summary).where(Summary.mission_id == mission_id)
            if level:
                q = q.where(Summary.level == level)
            total = session.scalar(select(func.count()).select_from(q.subquery()))
            rows = session.scalars(q.order_by(Summary.start_ts, Summary.id).offset(offset).limit(limit)).all()
            return list(rows), int(total or 0)

    def existing_starts(self, mission_id: int, level: str) -> set[datetime]:
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            return set(session.scalars(
                select(Summary.start_ts).where(Summary.mission_id == mission_id, Summary.level == level)
            ).all())

    def upsert(self, **fields) -> Summary:
        """Insert, or replace the text of the summary for the same (mission, level, start)."""
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            obj = session.scalars(select(Summary).where(
                Summary.mission_id == fields["mission_id"], Summary.level == fields["level"],
                Summary.start_ts == fields["start_ts"],
            )).first()
            if obj is None:
                obj = Summary(**fields)
                session.add(obj)
            else:
                for k, v in fields.items():
                    setattr(obj, k, v)
            session.commit()
            session.refresh(obj)
            return obj
