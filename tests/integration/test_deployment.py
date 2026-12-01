"""Public-deployment behaviour: daily limits and seeding demo data on an empty database."""

import shutil
import time

from fastapi.testclient import TestClient

from tests.integration.conftest import ROOT

SCENARIO = (ROOT / "scenarios/day_and_night_patrol.txt").read_text()


def _mission(client):
    return client.post("/api/v1/missions", json={"name": "t", "drone_id": "d1", "scenario_text": SCENARIO,
                                                 "start_date": "2026-11-30", "replay_speed": 0})


def test_daily_limits_return_429_after_the_cap(settings, clean_db, fake_llm):
    from main import create_app

    s = settings.model_copy(update={"daily_ai_limit": 1, "daily_mission_limit": 1})
    with TestClient(create_app(s, llm=fake_llm)) as c:
        assert _mission(c).status_code == 202
        r = _mission(c)
        assert r.status_code == 429 and r.json()["error_code"] == "DAILY_LIMIT_REACHED"
        fake_llm.rules_yaml = ("rules:\n  - id: r\n    type: dwell\n    classes: [person]\n    zones: [perimeter]\n"
                               "    min_seconds: 60\n    severity: high\n    message: '{subject} at {zone}, {time}.'\n")
        assert c.post("/api/v1/rules/generate", json={"policy": "x"}).status_code == 200
        r = c.post("/api/v1/rules/generate", json={"policy": "x"})
        assert r.status_code == 429 and "resets at 00:00 UTC" in r.json()["message"]


def test_no_limit_when_zero(client):
    for _ in range(3):
        assert _mission(client).status_code == 202


def test_seed_loads_patrol_and_video_once(settings, clean_db, fake_llm, tmp_path):
    from main import create_app

    shutil.copytree(ROOT / "data/bundles/truck_gate", tmp_path / "bundles/truck_gate")
    s = settings.model_copy(update={"seed_demo_data": True, "data_dir": tmp_path})
    for _ in range(2):  # second start must not seed again
        with TestClient(create_app(s, llm=fake_llm)) as c:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                items = c.get("/api/v1/missions").json()["items"]
                if len(items) == 2 and all(m["status"] == "completed" for m in items):
                    break
                time.sleep(0.2)
    items = c.get("/api/v1/missions").json()["items"]
    assert sorted(m["source"] for m in items) == ["text", "video"]
    assert c.get("/api/v1/alerts").json()["pagination"]["total_count"] == 6
