"""The demo scenario through the real API and Postgres: logs, alerts, index, entities."""

import pytest

pytestmark = pytest.mark.db

EXPECTED_ALERTS = {
    ("restricted_zone_entry", "Person entered restricted fuel depot, 12:10."),
    ("repeated_vehicle", "Blue Ford F150 entered twice today, now at main gate, 14:40."),
    ("night_activity", "Person detected at main gate at night, 00:00."),
    ("loitering", "Person loitering at main gate, 00:01."),
    ("low_battery", "Drone battery low (19%) at perimeter fence, 00:03."),
    ("link_weak", "Drone control link weak (-93 dBm) at perimeter fence, 00:03."),
}


def test_demo_scenario_raises_exactly_the_expected_alerts(client, run_scenario):
    m = run_scenario("scenarios/day_and_night_patrol.txt")
    assert m["frame_count"] == 16
    alerts = client.get("/api/v1/alerts", params={"mission_id": m["id"], "page_size": 100}).json()["items"]
    assert {(a["rule_id"], a["message"]) for a in alerts} == EXPECTED_ALERTS
    loiter = next(a for a in alerts if a["rule_id"] == "loitering")
    assert loiter["frame_id"] is not None and loiter["severity"] == "high"


def test_logs_have_spec_format_and_track_movement(client, run_scenario):
    m = run_scenario("scenarios/day_and_night_patrol.txt")
    logs = client.get(f"/api/v1/missions/{m['id']}/logs", params={"page_size": 100}).json()["items"]
    messages = [l["message"] for l in logs]
    assert "Blue Ford F150 spotted at main gate, 09:05." in messages
    assert "Blue Ford F150 moved from main gate to parking lot, 09:06." in messages
    assert "Red Toyota Hilux spotted at garage, 12:00." in messages
    assert "Person in black hoodie spotted at main gate, 23:58." in messages
    assert any(msg.startswith("Blue Ford F150 left parking lot") for msg in messages)
    # every open track is closed at the end of the mission
    appeared = sum(1 for l in logs if l["event_type"] == "object_appeared")
    left = sum(1 for l in logs if l["event_type"] == "object_left")
    assert appeared == left


def test_frame_index_queryable_by_object_time_and_zone(client, run_scenario):
    m = run_scenario("scenarios/day_and_night_patrol.txt")
    trucks = client.get("/api/v1/frames", params={"mission_id": m["id"], "label": "truck"}).json()
    assert [f["frame_no"] for f in trucks["items"]] == [2, 3, 6, 9]  # F150 x3 + Hilux (a pickup)
    gate = client.get("/api/v1/frames", params={"mission_id": m["id"], "zone": "gate", "object_class": "person"}).json()
    assert [f["frame_no"] for f in gate["items"]] == [12, 13, 14]
    night = client.get("/api/v1/frames", params={"mission_id": m["id"], "start": "2026-12-01T00:00:00+05:30"}).json()
    assert [f["frame_no"] for f in night["items"]] == [13, 14, 15, 16]
    blue = client.get("/api/v1/frames", params={"mission_id": m["id"], "color": "blue"}).json()
    assert [f["frame_no"] for f in blue["items"]] == [2, 3, 9]


def test_search_show_all_truck_events_without_embeddings(client, run_scenario):
    m = run_scenario("scenarios/day_and_night_patrol.txt")
    r = client.get("/api/v1/search", params={"q": "show all truck events", "mission_id": m["id"], "limit": 10}).json()
    assert r["degraded"] is True  # no API key in tests: full-text + object legs only
    assert {h["frame_no"] for h in r["results"]} >= {2, 3, 9}
    hoodie = client.get("/api/v1/search", params={"q": "black hoodie", "mission_id": m["id"]}).json()
    assert {h["frame_no"] for h in hoodie["results"]} == {12, 13, 14}


def test_vehicle_reidentified_across_visits(client, run_scenario):
    run_scenario("scenarios/day_and_night_patrol.txt")
    ents = client.get("/api/v1/entities", params={"object_class": "vehicle", "min_visits": 2}).json()["items"]
    assert [e["label"] for e in ents] == ["Blue Ford F150"]
    detail = client.get(f"/api/v1/entities/{ents[0]['id']}").json()
    assert [v["first_zone"] for v in detail["visits"]] == ["main_gate", "main_gate"]


def test_lookalike_workers_are_two_identities(client, run_scenario):
    run_scenario("scenarios/day_and_night_patrol.txt")
    people = client.get("/api/v1/entities", params={"object_class": "person"}).json()["items"]
    vests = [p for p in people if "orange vests" in p["label"]]
    assert len(vests) == 2 and all(p["visit_count"] == 1 for p in vests)


def test_acknowledge_alert_and_not_found(client, run_scenario):
    m = run_scenario("scenarios/day_and_night_patrol.txt")
    alert = client.get("/api/v1/alerts", params={"mission_id": m["id"]}).json()["items"][0]
    r = client.post(f"/api/v1/alerts/{alert['id']}/acknowledge")
    assert r.status_code == 200 and r.json()["status"] == "acknowledged"
    assert client.get("/api/v1/alerts", params={"mission_id": m["id"], "status": "acknowledged"}).json()["pagination"]["total_count"] == 1
    r = client.post("/api/v1/alerts/999999/acknowledge")
    assert r.status_code == 404 and r.json()["error_code"] == "ALERT_NOT_FOUND"


def test_bad_scenario_rejected_with_line_numbers(client):
    r = client.post("/api/v1/missions", json={"name": "x", "drone_id": "d1", "scenario_text": "Frame 1: car\nbanana"})
    assert r.status_code == 400
    body = r.json()
    assert body["error_code"] == "SCENARIO_INVALID" and [d["line"] for d in body["details"]] == [1, 2]


def test_validation_and_not_found_errors(client):
    r = client.post("/api/v1/missions", json={"name": "", "drone_id": "bad id!", "scenario_text": "x"})
    assert r.status_code == 422 and r.json()["error_code"] == "VALIDATION_ERROR"
    assert client.get("/api/v1/missions/424242").json()["error_code"] == "MISSION_NOT_FOUND"
    assert client.get("/api/v1/frames/424242").status_code == 404
    assert client.get("/api/v1/frames", params={"page_size": 1000}).status_code == 422


def test_health_and_ready(client):
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/ready").json()["db"] == "ok"


def test_llm_down_alerts_still_raised_and_llm_endpoints_503(client, run_scenario):
    # this client has no API key: indexing and alerts must still work, LLM endpoints fail cleanly
    mission = run_scenario("scenarios/day_and_night_patrol.txt")
    assert client.get("/api/v1/alerts", params={"mission_id": mission["id"]}).json()["pagination"]["total_count"] == 6
    r = client.post("/api/v1/agent/chat", json={"message": "anything at the gate?"})
    assert r.status_code == 503 and r.json()["error_code"] == "LLM_UNAVAILABLE"


def test_bundle_path_cannot_escape_data_dir(client):
    r = client.post("/api/v1/missions/video", json={
        "name": "x", "drone_id": "d1", "bundle_dir": "../../etc", "start_time": "2026-11-20T10:00:00+05:30"})
    assert r.status_code == 400 and r.json()["error_code"] == "BUNDLE_INVALID"
