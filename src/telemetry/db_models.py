from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, String, select
from sqlalchemy.orm import Mapped, mapped_column

from database.manager import Base, DatabaseServiceManager, TimestampMixin


class Telemetry(TimestampMixin, Base):
    __tablename__ = "telemetry"
    __table_args__ = (
        CheckConstraint("battery_pct is null or (battery_pct >= 0 and battery_pct <= 100)", name="ck_telemetry_battery"),
        Index("ix_telemetry_mission_ts", "mission_id", "ts"),
        Index("ix_telemetry_drone_ts", "drone_id", "ts"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mission_id: Mapped[int] = mapped_column(ForeignKey("missions.id", ondelete="CASCADE"), nullable=False)
    drone_id: Mapped[str] = mapped_column(String(50), nullable=False)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    lat: Mapped[float] = mapped_column(Float, nullable=False)
    lon: Mapped[float] = mapped_column(Float, nullable=False)
    alt_m: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    heading_deg: Mapped[float | None] = mapped_column(Float)
    speed_mps: Mapped[float | None] = mapped_column(Float)
    battery_pct: Mapped[float | None] = mapped_column(Float)
    gps_fix: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    link_rssi_dbm: Mapped[float | None] = mapped_column(Float)
    zone: Mapped[str | None] = mapped_column(String(50))


class TelemetryModelService:
    def __init__(self, database_service_manager: DatabaseServiceManager):
        self.db_service = database_service_manager.postgres_db_service()

    def list_range(self, mission_id: int, start: datetime | None, end: datetime | None, limit: int) -> list[Telemetry]:
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            q = select(Telemetry).where(Telemetry.mission_id == mission_id)
            if start:
                q = q.where(Telemetry.ts >= start)
            if end:
                q = q.where(Telemetry.ts <= end)
            return list(session.scalars(q.order_by(Telemetry.ts).limit(limit)).all())

    def nearest(self, mission_id: int, ts: datetime) -> Telemetry | None:
        with self.db_service.get_custom_db_contxt_session(self.db_service.engine) as session:
            return session.scalars(
                select(Telemetry)
                .where(Telemetry.mission_id == mission_id, Telemetry.ts <= ts)
                .order_by(Telemetry.ts.desc())
                .limit(1)
            ).first()
