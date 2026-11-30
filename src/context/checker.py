"""Guard against hallucinated summaries: every zone and object type a summary mentions must
also appear in the text it was written from (the event lines or the child summaries)."""

from common.site import Site
from ingest.description_parser import parse_description

_GENERIC = {"vehicle", "person"}
_TRUCKS = {"truck", "pickup truck"}


def _zones_in(text: str, site: Site) -> set[str]:
    lowered = f" {text.lower().replace(',', ' ').replace('.', ' ')} "
    found = set()
    for zone in site.zones:
        names = {zone.name, zone.id.replace("_", " "), *zone.aliases}
        if any(f" {n.lower()} " in lowered for n in names if len(n) > 3):
            found.add(zone.id)
    return found


def _labels_in(text: str) -> set[str]:
    return {o.label for o in parse_description(text)}


def check_summary(summary: str, source: str, site: Site) -> list[str]:
    """Returns a list of problems (empty = OK)."""
    problems = []
    allowed_zones = _zones_in(source, site)
    for zone_id in _zones_in(summary, site) - allowed_zones:
        problems.append(f"mentions {site.zone_name(zone_id)}, which is not in the source events")
    allowed_labels = _labels_in(source)
    for label in _labels_in(summary) - _GENERIC:
        if label in allowed_labels or (label in _TRUCKS and allowed_labels & _TRUCKS):
            continue
        problems.append(f"mentions a {label}, which is not in the source events")
    return sorted(set(problems))
