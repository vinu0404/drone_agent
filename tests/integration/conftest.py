import os
import time
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from common.config import Settings

ROOT = Path(__file__).resolve().parents[2]
TABLES = "alerts, events, observations, tracks, entities, summaries, telemetry, frames, missions, usage_counters"


@pytest.fixture(scope="session")
def database_url():
    url = os.environ.get("DATABASE_URL", "")
    if "drone_test" not in url:
        pytest.skip("integration tests need DATABASE_URL pointing at the drone_test database")
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    command.upgrade(cfg, "head")
    return url


@pytest.fixture
def clean_db(database_url):
    engine = create_engine(database_url)
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
    engine.dispose()
    yield


@pytest.fixture
def settings(database_url, tmp_path):
    return Settings(
        database_url=database_url, openai_api_key=None, app_env="test",
        site_config_path=ROOT / "config" / "site.yaml", rules_path=ROOT / "config" / "rules.yaml",
        data_dir=tmp_path, log_level="WARNING",
    )


@pytest.fixture
def client(settings, clean_db):
    from main import create_app

    app = create_app(settings)
    with TestClient(app) as c:
        yield c


def wait_for_mission(client, mission_id: int, timeout_s: float = 20.0) -> dict:
    """Poll until the background replay finishes (test helper; the API is async by design)."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        m = client.get(f"/api/v1/missions/{mission_id}").json()
        if m["status"] in ("completed", "failed"):
            return m
        time.sleep(0.05)
    raise AssertionError(f"mission {mission_id} did not finish in {timeout_s}s")


@pytest.fixture
def run_scenario(client):
    def _run(path_or_text: str, name: str = "test", drone_id: str = "drone-1") -> dict:
        p = ROOT / path_or_text
        scenario = p.read_text() if p.is_file() else path_or_text
        r = client.post("/api/v1/missions", json={"name": name, "drone_id": drone_id, "scenario_text": scenario,
                                                  "start_date": "2026-11-30", "replay_speed": 0})
        assert r.status_code == 202, r.text
        m = wait_for_mission(client, r.json()["id"])
        assert m["status"] == "completed", m
        return m
    return _run


@pytest.fixture
def fake_llm():
    from tests.fakes import FakeLLM

    return FakeLLM()


@pytest.fixture
def client_with_llm(settings, clean_db, fake_llm):
    from main import create_app

    app = create_app(settings, llm=fake_llm)
    with TestClient(app) as c:
        c.fake_llm = fake_llm
        yield c


@pytest.fixture
def run_scenario_llm(client_with_llm):
    def _run(path: str) -> dict:
        scenario = (ROOT / path).read_text()
        r = client_with_llm.post("/api/v1/missions", json={"name": "t", "drone_id": "drone-1", "scenario_text": scenario,
                                                           "start_date": "2026-11-30", "replay_speed": 0})
        assert r.status_code == 202, r.text
        m = wait_for_mission(client_with_llm, r.json()["id"])
        assert m["status"] == "completed", m
        return m
    return _run
