"""Log lines for the event log (spec example: "Blue Ford F150 spotted at garage, 12:00.")."""

from datetime import datetime

from common.site import Site
from common.timeutil import hhmm
from tracking.naming import subject
from tracking.text_tracker import TrackState


def appeared(t: TrackState, ts: datetime, site: Site) -> str:
    return f"{subject(t.object_class, t.label, t.attributes, detailed=True)} spotted at {site.zone_name(t.zone)}, {hhmm(ts, site.timezone)}."


def moved(t: TrackState, previous_zone: str | None, ts: datetime, site: Site) -> str:
    who = subject(t.object_class, t.label, t.attributes, detailed=True)
    return f"{who} moved from {site.zone_name(previous_zone)} to {site.zone_name(t.zone)}, {hhmm(ts, site.timezone)}."


def left(t: TrackState, site: Site) -> str:
    who = subject(t.object_class, t.label, t.attributes, detailed=True)
    return f"{who} left {site.zone_name(t.zone)}, last seen {hhmm(t.last_seen, site.timezone)}."
