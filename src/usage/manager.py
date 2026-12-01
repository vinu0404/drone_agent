from datetime import UTC, datetime

from common.errors import TooManyRequestsError
from common.logger import tracer
from usage.db_models import UsageModelService


class UsageServiceManager:
    """Caps paid AI calls and new missions per UTC day, so a public demo can't run up costs."""

    def __init__(self, usage: UsageModelService, ai_limit: int, mission_limit: int):
        self.usage = usage
        self.limits = {"ai": ai_limit, "missions": mission_limit}

    def consume(self, kind: str) -> None:
        limit = self.limits[kind]
        if limit <= 0:
            return
        with tracer.start_as_current_span("UsageServiceManager.consume"):
            used = self.usage.increment(datetime.now(UTC).date(), kind)
            if used > limit:
                what = "AI requests" if kind == "ai" else "new missions"
                raise TooManyRequestsError(
                    f"The demo's daily limit of {limit} {what} has been reached. It resets at 00:00 UTC.",
                    error_code="DAILY_LIMIT_REACHED",
                )
