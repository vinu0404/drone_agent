"""Calls the real OpenAI API (gpt-5.6-luna + text-embedding-3-small). Run on demand:
    docker compose run --rm -e RUN_LIVE_LLM=1 tests pytest -q tests/live -s
"""

import pytest

from tests.integration.conftest import ROOT, wait_for_mission

pytestmark = pytest.mark.live_llm


def _mission(c):
    r = c.post("/api/v1/missions", json={"name": "live", "drone_id": "drone-1", "start_date": "2026-11-30",
                                          "scenario_text": (ROOT / "scenarios/day_and_night_patrol.txt").read_text()})
    return wait_for_mission(c, r.json()["id"], timeout_s=120)


def test_live_agent_answers_with_citations_and_follow_up(live_client):
    c = live_client
    m = _mission(c)
    alerts = {a["rule_id"]: a["id"] for a in c.get("/api/v1/alerts", params={"mission_id": m["id"]}).json()["items"]}

    r1 = c.post("/api/v1/agent/chat", json={"message": "What security alerts happened during the night?", "mission_id": m["id"]})
    assert r1.status_code == 200, r1.text
    a1 = r1.json()
    print("\nQ1:", a1["answer"], a1["citations"], a1["recommendations"], "tools:", a1["tool_calls"])
    assert "00:01" in a1["answer"] and a1["tool_calls"] >= 1
    assert {"kind": "alert", "id": alerts["loitering"]} in a1["citations"]
    assert a1["recommendations"]

    r2 = c.post("/api/v1/agent/chat", json={"message": "How long had that person been at the gate when it fired?",
                                            "thread_id": a1["thread_id"], "mission_id": m["id"]})
    a2 = r2.json()
    print("Q2:", a2["answer"], a2["citations"])
    assert "3" in a2["answer"] or "three" in a2["answer"].lower()

    r3 = c.post("/api/v1/agent/chat", json={"message": "Show all truck events today.", "mission_id": m["id"]})
    a3 = r3.json()
    print("Q3:", a3["answer"], a3["citations"])
    frame_ids = {cit["id"] for cit in a3["citations"] if cit["kind"] == "frame"}
    truck_frames = {f["id"] for f in c.get("/api/v1/frames", params={"mission_id": m["id"], "label": "truck"}).json()["items"]}
    assert frame_ids and frame_ids <= truck_frames

    r4 = c.post("/api/v1/agent/chat", json={"message": "How many times did the blue Ford F150 visit, and when?", "mission_id": m["id"]})
    a4 = r4.json()
    print("Q4:", a4["answer"])
    assert "09:05" in a4["answer"] and "14:40" in a4["answer"]


def test_live_summaries_and_rule_generation(live_client):
    c = live_client
    m = _mission(c)
    b = c.post(f"/api/v1/missions/{m['id']}/summaries/build").json()
    print("\nONE LINE:", b["one_line"], "\nMISSION:", b["mission_summary"])
    assert b["windows_built"] > 0 and len(b["one_line"].split()) <= 40
    windows = c.get(f"/api/v1/missions/{m['id']}/summaries", params={"level": "window", "page_size": 100}).json()["items"]
    verified = sum(w["verified"] for w in windows)
    print(f"verified windows: {verified}/{len(windows)}")
    assert verified == len(windows)

    policy = (ROOT / "config" / "security_policy.md").read_text()
    g = c.post("/api/v1/rules/generate", json={"policy": policy}).json()
    print("GENERATED RULES valid:", g["valid"], g["errors"], "\n", g["yaml"])
    assert g["valid"], g["errors"]
    types = {r["type"] for r in g["rules"]}
    assert {"dwell", "zone_entry", "time_window", "repeat_visits", "telemetry_threshold", "geofence"} <= types
