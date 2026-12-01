"""AI-generated component: draft alert rules (YAML) from a plain-English security policy.

The LLM only drafts. The draft is validated against the rule schema and message templates
and returned for a human to review; it is never applied automatically (ADR-003)."""

from pydantic import Field, ValidationError

from common.data_model import BaseModel
from common.logger import tracer
from common.site import Site
from llm.client import LLMClient
from rules.engine import parse_rules_yaml

SYSTEM = """You convert a property's security policy into alert rules for a drone security system.
Output YAML with a top-level key `rules:` and nothing else (no code fences).

Rule types and their fields (all rules need: id [snake_case], type, description, severity
[low|medium|high|critical], message; optional: cooldown_s [seconds, default 600], enabled):
- dwell:               classes, zones, min_seconds                     (loitering)
- zone_entry:          classes, zones                                  (zones may be the word "restricted")
- time_window:         classes, zones, start "HH:MM", end "HH:MM"      (window may cross midnight)
- repeat_visits:       classes, min_visits (>=2), window_hours
- telemetry_threshold: field [battery_pct|alt_m|link_rssi_dbm|speed_mps|gps_fix], op [<|<=|>|>=|==], value
- geofence:            (no extra fields)
`classes` is a list from [person, vehicle, animal, other]. `zones` is a list of zone ids or "*".
`message` is a template using only: {subject} {zone} {time} {value} {count} {count_word}.
Messages are short and end with ", {time}." e.g. "{subject} loitering at {zone}, {time}."
Only create rules the policy asks for."""


class GeneratedRules(BaseModel):
    yaml: str = Field(description="The rules as YAML")


class RuleGenerationRequest(BaseModel):
    policy: str = Field(min_length=1, max_length=5000)


class RuleGenerationResponse(BaseModel):
    yaml: str
    rules: list[dict]
    valid: bool
    errors: list[str]


class RuleGenerator:
    def __init__(self, llm: LLMClient, site: Site):
        self.llm, self.site = llm, site

    def generate(self, policy: str) -> RuleGenerationResponse:
        with tracer.start_as_current_span("RuleGenerator.generate"):
            zones = "\n".join(f"- {z.id}: {z.name}{' (restricted)' if z.restricted else ''}" for z in self.site.zones)
            user = f"Zone ids on this property:\n{zones}\n\nSecurity policy:\n{policy}"
            text, rules, errors = self._draft(user)
            if errors:
                # one repair round: show the model its own draft and the validator's errors
                repair = (f"{user}\n\nYour previous draft:\n{text}\n\nIt failed validation with these errors:\n"
                          + "\n".join(f"- {e}" for e in errors) + "\n\nReturn the corrected YAML for the whole rule set.")
                text, rules, errors = self._draft(repair)
            return RuleGenerationResponse(yaml=text, rules=rules, valid=not errors, errors=errors)

    def _draft(self, user: str) -> tuple[str, list[dict], list[str]]:
        draft, _ = self.llm.structured(SYSTEM, user, GeneratedRules, reasoning_effort="medium")
        text = draft.yaml.strip().removeprefix("```yaml").removeprefix("```").removesuffix("```").strip()
        errors: list[str] = []
        rules: list[dict] = []
        try:
            ruleset = parse_rules_yaml(text)
            rules = [r.model_dump() for r in ruleset.rules]
            unknown = {z for r in ruleset.rules for z in (getattr(r, "zones", "*") if getattr(r, "zones", "*") != "*" else [])
                       if z != "restricted" and self.site.zone(z) is None}
            if unknown:
                errors.append(f"unknown zone ids: {sorted(unknown)}")
        except ValidationError as e:
            errors += [f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in e.errors()]
        except Exception as e:  # YAML syntax or template errors
            errors.append(str(e))
        return text, rules, errors
