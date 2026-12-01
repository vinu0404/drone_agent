"""Daily usage counters (one row per UTC day and kind), stored in Postgres so limits survive restarts."""

from datetime import date

from sqlalchemy import Date, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column

from database.manager import Base, DatabaseServiceManager


class UsageCounter(Base):
    __tablename__ = "usage_counters"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), primary_key=True)
    count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class UsageModelService:
    def __init__(self, database_service_manager: DatabaseServiceManager):
        self.db_service = database_service_manager.postgres_db_service()

    def increment(self, day: date, kind: str) -> int:
        """Atomically add one and return the new count (safe under concurrent requests)."""
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            count = session.execute(
                text("INSERT INTO usage_counters (day, kind, count) VALUES (:day, :kind, 1) "
                     "ON CONFLICT (day, kind) DO UPDATE SET count = usage_counters.count + 1 RETURNING count"),
                {"day": day, "kind": kind},
            ).scalar_one()
            session.commit()
            return int(count)
