from collections.abc import Callable

from fastapi import APIRouter

from common.logger import tracer
from rules.generator import RuleGenerationRequest, RuleGenerationResponse, RuleGenerator
from rules.models import RuleSet


class RuleRestController:
    def __init__(self, generator: RuleGenerator, ruleset_provider: Callable[[], RuleSet]):
        self.generator, self.ruleset_provider = generator, ruleset_provider

    def prepare(self, router: APIRouter) -> None:
        @router.get("/rules", tags=["rules"])
        def list_rules():
            with tracer.start_as_current_span("RuleRestController.list_rules"):
                return {"rules": [r.model_dump() for r in self.ruleset_provider().rules]}

        @router.post("/rules/generate", response_model=RuleGenerationResponse, tags=["rules"])
        def generate(payload: RuleGenerationRequest):
            with tracer.start_as_current_span("RuleRestController.generate"):
                return self.generator.generate(payload.policy)
