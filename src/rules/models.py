"""Alert rule schema. Rules live in YAML (config/rules.yaml) and are validated with these models."""

from typing import Annotated, Literal

from pydantic import Field, field_validator

from common.data_model import BaseModel
from common.timeutil import parse_clock

Severity = Literal["low", "medium", "high", "critical"]
ClassName = Literal["person", "vehicle", "animal", "other"]


class _RuleBase(BaseModel):
    id: str = Field(pattern=r"^[a-z][a-z0-9_]{1,49}$")
    description: str = ""
    severity: Severity = "medium"
    enabled: bool = True
    cooldown_s: int = Field(default=600, ge=0)
    message: str  # template; fields: subject, zone, time, value, count, count_word


class _ObjectRule(_RuleBase):
    classes: list[ClassName] = Field(min_length=1)
    zones: list[str] | Literal["*"] = "*"

    @field_validator("zones", mode="before")
    @classmethod
    def _wildcard(cls, v):
        # LLM drafts often write ["*"]; treat it as the "*" wildcard.
        return "*" if isinstance(v, list) and "*" in v else v


class DwellRule(_ObjectRule):
    """Loitering: an object stays in one zone for at least min_seconds."""

    type: Literal["dwell"]
    min_seconds: int = Field(ge=1)


class ZoneEntryRule(_ObjectRule):
    """An object appears in, or moves into, one of the zones."""

    type: Literal["zone_entry"]


class TimeWindowRule(_ObjectRule):
    """An object is seen during a daily time window, e.g. 00:00–05:00 (cooldown per track)."""

    type: Literal["time_window"]
    start: str
    end: str

    @field_validator("start", "end")
    @classmethod
    def _valid_clock(cls, v: str) -> str:
        parse_clock(v)
        return v


class RepeatVisitRule(_ObjectRule):
    """The same entity (re-identified across visits) is seen on at least min_visits visits within window_hours."""

    type: Literal["repeat_visits"]
    min_visits: int = Field(ge=2)
    window_hours: float = Field(default=24, gt=0)


class TelemetryThresholdRule(_RuleBase):
    """Drone safety: a telemetry field crosses a threshold."""

    type: Literal["telemetry_threshold"]
    field: Literal["battery_pct", "alt_m", "link_rssi_dbm", "speed_mps", "gps_fix"]
    op: Literal["<", "<=", ">", ">=", "=="]
    value: float | bool


class GeofenceRule(_RuleBase):
    """Drone safety: the drone leaves the property geofence."""

    type: Literal["geofence"]


Rule = Annotated[
    DwellRule | ZoneEntryRule | TimeWindowRule | RepeatVisitRule | TelemetryThresholdRule | GeofenceRule,
    Field(discriminator="type"),
]


class RuleSet(BaseModel):
    rules: list[Rule]

    @field_validator("rules")
    @classmethod
    def _unique_ids(cls, rules: list) -> list:
        ids = [r.id for r in rules]
        dupes = {i for i in ids if ids.count(i) > 1}
        if dupes:
            raise ValueError(f"duplicate rule ids: {sorted(dupes)}")
        return rules
