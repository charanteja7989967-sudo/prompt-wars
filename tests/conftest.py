"""Shared fixtures: force the deterministic rule-based agents (no Gemini, no network)."""
from __future__ import annotations

import os

# Must be set before backend modules are imported: an empty key disables every Gemini call.
os.environ["GEMINI_API_KEY"] = ""

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from backend import main  # noqa: E402
from backend.world.state import world  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_world(monkeypatch):
    """Reset the in-memory world before every test and stub out live weather calls."""

    async def fake_live_weather():
        return {"ok": True, "source": "test"}

    monkeypatch.setattr(main, "check_live_weather_and_assess", fake_live_weather)
    world.load_seed()
    world.set_auto_mode(True)
    yield world


@pytest.fixture
def client():
    """HTTP client for the FastAPI app (lifespan loops are not started)."""
    return TestClient(main.app)
