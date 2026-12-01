"""Describe a keyframe with a VLM behind an OpenAI-compatible API (vLLM serving
Qwen3-VL-4B-Instruct, or the OpenAI API for comparison). Output is constrained to a JSON
schema, then validated; one retry on invalid JSON."""

import base64
import json
import time
from dataclasses import dataclass

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["caption", "objects"],
    "properties": {
        "caption": {"type": "string", "description": "One factual sentence describing the scene"},
        "objects": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["box_id", "label", "color", "make", "model", "clothing", "carrying", "activity"],
                "properties": {
                    "box_id": {"type": "integer"},
                    "label": {"type": "string", "description": "e.g. person, car, pickup truck, van, motorcycle"},
                    "color": {"type": ["string", "null"]},
                    "make": {"type": ["string", "null"], "description": "Only if clearly visible, else null"},
                    "model": {"type": ["string", "null"], "description": "Only if clearly visible, else null"},
                    "clothing": {"type": ["string", "null"], "description": "People only, e.g. 'black hoodie'"},
                    "carrying": {"type": ["string", "null"]},
                    "activity": {"type": ["string", "null"], "description": "e.g. walking, standing, parked, driving"},
                },
            },
        },
    },
}

PROMPT = """This is a frame from a security drone patrolling a property ({zone}).
Numbered boxes mark detected objects:
{boxes}
For each numbered box give its label and visible attributes. Use null when an attribute can't be
seen clearly; never guess a make or model. Then write one factual caption of the whole scene.
Answer with JSON only."""


@dataclass
class VLMResult:
    caption: str
    objects: dict[int, dict]  # box_id -> attributes
    latency_s: float
    input_tokens: int | None
    output_tokens: int | None
    valid: bool


class VLMDescriber:
    def __init__(self, base_url: str | None, model: str, api_key: str = "not-needed", timeout_s: float = 90):
        from openai import OpenAI  # imported here so keyframe logic can be tested without the SDK

        self.client = OpenAI(base_url=base_url, api_key=api_key, timeout=timeout_s, max_retries=2)
        self.model = model

    def describe(self, jpeg: bytes, zone_name: str, boxes: list[tuple[int, str, list[float]]]) -> VLMResult:
        box_text = "\n".join(f"  {bid}: {cls} at [x1={b[0]:.0f}, y1={b[1]:.0f}, x2={b[2]:.0f}, y2={b[3]:.0f}]"
                             for bid, cls, b in boxes) or "  (none)"
        content = [
            {"type": "text", "text": PROMPT.format(zone=zone_name, boxes=box_text)},
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()}},
        ]
        started = time.perf_counter()
        for attempt in range(2):
            resp = self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": content}],
                response_format={"type": "json_schema", "json_schema": {"name": "frame", "schema": SCHEMA, "strict": True}},
                temperature=0 if attempt == 0 else 0.2,
                max_completion_tokens=700,
            )
            try:
                data = json.loads(resp.choices[0].message.content or "")
                objects = {int(o["box_id"]): {k: v for k, v in o.items() if k != "box_id" and v not in (None, "")}
                           for o in data.get("objects", [])}
                return VLMResult(data.get("caption", "").strip(), objects, time.perf_counter() - started,
                                 getattr(resp.usage, "prompt_tokens", None), getattr(resp.usage, "completion_tokens", None), True)
            except (json.JSONDecodeError, KeyError, TypeError, ValueError):
                continue
        return VLMResult("", {}, time.perf_counter() - started, None, None, False)
