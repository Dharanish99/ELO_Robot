"""
Dashboard compatibility tests.
Verifies all endpoints and schemas required by ELO_Dashboard (SessionReportSummary,
restrictions, privacy, robot status, session time).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.ai.client import GroqClient
from app.ai.schemas import EmotionEnum, IntentEnum


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def test_health_has_server_time(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert "status" in data
    assert "serverTime" in data
    assert "components" in data


def test_robot_status_endpoints(client):
    for endpoint in ["/status", "/api/state"]:
        resp = client.get(endpoint)
        assert resp.status_code == 200
        data = resp.json()
        assert data["online"] is True
        assert data["state"] in ["stopped", "moving", "interacting", "unknown"]
        assert "obstacle" in data
        assert "ai_connected" in data
        assert "audio_ready" in data
        assert "last_updated" in data
        assert "updatedAt" in data


def test_current_session_dashboard_contract(client):
    resp = client.get("/api/session/current")
    assert resp.status_code == 200
    data = resp.json()
    assert data["is_active"] is False
    assert "elapsedMinutes" in data
    assert "dailyLimitMinutes" in data
    assert isinstance(data["elapsedMinutes"], (int, float))
    assert isinstance(data["dailyLimitMinutes"], int)


def test_restrictions_api(client):
    # GET restrictions
    resp = client.get("/api/restrictions")
    assert resp.status_code == 200
    assert resp.json()["dailyLimitMinutes"] >= 0

    # POST restrictions valid
    resp = client.post("/api/restrictions", json={"dailyLimitMinutes": 60})
    assert resp.status_code == 200
    assert resp.json()["dailyLimitMinutes"] == 60

    # POST restrictions invalid negative
    resp = client.post("/api/restrictions", json={"dailyLimitMinutes": -5})
    assert resp.status_code == 400


def test_privacy_endpoints(client):
    # Visibility
    resp = client.post("/api/privacy/visibility", json={"enabled": True})
    assert resp.status_code == 200
    assert resp.json()["enabled"] is True

    # Mute
    resp = client.post("/api/privacy/mute", json={"enabled": True})
    assert resp.status_code == 200
    assert resp.json()["enabled"] is True


def test_reports_summary_dashboard_fields(client):
    resp = client.get("/api/reports?limit=5")
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list)


@pytest.mark.asyncio
async def test_groq_client_sanitizes_variant_intents_and_emotions():
    import unittest.mock as mock

    client = GroqClient(api_key="fake-key", model="fake-model")
    fake_completion = mock.MagicMock()
    fake_choice = mock.MagicMock()
    fake_choice.message.content = '{"text": "Hello friend!", "emotion": "HAPPY", "intent": "greeting"}'
    fake_completion.choices = [fake_choice]
    fake_completion.usage = None

    with mock.patch.object(client._client.chat.completions, "create", return_value=fake_completion):
        res = await client.complete([{"role": "user", "content": "Hi"}], "req-1")
        assert res.text == "Hello friend!"
        assert res.emotion == EmotionEnum.HAPPY
        assert res.intent == IntentEnum.ACKNOWLEDGE
