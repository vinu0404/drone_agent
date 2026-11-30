"""SQLAlchemy engine, declarative Base and the session context used by every ModelService."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

from sqlalchemy import DateTime, create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class PostgresDBService:
    def __init__(self, database_url: str, pool_size: int = 10, connect_timeout_s: int = 5):
        self.engine: Engine = create_engine(
            database_url,
            pool_size=pool_size,
            max_overflow=pool_size,
            pool_pre_ping=True,
            connect_args={"connect_timeout": connect_timeout_s},
        )
        self._session_factory = sessionmaker(bind=self.engine, expire_on_commit=False)

    @contextmanager
    def get_custom_db_contxt_session(self, engine: Engine | None = None) -> Iterator[Session]:
        """One session per unit of work; rolls back on any error and always closes."""
        session = self._session_factory(bind=engine or self.engine)
        try:
            yield session
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()


class DatabaseServiceManager:
    def __init__(self, database_url: str, pool_size: int = 10, connect_timeout_s: int = 5):
        self._postgres = PostgresDBService(database_url, pool_size, connect_timeout_s)

    def postgres_db_service(self) -> PostgresDBService:
        return self._postgres

    def dispose(self) -> None:
        self._postgres.engine.dispose()
