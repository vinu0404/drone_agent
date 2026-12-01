"""Keyframe gate (ADR-004): decide which sampled frames go to the VLM.

A frame is a keyframe when it shows something the VLM has not described yet:
- a new track appears;
- a known track has not been described for `heartbeat_s` seconds (its activity may change);
- `max_gap_s` passed without any keyframe (one context frame, even if nothing moves).
Each keyframe lists only the tracks that need a description; every other object reuses the
cached attributes of its track. This makes VLM calls scale with new objects, not frames.
Pure Python, no model imports, so it is unit-tested on the host.
"""

from dataclasses import dataclass, field


@dataclass
class GateDecision:
    is_keyframe: bool
    describe_track_ids: list[int]
    reason: str


@dataclass
class KeyframeGate:
    heartbeat_s: float = 20.0
    max_gap_s: float = 60.0
    _described_at: dict[int, float] = field(default_factory=dict)
    _last_keyframe_t: float | None = None

    def decide(self, t: float, track_ids: list[int]) -> GateDecision:
        new = [tid for tid in track_ids if tid not in self._described_at]
        stale = [tid for tid in track_ids if tid in self._described_at and t - self._described_at[tid] >= self.heartbeat_s]
        reason = ""
        if new:
            reason = f"{len(new)} new track(s)"
        elif stale:
            reason = f"heartbeat for {len(stale)} track(s)"
        elif self._last_keyframe_t is None or t - self._last_keyframe_t >= self.max_gap_s:
            reason = "context refresh"
        if not reason:
            return GateDecision(False, [], "nothing new")
        describe = sorted(set(new) | set(stale))
        for tid in describe:
            self._described_at[tid] = t
        self._last_keyframe_t = t
        return GateDecision(True, describe, reason)
