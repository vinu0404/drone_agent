"""Parse a text-simulated patrol into a MissionTimeline.

Format (one item per line; blank lines and '#' comments ignored):

    Date: 2026-11-30                     optional; defaults to the mission start date
    Time: 23:58, Location: Main Gate, Altitude: 40, Battery: 96, GPS: ok, Link: -60
    Frame 1: Person in a black hoodie standing at the main gate
    Frame 2 (23:59:30): Person still at the gate, looking around

`Time:` lines are telemetry samples. `Frame N:` lines describe what the camera sees at the
time of the latest `Time:` line (or at the time in brackets). Location may be a zone name
or alias; Lat/Lon override it.
"""

import re
from datetime import date, datetime

from common.errors import BadRequestError
from common.site import Site
from common.timeutil import MissionClock, parse_clock
from ingest.description_parser import parse_description
from pipeline.models import FrameObservation, MissionTimeline, TelemetrySample

_FRAME_RE = re.compile(r"^frame\s+(\d+)\s*(?:\((\d{1,2}:\d{2}(?::\d{2})?)\))?\s*:\s*(.+)$", re.IGNORECASE)
_DATE_RE = re.compile(r"^date\s*:\s*(\d{4}-\d{2}-\d{2})\s*$", re.IGNORECASE)
_FIELD_RE = re.compile(r"\s*([A-Za-z ]+?)\s*:\s*([^,]+)")

_NUMBER_RE = re.compile(r"(-?\d+(?:\.\d+)?)\s*(?:%|m|dbm|m/s|deg)?")

MAX_LINES = 200_000


class ScenarioError(BadRequestError):
    error_code = "SCENARIO_INVALID"


def _parse_fields(line: str) -> dict[str, str]:
    return {k.strip().lower(): v.strip() for k, v in _FIELD_RE.findall(line)}


def parse_scenario(text: str, site: Site, drone_id: str, start_date: date) -> MissionTimeline:
    lines = text.splitlines()
    if len(lines) > MAX_LINES:
        raise ScenarioError(f"scenario has {len(lines)} lines; the limit is {MAX_LINES}")

    errors: list[dict] = []
    clock: MissionClock | None = None
    current: TelemetrySample | None = None
    telemetry: list[TelemetrySample] = []
    frames: list[FrameObservation] = []
    seen_frames: set[int] = set()

    def fail(lineno: int, reason: str) -> None:
        errors.append({"line": lineno, "reason": reason})

    for lineno, raw in enumerate(lines, start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue

        if m := _DATE_RE.match(line):
            if clock is not None:
                fail(lineno, "Date must come before the first Time line")
                continue
            try:
                start_date = date.fromisoformat(m.group(1))
            except ValueError:
                fail(lineno, f"invalid date '{m.group(1)}'")
            continue

        if line.lower().startswith("time"):
            fields = _parse_fields(line)
            try:
                t = parse_clock(fields.get("time", ""))
            except ValueError as e:
                fail(lineno, str(e))
                continue
            if clock is None:
                clock = MissionClock(start_date, site.timezone)
            ts = clock.at(t)
            if telemetry and ts < telemetry[-1].ts:
                fail(lineno, f"time {fields['time']} goes backwards (previous {telemetry[-1].ts.time()})")
                continue
            try:
                sample = _telemetry_from_fields(fields, ts, site, drone_id)
            except ValueError as e:
                fail(lineno, str(e))
                continue
            telemetry.append(sample)
            current = sample
            continue

        if m := _FRAME_RE.match(line):
            frame_no, own_time, description = int(m.group(1)), m.group(2), m.group(3).strip()
            if frame_no in seen_frames:
                fail(lineno, f"duplicate frame number {frame_no}")
                continue
            if current is None and own_time is None:
                fail(lineno, "frame before any Time line")
                continue
            if own_time:
                if clock is None:
                    clock = MissionClock(start_date, site.timezone)
                try:
                    ts = clock.at(parse_clock(own_time))
                except ValueError as e:
                    fail(lineno, str(e))
                    continue
            else:
                ts = current.ts
            seen_frames.add(frame_no)
            zone = site.find_zone_in_text(description) or (current.zone if current else None)
            frames.append(
                FrameObservation(
                    frame_no=frame_no, ts=ts, caption=description, zone=zone,
                    objects=parse_description(description), source="text",
                )
            )
            continue

        fail(lineno, "unrecognised line; expected 'Time: …', 'Frame N: …', 'Date: …' or '# comment'")

    if errors:
        raise ScenarioError("Scenario has errors", details=errors)
    if not frames:
        raise ScenarioError("Scenario has no frames", details=[])

    frames.sort(key=lambda f: (f.ts, f.frame_no))
    return MissionTimeline(drone_id=drone_id, telemetry=telemetry, frames=frames)


def _telemetry_from_fields(fields: dict[str, str], ts: datetime, site: Site, drone_id: str) -> TelemetrySample:
    zone = site.resolve_zone(fields.get("location"))
    if "lat" in fields and "lon" in fields:
        lat, lon = float(fields["lat"]), float(fields["lon"])
        zone = site.zone_at(lat, lon)
    elif zone is not None:
        lat, lon = site.zone(zone).centroid
    elif "location" in fields:
        raise ValueError(f"unknown location '{fields['location']}'")
    else:
        raise ValueError("Time line needs a Location or Lat/Lon")

    gps = fields.get("gps", "ok").lower()
    if gps not in {"ok", "lost", "yes", "no"}:
        raise ValueError(f"GPS must be ok or lost, got '{fields['gps']}'")

    def num(key: str) -> float | None:
        if key not in fields:
            return None
        m = _NUMBER_RE.fullmatch(fields[key].strip().lower())
        if not m:
            raise ValueError(f"{key} must be a number, got '{fields[key]}'")
        return float(m.group(1))

    battery = num("battery")
    if battery is not None and not 0 <= battery <= 100:
        raise ValueError(f"battery must be 0–100, got {battery}")
    return TelemetrySample(
        ts=ts, drone_id=drone_id, lat=lat, lon=lon,
        alt_m=num("altitude") or 0.0, heading_deg=num("heading"), speed_mps=num("speed"),
        battery_pct=battery, gps_fix=gps in {"ok", "yes"}, link_rssi_dbm=num("link"), zone=zone,
    )
