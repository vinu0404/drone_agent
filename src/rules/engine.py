"""Deterministic rule engine (ADR-003). Pure Python, no I/O: the pipeline feeds it track
updates and telemetry, and it returns alert drafts. One engine instance per mission."""

import operator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

from common.site import Site
from common.timeutil import hhmm, in_daily_window, parse_clock
from pipeline.models import TelemetrySample
from rules.models import (
    DwellRule,
    GeofenceRule,
    RepeatVisitRule,
    RuleSet,
    TelemetryThresholdRule,
    TimeWindowRule,
    ZoneEntryRule,
)
from tracking.naming import count_word, subject
from tracking.text_tracker import TrackUpdate

_OPS = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge, "==": operator.eq}
_TEMPLATE_FIELDS = {"subject": "Person", "zone": "main gate", "time": "00:01", "value": "1", "count": 2, "count_word": "twice"}


@dataclass
class AlertDraft:
    rule_id: str
    severity: str
    ts: datetime
    zone: str | None
    message: str
    dedup_key: str
    track_key: str | None = None
    entity_id: int | None = None
    details: dict[str, Any] = field(default_factory=dict)


def load_rules(path: Path) -> RuleSet:
    return parse_rules_yaml(Path(path).read_text())


def parse_rules_yaml(text: str) -> RuleSet:
    raw = yaml.safe_load(text) or {}
    ruleset = RuleSet.model_validate(raw)
    for rule in ruleset.rules:
        try:
            rule.message.format(**_TEMPLATE_FIELDS)
        except (KeyError, IndexError, ValueError) as e:
            raise ValueError(f"rule {rule.id}: bad message template ({e})") from e
    return ruleset


class RuleEngine:
    def __init__(self, ruleset: RuleSet, site: Site):
        self.rules = [r for r in ruleset.rules if r.enabled]
        self.site = site
        self._last_fired: dict[str, datetime] = {}
        self._telemetry_active: dict[str, bool] = {}
        self._windows = {
            r.id: (parse_clock(r.start), parse_clock(r.end)) for r in self.rules if isinstance(r, TimeWindowRule)
        }

    # ---- objects -------------------------------------------------------------------------
    def on_track_update(self, update: TrackUpdate, ts: datetime, visits_in_window: dict[str, int] | None = None) -> list[AlertDraft]:
        """Evaluate object rules for one tracked object in one frame.

        visits_in_window: rule_id -> number of visits of this track's entity within that
        rule's window (only for repeat_visits rules; computed by the caller from the DB).
        """
        t = update.track
        drafts: list[AlertDraft] = []
        arrived = update.is_new or update.zone_changed
        for rule in self.rules:
            if isinstance(rule, (TelemetryThresholdRule, GeofenceRule)):
                continue
            if t.object_class not in rule.classes or not self._zone_matches(rule.zones, t.zone):
                continue

            if isinstance(rule, DwellRule):
                dwell = (ts - t.zone_entered_at).total_seconds()
                if dwell >= rule.min_seconds:
                    key = f"{rule.id}:{t.track_key}:{t.zone}:{t.zone_entered_at.isoformat()}"
                    drafts += self._fire(rule, key, ts, t.zone, t, {"dwell_s": int(dwell)}, once=True)
            elif isinstance(rule, ZoneEntryRule) and arrived:
                drafts += self._fire(rule, f"{rule.id}:{t.track_key}:{t.zone}", ts, t.zone, t, {})
            elif isinstance(rule, TimeWindowRule):  # presence during the window, not only arrival
                start, end = self._windows[rule.id]
                if in_daily_window(ts, self.site.timezone, start, end):
                    drafts += self._fire(rule, f"{rule.id}:{t.track_key}", ts, t.zone, t, {})
            elif isinstance(rule, RepeatVisitRule) and update.is_new and t.entity_id is not None:
                visits = (visits_in_window or {}).get(rule.id, 0)
                if visits >= rule.min_visits:
                    drafts += self._fire(
                        rule, f"{rule.id}:entity{t.entity_id}", ts, t.zone, t,
                        {"visits": visits, "window_hours": rule.window_hours}, count=visits,
                    )
        return drafts

    # ---- drone telemetry -----------------------------------------------------------------
    def on_telemetry(self, sample: TelemetrySample) -> list[AlertDraft]:
        drafts: list[AlertDraft] = []
        for rule in self.rules:
            if isinstance(rule, TelemetryThresholdRule):
                value = getattr(sample, rule.field)
                if value is None:
                    continue
                active = bool(_OPS[rule.op](value, rule.value))
                shown = f"{value:.0f}" if isinstance(value, float) else str(value).lower()
            elif isinstance(rule, GeofenceRule):
                active = not self.site.inside_geofence(sample.lat, sample.lon)
                shown = f"{sample.lat:.5f}, {sample.lon:.5f}"
            else:
                continue
            was_active = self._telemetry_active.get(rule.id, False)
            self._telemetry_active[rule.id] = active
            if active and not was_active:  # edge-triggered: one alert per excursion (plus cooldown)
                drafts += self._fire(
                    rule, f"{rule.id}:{sample.drone_id}", sample.ts, sample.zone, None,
                    {"value": shown, "drone_id": sample.drone_id}, value=shown,
                )
        return drafts

    # ---- helpers -------------------------------------------------------------------------
    def _zone_matches(self, zones, zone_id: str | None) -> bool:
        if zones == "*":
            return True
        if zone_id is None:
            return False
        if zone_id in zones:
            return True
        z = self.site.zone(zone_id)
        return "restricted" in zones and z is not None and z.restricted

    def _fire(self, rule, key: str, ts: datetime, zone: str | None, track, details: dict,
              once: bool = False, count: int = 0, value: str = "") -> list[AlertDraft]:
        last = self._last_fired.get(key)
        if last is not None and (once or ts - last < timedelta(seconds=rule.cooldown_s)):
            return []
        self._last_fired[key] = ts
        subj = subject(track.object_class, track.label, track.attributes) if track else "Drone"
        message = rule.message.format(
            subject=subj, zone=self.site.zone_name(zone), time=hhmm(ts, self.site.timezone),
            value=value, count=count, count_word=count_word(count),
        )
        return [
            AlertDraft(
                rule_id=rule.id, severity=rule.severity, ts=ts, zone=zone, message=message, dedup_key=key,
                track_key=track.track_key if track else None, entity_id=track.entity_id if track else None,
                details=details,
            )
        ]
