from fastapi import APIRouter

from agent.manager import AgentServiceManager, ChatRequest, ChatResponse
from common.logger import tracer
from usage.manager import UsageServiceManager


class AgentRestController:
    def __init__(self, service_manager: AgentServiceManager, usage: UsageServiceManager):
        self.service_manager, self.usage = service_manager, usage

    def prepare(self, router: APIRouter) -> None:
        @router.post("/agent/chat", response_model=ChatResponse, tags=["agent"])
        def chat(payload: ChatRequest):
            # sync def: runs in a worker thread, so the agent's blocking LLM calls don't stall the event loop
            with tracer.start_as_current_span("AgentRestController.chat"):
                self.usage.consume("ai")
                return self.service_manager.chat(payload)
