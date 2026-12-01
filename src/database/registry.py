"""Import every ORM model so Base.metadata is complete (used by Alembic and tests)."""

from alerts.db_models import Alert  # noqa: F401
from context.db_models import Summary  # noqa: F401
from events.db_models import Event  # noqa: F401
from frames.db_models import Frame, Observation  # noqa: F401
from missions.db_models import Mission  # noqa: F401
from telemetry.db_models import Telemetry  # noqa: F401
from tracking.db_models import Entity, Track  # noqa: F401
from usage.db_models import UsageCounter  # noqa: F401
