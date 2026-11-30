from datetime import datetime, timedelta, timezone

import pytest

from ingest.description_parser import parse_description
from pipeline.models import TelemetrySample
from rules.engine import RuleEngine, parse_rules_yaml
from tracking.text_tracker import TextTracker

IST = timezone(timedelta(hours=5, minutes=30))


def run(engine, tracker, desc, ts, zone, visits=None):
    alerts = []
    for u in tracker.update(parse_description(desc), ts, zone):
        alerts += engine.on_track_update(u, ts, visits)
    return alerts


@pytest.fixture
def engine(ruleset, site):
    return RuleEngine(ruleset, site)


@pytest.fixture
def tracker():
    return TextTracker("m1-", timedelta(minutes=10))


def test_loitering_not_at_2m59s_but_at_3m(engine, tracker):
    t0 = datetime(2026, 11, 30, 14, 0, tzinfo=IST)
    assert run(engine, tracker, "Person standing", t0, "main_gate") == []
    assert run(engine, tracker, "Person standing", t0 + timedelta(seconds=179), "main_gate") == []
    alerts = run(engine, tracker, "Person standing", t0 + timedelta(seconds=180), "main_gate")
    assert [a.message for a in alerts] == ["Person loitering at main gate, 14:03."]
    # same stay -> no duplicate
    assert run(engine, tracker, "Person standing", t0 + timedelta(seconds=240), "main_gate") == []


def test_spec_example_midnight_loitering_alert(engine, tracker):
    t0 = datetime(2026, 11, 30, 23, 58, tzinfo=IST)
    first = run(engine, tracker, "Person in black hoodie at gate", t0, "main_gate")
    assert [a.rule_id for a in first] == []  # 23:58 is before the night window
    later = run(engine, tracker, "Person in black hoodie at gate", t0 + timedelta(minutes=3), "main_gate")
    assert "Person loitering at main gate, 00:01." in [a.message for a in later]


def test_night_activity_window_crosses_midnight_and_cooldown(engine, tracker):
    t = datetime(2026, 12, 1, 0, 30, tzinfo=IST)
    a = run(engine, tracker, "Red car", t, "parking")
    assert [x.rule_id for x in a] == ["night_activity"]
    assert a[0].message == "Red car detected at parking lot at night, 00:30."
    # moves zone 5 min later: still within the 30 min cooldown for the same track
    assert run(engine, tracker, "Red car", t + timedelta(minutes=5), "garage") == []
    day = datetime(2026, 12, 1, 12, 0, tzinfo=IST)
    assert run(engine, TextTracker("m2-", timedelta(minutes=10)), "Red car", day, "parking") == []


def test_restricted_zone_entry(engine, tracker):
    t = datetime(2026, 11, 30, 15, 0, tzinfo=IST)
    a = run(engine, tracker, "Man walking", t, "restricted_area")
    assert [x.message for x in a] == ["Person entered restricted fuel depot, 15:00."]
    assert a[0].severity == "critical"


def test_repeated_vehicle_needs_entity_and_visit_count(engine, tracker):
    t = datetime(2026, 11, 30, 14, 40, tzinfo=IST)
    updates = tracker.update(parse_description("Blue Ford F150 at gate"), t, "main_gate")
    updates[0].track.entity_id = 7
    alerts = engine.on_track_update(updates[0], t, {"repeated_vehicle": 2})
    assert [a.message for a in alerts] == ["Blue Ford F150 entered twice today, now at main gate, 14:40."]
    assert alerts[0].entity_id == 7


def test_telemetry_rules_are_edge_triggered(engine):
    def sample(minute, **kw):
        base = dict(ts=datetime(2026, 11, 30, 10, minute, tzinfo=IST), drone_id="d1", lat=12.9715, lon=77.5945, zone="dock")
        return TelemetrySample(**{**base, **kw})

    assert engine.on_telemetry(sample(0, battery_pct=50)) == []
    low = engine.on_telemetry(sample(1, battery_pct=18))
    assert [a.message for a in low] == ["Drone battery low (18%) at drone dock, 10:01."]
    assert engine.on_telemetry(sample(2, battery_pct=17)) == []  # still low: no repeat
    gps = engine.on_telemetry(sample(3, battery_pct=17, gps_fix=False))
    assert [a.rule_id for a in gps] == ["gps_lost"]
    out = engine.on_telemetry(sample(4, battery_pct=17, lat=12.9800, lon=77.6000))
    assert [a.rule_id for a in out] == ["geofence_breach"]


def test_bad_template_rejected():
    with pytest.raises(ValueError):
        parse_rules_yaml("rules:\n- {id: x1, type: zone_entry, classes: [person], message: '{nope}'}")


def test_duplicate_rule_ids_rejected():
    with pytest.raises(ValueError):
        parse_rules_yaml(
            "rules:\n- {id: x1, type: geofence, message: a}\n- {id: x1, type: geofence, message: b}"
        )


def test_summary_checker(site):
    from context.checker import check_summary

    src = "- Blue Ford F150 moved from main gate to parking lot, 09:06.\n- White van spotted at parking lot, 09:06."
    assert check_summary("The blue Ford F150 drove from the main gate to the parking lot at 09:06.", src, site) == []
    problems = check_summary("A red motorcycle waited at the fuel depot.", src, site)
    assert any("fuel depot" in p for p in problems) and any("motorcycle" in p for p in problems)
    assert check_summary("No people were seen.", src, site) == []


def test_wildcard_zone_list_normalised():
    rs = parse_rules_yaml("rules:\n- {id: n1, type: zone_entry, classes: [person], zones: ['*'], message: '{subject}, {time}.'}")
    assert rs.rules[0].zones == "*"
