"""Summary pyramid, AI rule generation, vector search and agent tools, with a fake LLM."""

import json

import pytest

from rules.engine import parse_rules_yaml

pytestmark = pytest.mark.db
SCENARIO = "scenarios/day_and_night_patrol.txt"


def test_summary_pyramid_built_once_per_window_and_verified(client_with_llm, run_scenario_llm):
    m = run_scenario_llm(SCENARIO)
    c = client_with_llm
    r = c.post(f"/api/v1/missions/{m['id']}/summaries/build")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["windows_built"] > 0 and body["one_line"]
    windows = c.get(f"/api/v1/missions/{m['id']}/summaries", params={"level": "window", "page_size": 100}).json()
    assert windows["pagination"]["total_count"] == body["windows_built"]
    assert all(w["verified"] for w in windows["items"])
    # a minute can hold only an alert (e.g. night activity of a person already being tracked)
    assert sum(1 for w in windows["items"] if w["event_ids"]) >= len(windows["items"]) - 2
    for level in ("segment", "mission", "one_line"):
        assert c.get(f"/api/v1/missions/{m['id']}/summaries", params={"level": level}).json()["pagination"]["total_count"] >= 1
    # second build: no window is summarised again (incremental, linear cost)
    calls_before = len(c.fake_llm.calls)
    again = c.post(f"/api/v1/missions/{m['id']}/summaries/build").json()
    assert again["windows_built"] == 0
    windows_prompted = [u for s, u in c.fake_llm.calls[calls_before:] if u.startswith("Minute starting")]
    assert windows_prompted == []


def test_summary_checker_rejects_invented_objects(client_with_llm, run_scenario_llm, fake_llm):
    m = run_scenario_llm(SCENARIO)
    fake_llm.calls.clear()
    fake_llm.summary_override = "A red motorcycle circled the fuel depot."  # nothing like that in window 1
    client_with_llm.post(f"/api/v1/missions/{m['id']}/summaries/build")
    first_user = fake_llm.calls[1][1]
    assert "rejected" in first_user  # retried with the checker's feedback


def test_summarise_requires_completed_mission(client_with_llm):
    assert client_with_llm.post("/api/v1/missions/999/summaries/build").status_code == 404


def test_rule_generation_validates_llm_output(client_with_llm, fake_llm):
    fake_llm.rules_yaml = (
        "rules:\n  - id: fence_loiter\n    type: dwell\n    classes: [person]\n    zones: [perimeter]\n"
        "    min_seconds: 120\n    severity: high\n    message: '{subject} loitering at {zone}, {time}.'\n"
    )
    r = client_with_llm.post("/api/v1/rules/generate", json={"policy": "Anyone at the fence for 2 minutes is loitering."}).json()
    assert r["valid"] and r["rules"][0]["min_seconds"] == 120
    parse_rules_yaml(r["yaml"])
    fake_llm.rules_yaml = "rules:\n  - id: bad\n    type: dwell\n    classes: [person]\n    zones: [moon]\n    min_seconds: 5\n    message: '{oops}'\n"
    bad = client_with_llm.post("/api/v1/rules/generate", json={"policy": "x"}).json()
    assert not bad["valid"] and bad["errors"]


def test_rule_generation_repairs_invalid_draft_once(client_with_llm, fake_llm):
    good = ("rules:\n  - id: fence_loiter\n    type: dwell\n    classes: [person]\n    zones: [perimeter]\n"
            "    min_seconds: 120\n    severity: high\n    message: '{subject} loitering at {zone}, {time}.'\n")
    fake_llm.rules_yaml = [good.replace("[perimeter]", "[moon]"), good]
    r = client_with_llm.post("/api/v1/rules/generate", json={"policy": "Anyone at the fence for 2 minutes is loitering."}).json()
    assert r["valid"] and r["rules"][0]["zones"] == ["perimeter"]
    repair_prompt = fake_llm.calls[-1][1]
    assert "failed validation" in repair_prompt and "moon" in repair_prompt


def test_vector_leg_used_when_embeddings_exist(client_with_llm, run_scenario_llm):
    m = run_scenario_llm(SCENARIO)
    r = client_with_llm.get("/api/v1/search", params={"q": "hoodie at the gate", "mission_id": m["id"]}).json()
    assert r["degraded"] is False
    top = r["results"][0]
    assert top["frame_no"] in (12, 13, 14) and "vector" in top["matched_by"]


def _tool(client, name):
    tools = client.app.state.container.agent.tools
    return next(t for t in tools if t.name == name)


def test_agent_tools_return_capped_grounded_json(client_with_llm, run_scenario_llm):
    m = run_scenario_llm(SCENARIO)
    c = client_with_llm
    alerts = json.loads(_tool(c, "get_alerts").invoke({"mission_id": m["id"], "rule_id": "loitering"}))
    assert alerts["total_alerts"] == 1 and alerts["alerts"][0]["message"] == "Person loitering at main gate, 00:01."
    trucks = json.loads(_tool(c, "list_frames").invoke({"mission_id": m["id"], "label": "truck", "limit": 2}))
    assert trucks["total_frames"] == 4 and len(trucks["frames"]) == 2  # total is exact, rows are capped
    counts = json.loads(_tool(c, "count_objects").invoke({"mission_id": m["id"], "group_by": "object_class"}))
    by = {row["group"]: (row["distinct_objects"], row["visits"]) for row in counts["counts"]}
    assert by["vehicle"] == (3, 4)  # F150 counted once though it visited twice; + van + Hilux
    assert by["person"] == (4, 4)
    ents = json.loads(_tool(c, "find_entities").invoke({"description": "blue ford", "mission_id": m["id"], "min_visits": 2}))
    assert ents["entities"][0]["visits_in_mission"] == 2
    hist = json.loads(_tool(c, "entity_history").invoke({"entity_id": ents["entities"][0]["entity_id"], "mission_id": m["id"]}))
    assert [v["from"] for v in hist["visits"]] == ["09:05", "14:40"]
    bad = json.loads(_tool(c, "list_frames").invoke({"mission_id": m["id"], "start": "yesterday"}))
    assert "error" in bad
    look = json.loads(_tool(c, "look_at_frame").invoke({"frame_id": trucks["frames"][0]["frame_id"], "question": "colour?"}))
    assert look["answer"] is None and "no image" in look["note"]
