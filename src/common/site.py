"""The monitored property: zones (polygons), geofence, limits and timezone, from config/site.yaml."""

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml


@dataclass(frozen=True)
class Zone:
    id: str
    name: str  # display name used in logs and alerts, e.g. "main gate"
    polygon: tuple[tuple[float, float], ...]  # (lat, lon) vertices
    restricted: bool = False
    aliases: tuple[str, ...] = ()

    @property
    def centroid(self) -> tuple[float, float]:
        lats = [p[0] for p in self.polygon]
        lons = [p[1] for p in self.polygon]
        return sum(lats) / len(lats), sum(lons) / len(lons)


@dataclass(frozen=True)
class Site:
    name: str
    timezone: ZoneInfo
    zones: tuple[Zone, ...]
    geofence: tuple[tuple[float, float], ...]
    max_altitude_m: float
    dock_zone: str
    _alias_index: dict[str, str] = field(default_factory=dict, compare=False)

    def zone(self, zone_id: str | None) -> Zone | None:
        return next((z for z in self.zones if z.id == zone_id), None)

    def zone_name(self, zone_id: str | None) -> str:
        z = self.zone(zone_id)
        return z.name if z else (zone_id or "unknown area")

    def zone_at(self, lat: float, lon: float) -> str | None:
        """First zone containing the point. Restricted zones are listed first in the config,
        so a point inside a restricted area inside a bigger zone resolves to the restricted one."""
        for z in self.zones:
            if point_in_polygon(lat, lon, z.polygon):
                return z.id
        return None

    def resolve_zone(self, text: str | None) -> str | None:
        """Map free text ('Gate', 'main gate', 'garage') to a zone id, or None."""
        if not text:
            return None
        return self._alias_index.get(_norm(text))

    def find_zone_in_text(self, text: str) -> str | None:
        """Longest zone alias that appears as whole words in `text`."""
        norm = f" {_norm(text)} "
        best: tuple[int, str] | None = None
        for alias, zone_id in self._alias_index.items():
            if f" {alias} " in norm and (best is None or len(alias) > best[0]):
                best = (len(alias), zone_id)
        return best[1] if best else None

    def inside_geofence(self, lat: float, lon: float) -> bool:
        return point_in_polygon(lat, lon, self.geofence)


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def point_in_polygon(lat: float, lon: float, polygon: tuple[tuple[float, float], ...]) -> bool:
    """Ray casting. Works for simple polygons at property scale (no antimeridian wrap)."""
    inside = False
    n = len(polygon)
    j = n - 1
    for i in range(n):
        yi, xi = polygon[i]
        yj, xj = polygon[j]
        if (yi > lat) != (yj > lat):
            x_cross = (xj - xi) * (lat - yi) / (yj - yi) + xi
            if lon < x_cross:
                inside = not inside
        j = i
    return inside


def load_site(path: Path) -> Site:
    raw = yaml.safe_load(Path(path).read_text())
    zones = []
    alias_index: dict[str, str] = {}
    for z in raw["zones"]:
        aliases = tuple(z.get("aliases", []))
        zone = Zone(
            id=z["id"],
            name=z["name"],
            polygon=tuple((float(p[0]), float(p[1])) for p in z["polygon"]),
            restricted=bool(z.get("restricted", False)),
            aliases=aliases,
        )
        if len(zone.polygon) < 3:
            raise ValueError(f"zone {zone.id} needs at least 3 vertices")
        zones.append(zone)
        for alias in (zone.id, zone.name, *aliases):
            alias_index[_norm(alias)] = zone.id
    site = Site(
        name=raw["name"],
        timezone=ZoneInfo(raw.get("timezone", "UTC")),
        zones=tuple(zones),
        geofence=tuple((float(p[0]), float(p[1])) for p in raw["geofence"]),
        max_altitude_m=float(raw.get("max_altitude_m", 120)),
        dock_zone=raw.get("dock_zone", zones[0].id),
        _alias_index=alias_index,
    )
    if site.zone(site.dock_zone) is None:
        raise ValueError(f"dock_zone '{site.dock_zone}' is not a defined zone")
    return site


@lru_cache
def get_site(path: str) -> Site:
    return load_site(Path(path))
