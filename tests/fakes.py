"""Deterministic stand-in for LLMClient: no network, same interface."""

import hashlib
import math
import re

from context.manager import SummaryText
from rules.generator import GeneratedRules


class FakeLLM:
    available = True
    chat_model = "fake-llm"

    def __init__(self, summary_override: str | None = None, rules_yaml: str | None = None):
        self.summary_override = summary_override
        self.rules_yaml = rules_yaml
        self.calls: list[tuple[str, str]] = []

    def embed(self, texts):
        return [_hash_vector(t) for t in texts]

    def structured(self, system, user, schema, reasoning_effort="low"):
        self.calls.append((system, user))
        usage = {"input_tokens": len(user) // 4, "output_tokens": 30}
        if schema is SummaryText:
            if self.summary_override and len(self.calls) == 1:
                return SummaryText(summary=self.summary_override), usage
            lines = [l[2:] for l in user.splitlines() if l.startswith("- ")]
            return SummaryText(summary=" ".join(re.sub(r"^\[[^\]]*\] ", "", l) for l in lines[:3]) or "No activity."), usage
        if schema is GeneratedRules:
            y = self.rules_yaml.pop(0) if isinstance(self.rules_yaml, list) else self.rules_yaml  # list = successive drafts
            return GeneratedRules(yaml=y or ""), usage
        raise AssertionError(f"unexpected schema {schema}")

    def ask_about_image(self, image_path, question):
        return "a person in a black hoodie"


def _hash_vector(text: str, dim: int = 1536) -> list[float]:
    """Bag-of-words hashing so texts sharing words are close (good enough to test the vector leg)."""
    v = [0.0] * dim
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        h = int(hashlib.md5(word.encode()).hexdigest(), 16)
        v[h % dim] += 1.0
    norm = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / norm for x in v]
