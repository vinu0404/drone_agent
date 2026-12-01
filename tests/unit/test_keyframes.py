import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from vision.keyframes import KeyframeGate  # noqa: E402


def test_new_tracks_trigger_keyframes_and_cache_otherwise():
    g = KeyframeGate(heartbeat_s=20, max_gap_s=60)
    d = g.decide(0.0, [1, 2])
    assert d.is_keyframe and d.describe_track_ids == [1, 2]
    assert not g.decide(0.5, [1, 2]).is_keyframe          # same objects: reuse descriptions
    d = g.decide(1.0, [1, 2, 3])
    assert d.is_keyframe and d.describe_track_ids == [3]  # only the newcomer is described
    d = g.decide(20.0, [1, 2, 3])
    assert d.is_keyframe and d.describe_track_ids == [1, 2]  # heartbeat for tracks described at t=0
    d = g.decide(21.0, [1, 2, 3])
    assert d.is_keyframe and d.describe_track_ids == [3]  # track 3 described at t=1
    calls = sum(g.decide(21.5 + i * 0.5, [1, 2, 3]).is_keyframe for i in range(20))
    assert calls == 0  # 20 sampled frames over 10 s, no VLM call needed


def test_empty_scene_gets_periodic_context_frame():
    g = KeyframeGate(heartbeat_s=20, max_gap_s=60)
    assert g.decide(0, []).is_keyframe
    assert not g.decide(30, []).is_keyframe
    assert g.decide(60, []).reason == "context refresh"
