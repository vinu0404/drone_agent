from datetime import date
from pathlib import Path

import pytest

from common.site import load_site
from rules.engine import load_rules

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session")
def site():
    return load_site(ROOT / "config" / "site.yaml")


@pytest.fixture(scope="session")
def ruleset():
    return load_rules(ROOT / "config" / "rules.yaml")


@pytest.fixture
def day():
    return date(2026, 11, 30)
