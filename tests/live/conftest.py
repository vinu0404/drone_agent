import os

import pytest

from tests.integration.conftest import *  # noqa: F401,F403  (reuse DB fixtures)


@pytest.fixture
def live_client(database_url, clean_db, tmp_path):
    if os.environ.get("RUN_LIVE_LLM") != "1" or not os.environ.get("OPENAI_API_KEY"):
        pytest.skip("set RUN_LIVE_LLM=1 and OPENAI_API_KEY to call the real API")
    from fastapi.testclient import TestClient

    from common.config import Settings
    from main import create_app
    from tests.integration.conftest import ROOT

    settings = Settings(database_url=database_url, app_env="test", data_dir=tmp_path, log_level="WARNING",
                        site_config_path=ROOT / "config" / "site.yaml", rules_path=ROOT / "config" / "rules.yaml")
    with TestClient(create_app(settings)) as c:
        yield c
