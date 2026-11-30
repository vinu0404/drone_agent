from datetime import datetime, timedelta, timezone

from ingest.description_parser import parse_description
from tracking.text_tracker import TextTracker

T0 = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)


def test_same_object_keeps_track_and_zone_change_is_reported():
    tr = TextTracker("m1-", timedelta(minutes=5))
    u1 = tr.update(parse_description("Blue Ford F150 at gate"), T0, "main_gate")
    u2 = tr.update(parse_description("Blue Ford F150 truck near the garage"), T0 + timedelta(minutes=1), "garage")
    assert u1[0].is_new and not u2[0].is_new
    assert u2[0].track.track_key == u1[0].track.track_key
    assert u2[0].zone_changed and u2[0].previous_zone == "main_gate"


def test_conflicting_colors_make_new_tracks():
    tr = TextTracker("m1-", timedelta(minutes=5))
    a = tr.update(parse_description("Red car"), T0, "parking")[0]
    b = tr.update(parse_description("Blue car"), T0 + timedelta(seconds=10), "parking")[0]
    assert b.is_new and a.track.track_key != b.track.track_key


def test_tracks_expire_after_gap():
    tr = TextTracker("m1-", timedelta(minutes=5))
    first = tr.update(parse_description("Red car"), T0, "parking")[0]
    gone = tr.expire(T0 + timedelta(minutes=6))
    assert [t.track_key for t in gone] == [first.track.track_key]
    again = tr.update(parse_description("Red car"), T0 + timedelta(minutes=6), "parking")[0]
    assert again.is_new


def test_two_people_two_tracks_matched_one_to_one():
    tr = TextTracker("m1-", timedelta(minutes=5))
    first = {u.track.track_key for u in tr.update(parse_description("Two people at the fence"), T0, "perimeter")}
    second = {u.track.track_key for u in tr.update(parse_description("Two people at the fence"), T0 + timedelta(minutes=1), "perimeter")}
    assert len(first) == 2 and first == second
