"""Server-Sent Events: live frames, telemetry, logs and alerts."""

import asyncio
import json

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from pipeline.bus import EventBus

KEEPALIVE_S = 15


class StreamRestController:
    def __init__(self, bus: EventBus):
        self.bus = bus

    def prepare(self, router: APIRouter) -> None:
        @router.get("/stream", tags=["stream"])
        async def stream(request: Request, mission_id: int | None = None):
            async def events():
                async with self.bus.subscribe(mission_id) as q:
                    yield ": connected\n\n"
                    while True:
                        if await request.is_disconnected():
                            return
                        try:
                            msg = await asyncio.wait_for(q.get(), timeout=KEEPALIVE_S)
                        except TimeoutError:
                            yield ": keep-alive\n\n"
                            continue
                        payload = {"mission_id": msg["mission_id"], **msg["data"]}
                        yield f"event: {msg['kind']}\ndata: {json.dumps(payload, default=str)}\n\n"

            return StreamingResponse(events(), media_type="text/event-stream",
                                     headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
