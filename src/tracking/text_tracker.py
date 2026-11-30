"""Assign stable track keys to objects in text-simulated frames.

Video frames already carry ByteTrack ids. Text frames don't, so we link an object to the
most recent compatible track of the same class seen within `max_gap`:
- same class and label family;
- no conflicting attributes (colour, make, model, clothing: a missing value never conflicts);
- prefer the same zone, then the most recently seen track.
Each track is used at most once per frame. Tracks unseen for longer than `max_gap` expire.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from pipeline.models import ObjectObservation

_IDENTITY_KEYS = ("color", "make", "model", "clothing")


@dataclass
class TrackState:
    track_key: str
    object_class: str
    label: str
    attributes: dict[str, Any]
    first_seen: datetime
    last_seen: datetime
    first_zone: str | None
    zone: str | None
    zone_entered_at: datetime
    observation_count: int = 1
    entity_id: int | None = None


@dataclass
class TrackUpdate:
    track: TrackState
    is_new: bool
    zone_changed: bool
    previous_zone: str | None


@dataclass
class TextTracker:
    key_prefix: str
    max_gap: timedelta
    active: dict[str, TrackState] = field(default_factory=dict)
    _next_id: int = 1

    def expire(self, now: datetime) -> list[TrackState]:
        """Remove and return tracks not seen for longer than max_gap."""
        gone = [t for t in self.active.values() if now - t.last_seen > self.max_gap]
        for t in gone:
            del self.active[t.track_key]
        return gone

    def update(self, objects: list[ObjectObservation], ts: datetime, zone: str | None) -> list[TrackUpdate]:
        used: set[str] = set()
        updates: list[TrackUpdate] = []
        for obj in objects:
            track = None if obj.track_key else self._match(obj, zone, used)
            if obj.track_key:  # video: key comes from ByteTrack
                track = self.active.get(obj.track_key)
            if track is None:
                key = obj.track_key or f"{self.key_prefix}t{self._next_id}"
                self._next_id += 1
                track = TrackState(
                    track_key=key, object_class=obj.object_class, label=obj.label,
                    attributes=dict(obj.attributes), first_seen=ts, last_seen=ts,
                    first_zone=zone, zone=zone, zone_entered_at=ts,
                )
                self.active[key] = track
                updates.append(TrackUpdate(track, is_new=True, zone_changed=False, previous_zone=None))
            else:
                previous = track.zone
                changed = zone is not None and zone != track.zone
                if changed:
                    track.zone = zone
                    track.zone_entered_at = ts
                track.last_seen = ts
                track.observation_count += 1
                # Keep the more specific label ("vehicle" -> "pickup truck") and add new attributes.
                if track.label == "vehicle" and obj.label != "vehicle":
                    track.label = obj.label
                for k, v in obj.attributes.items():
                    if k == "activity" or k not in track.attributes:
                        track.attributes[k] = v
                updates.append(TrackUpdate(track, is_new=False, zone_changed=changed, previous_zone=previous))
            used.add(track.track_key)
            obj.track_key = track.track_key
        return updates

    def _match(self, obj: ObjectObservation, zone: str | None, used: set[str]) -> TrackState | None:
        candidates = [
            t for t in self.active.values()
            if t.track_key not in used
            and t.object_class == obj.object_class
            and _labels_compatible(t.label, obj.label)
            and not _attributes_conflict(t.attributes, obj.attributes)
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda t: (t.zone == zone, _shared_identity(t.attributes, obj.attributes), t.last_seen), reverse=True)
        return candidates[0]


def _labels_compatible(a: str, b: str) -> bool:
    if a == b or "vehicle" in (a, b):
        return True
    trucks = {"truck", "pickup truck"}
    return a in trucks and b in trucks


def _attributes_conflict(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return any(k in a and k in b and str(a[k]).lower() != str(b[k]).lower() for k in _IDENTITY_KEYS)


def _shared_identity(a: dict[str, Any], b: dict[str, Any]) -> int:
    return sum(1 for k in _IDENTITY_KEYS if k in a and k in b)
