"""In-process pub/sub for live updates (ADR-009).

shortcut: single process only. To run several API/worker processes, put Redis Streams behind
the same publish/subscribe interface.
"""

import asyncio
import contextlib
from collections.abc import AsyncIterator
from typing import Any

from common.logger import logger


class EventBus:
    def __init__(self, queue_size: int = 1000):
        self._subscribers: dict[int | None, set[asyncio.Queue]] = {}
        self._queue_size = queue_size

    def publish(self, mission_id: int, kind: str, data: dict[str, Any]) -> None:
        message = {"kind": kind, "mission_id": mission_id, "data": data}
        for key in (mission_id, None):  # mission subscribers + "all missions" subscribers
            for q in list(self._subscribers.get(key, ())):
                try:
                    q.put_nowait(message)
                except asyncio.QueueFull:
                    # A slow browser must never slow the pipeline down; it misses messages instead.
                    logger.warning("SSE subscriber queue full; dropping %s message", kind)

    @contextlib.asynccontextmanager
    async def subscribe(self, mission_id: int | None) -> AsyncIterator[asyncio.Queue]:
        q: asyncio.Queue = asyncio.Queue(maxsize=self._queue_size)
        self._subscribers.setdefault(mission_id, set()).add(q)
        try:
            yield q
        finally:
            self._subscribers[mission_id].discard(q)

    def subscriber_count(self) -> int:
        return sum(len(s) for s in self._subscribers.values())
