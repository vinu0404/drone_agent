import pytest

from ingest.scenario_parser import ScenarioError, parse_scenario


def test_parse_basic_scenario_and_midnight_rollover(site, day):
    text = """
    # night patrol
    Time: 23:58, Location: Main Gate, Altitude: 40, Battery: 96
    Frame 1: Person in a black hoodie standing at the main gate
    Time: 00:01, Location: Gate, Altitude: 40, Battery: 95
    Frame 2: Person in a black hoodie still standing at the gate
    """
    tl = parse_scenario(text, site, "drone-1", day)
    assert len(tl.telemetry) == 2 and len(tl.frames) == 2
    assert tl.telemetry[1].ts.date().isoformat() == "2026-12-01"
    assert (tl.frames[1].ts - tl.frames[0].ts).total_seconds() == 180
    assert tl.frames[0].zone == "main_gate"
    assert tl.telemetry[0].battery_pct == 96


def test_frame_zone_from_description_overrides_location(site, day):
    tl = parse_scenario("Time: 12:00, Location: Parking\nFrame 1: Blue Ford F150 spotted at garage", site, "d", day)
    assert tl.frames[0].zone == "garage"


def test_frame_with_own_time(site, day):
    tl = parse_scenario("Time: 12:00, Location: Parking\nFrame 1 (12:00:30): Red car parked", site, "d", day)
    assert tl.frames[0].ts.second == 30


def test_errors_reported_with_line_numbers(site, day):
    text = "Frame 1: car\nTime: 25:00, Location: Gate\nTime: 10:00, Location: Moon\nhello"
    with pytest.raises(ScenarioError) as exc:
        parse_scenario(text, site, "d", day)
    lines = [d["line"] for d in exc.value.details]
    assert lines == [1, 2, 3, 4]


def test_units_and_flags(site, day):
    tl = parse_scenario("Time: 10:00, Location: Dock, Battery: 18%, Altitude: 35m, GPS: lost, Link: -95dBm\nFrame 1: nothing", site, "d", day)
    s = tl.telemetry[0]
    assert (s.battery_pct, s.alt_m, s.gps_fix, s.link_rssi_dbm) == (18, 35, False, -95)


def test_generated_scenarios_are_deterministic_and_parse(site, day):
    from simulation.generator import generate_scenario

    a = generate_scenario(site, day, hours=3, seed=7)
    assert a == generate_scenario(site, day, hours=3, seed=7)
    assert a != generate_scenario(site, day, hours=3, seed=8)
    tl = parse_scenario(a, site, "d", day)
    assert len(tl.frames) == 3 * 4 * 13  # 4 patrols/h, 1 dock frame + 12 patrol frames each
