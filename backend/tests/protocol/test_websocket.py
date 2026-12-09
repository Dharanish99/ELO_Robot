"""
WebSocket protocol tests.
Tests the complete message flow using the FastAPI test client.
"""

from __future__ import annotations

import json
import os
import uuid
import numpy as np
import pytest

os.environ.setdefault("DEV_MODE", "true")
os.environ.setdefault("ROBOT_DEVICE_TOKEN", "test-token-12345")
os.environ.setdefault("GROQ_API_KEY", "test-key")
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")

from fastapi.testclient import TestClient


# We test against the real app with DEV_MODE=true (all fake adapters)
@pytest.fixture
def client():
    from app.main import app
    with TestClient(app) as c:
        yield c


def test_health_endpoint(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert "status" in data
    assert "components" in data
    assert data["dev_mode"] is True


def test_reports_endpoint_empty(client):
    resp = client.get("/api/reports")
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)


def test_current_session_no_active(client):
    resp = client.get("/api/session/current")
    assert resp.status_code == 200
    data = resp.json()
    assert data["is_active"] is False


def test_websocket_hello_ack(client):
    """Test the hello → acknowledge handshake."""
    with client.websocket_connect(
        "/ws/robot",
        headers={"Authorization": "Bearer test-token-12345"},
    ) as ws:
        # Send hello
        hello = {
            "type": "hello",
            "protocol": "1.0",
            "robot_id": "elo-test-01",
            "session_id": str(uuid.uuid4()),
            "capabilities": {"audio": True, "face": True},
        }
        ws.send_json(hello)

        # Receive acknowledge
        ack = ws.receive_json()
        assert ack["type"] == "acknowledge"
        assert ack["robot_id"] == "elo-test-01"
        assert "session_id" in ack


def test_websocket_auth_required(client):
    """Test that missing auth is rejected."""
    with pytest.raises(Exception):
        with client.websocket_connect("/ws/robot") as ws:
            pass  # Should not reach here without token


def test_websocket_full_audio_flow(client):
    """Test the full audio protocol: audio_start → binary → audio_end → response."""
    robot_id = "elo-test-01"
    request_id = str(uuid.uuid4())
    session_id = str(uuid.uuid4())

    # Generate some fake PCM audio
    rng = np.random.default_rng(42)
    samples = (rng.random(16000) * 32767 * 0.3).astype(np.int16)
    audio_bytes = samples.tobytes()

    with client.websocket_connect(
        "/ws/robot",
        headers={"Authorization": "Bearer test-token-12345"},
    ) as ws:
        # Hello
        ws.send_json({
            "type": "hello",
            "protocol": "1.0",
            "robot_id": robot_id,
            "session_id": session_id,
            "capabilities": {},
        })
        ack = ws.receive_json()
        real_session_id = ack["session_id"]

        # Audio start
        ws.send_json({
            "type": "audio_start",
            "request_id": request_id,
            "session_id": real_session_id,
            "encoding": "pcm_s16le",
            "sample_rate": 16000,
            "channels": 1,
        })

        # Send binary audio
        ws.send_bytes(audio_bytes)

        # Audio end
        ws.send_json({
            "type": "audio_end",
            "request_id": request_id,
            "session_id": real_session_id,
        })

        # Collect responses
        messages = []
        for _ in range(10):  # Collect up to 10 messages
            try:
                msg = ws.receive()
                if "text" in msg:
                    messages.append(json.loads(msg["text"]))
                elif "bytes" in msg:
                    messages.append({"type": "_binary", "size": len(msg["bytes"])})
                if any(m.get("type") in ("response_end", "error") for m in messages):
                    break
            except Exception:
                break

        msg_types = [m.get("type") for m in messages]
        assert "transcript_final" in msg_types, f"Missing transcript_final, got: {msg_types}"
        assert "response_start" in msg_types, f"Missing response_start, got: {msg_types}"
        assert "response_end" in msg_types, f"Missing response_end, got: {msg_types}"


def test_websocket_robot_event(client):
    """Test that robot events are handled without crashing."""
    with client.websocket_connect(
        "/ws/robot",
        headers={"Authorization": "Bearer test-token-12345"},
    ) as ws:
        # Hello
        ws.send_json({
            "type": "hello",
            "protocol": "1.0",
            "robot_id": "elo-01",
            "session_id": str(uuid.uuid4()),
            "capabilities": {},
        })
        ws.receive_json()  # ack

        # Send supported event
        ws.send_json({
            "type": "robot_event",
            "event": "obstacle_detected",
            "timestamp": "2026-01-01T00:00:00Z",
            "data": {"distance_cm": 15},
        })

        # Send unknown event — must not crash
        ws.send_json({
            "type": "robot_event",
            "event": "unknown_future_event_xyz",
            "timestamp": "2026-01-01T00:00:00Z",
            "data": {},
        })
        # No crash = success


def test_websocket_auth_via_query_param(client):
    """Test authenticating to WebSocket via ?token= query parameter."""
    with client.websocket_connect("/ws/robot?token=test-token-12345") as ws:
        ws.send_json({
            "type": "hello",
            "protocol": "1.0",
            "robot_id": "elo-query-01",
            "session_id": str(uuid.uuid4()),
            "capabilities": {},
        })
        ack = ws.receive_json()
        assert ack["type"] == "acknowledge"
        assert ack["robot_id"] == "elo-query-01"


def test_websocket_invalid_query_token(client):
    """Test that invalid query token is rejected."""
    with pytest.raises(Exception):
        with client.websocket_connect("/ws/robot?token=invalid-token"):
            pass


def test_http_robot_events_endpoint(client):
    """Test POST /api/robot/events and GET /api/robot/events/recent."""
    payload = {
        "robot_id": "elo-pi-01",
        "event": "obstacle_detected",
        "data": {"distance_cm": 12.5, "sensor": "front_ultrasonic"},
    }
    resp = client.post("/api/robot/events", json=payload)
    assert resp.status_code == 202
    data = resp.json()
    assert data["status"] == "accepted"
    assert data["event"] == "obstacle_detected"
    assert "received_at" in data

    # Verify retrieval from recent endpoint
    recent_resp = client.get("/api/robot/events/recent")
    assert recent_resp.status_code == 200
    events = recent_resp.json()
    assert len(events) >= 1
    latest = events[-1]
    assert latest["robot_id"] == "elo-pi-01"
    assert latest["event"] == "obstacle_detected"
    assert latest["data"]["distance_cm"] == 12.5


def test_websocket_quiet_speech_amplification_flow(client):
    """
    Test that quiet speech is amplified before VAD and completes full conversation cycle.
    Verifies valid WAV binary format.
    """
    robot_id = "elo-pi-quiet"
    request_id = str(uuid.uuid4())
    session_id = str(uuid.uuid4())

    # Generate quiet speech audio (amplitude ~0.03 = ~ -30 dBFS)
    t = np.linspace(0, 1.0, 16000, endpoint=False)
    quiet_samples = (np.sin(2 * np.pi * 350 * t) * 0.03 * 32767).astype(np.int16)
    audio_bytes = quiet_samples.tobytes()

    with client.websocket_connect(
        "/ws/robot",
        headers={"Authorization": "Bearer test-token-12345"},
    ) as ws:
        # Hello
        ws.send_json({
            "type": "hello",
            "protocol": "1.0",
            "robot_id": robot_id,
            "session_id": session_id,
            "capabilities": {},
        })
        ack = ws.receive_json()
        real_session_id = ack["session_id"]

        # Audio start
        ws.send_json({
            "type": "audio_start",
            "request_id": request_id,
            "session_id": real_session_id,
            "encoding": "pcm_s16le",
            "sample_rate": 16000,
            "channels": 1,
        })

        # Send binary chunks
        chunk_size = 4000
        for i in range(0, len(audio_bytes), chunk_size):
            ws.send_bytes(audio_bytes[i:i + chunk_size])

        # Audio end
        ws.send_json({
            "type": "audio_end",
            "request_id": request_id,
            "session_id": real_session_id,
        })

        # Collect responses
        messages = []
        binary_chunks = []
        for _ in range(10):
            try:
                msg = ws.receive()
                if "text" in msg:
                    parsed = json.loads(msg["text"])
                    messages.append(parsed)
                    if parsed.get("type") in ("response_end", "error"):
                        break
                elif "bytes" in msg:
                    binary_chunks.append(msg["bytes"])
            except Exception:
                break

        msg_types = [m.get("type") for m in messages]
        assert "transcript_final" in msg_types, f"Missing transcript_final, got: {msg_types}"
        assert "response_start" in msg_types, f"Missing response_start, got: {msg_types}"
        assert "response_end" in msg_types, f"Missing response_end, got: {msg_types}"

        # Verify WAV bytes received and valid WAV RIFF header
        assert len(binary_chunks) > 0
        wav_data = b"".join(binary_chunks)
        assert wav_data[:4] == b"RIFF", "Output audio missing RIFF header"
        assert wav_data[8:12] == b"WAVE", "Output audio missing WAVE format"


def test_websocket_empty_audio_structured_error(client):
    """Test that empty audio returns structured STT_NO_SPEECH error code."""
    with client.websocket_connect(
        "/ws/robot",
        headers={"Authorization": "Bearer test-token-12345"},
    ) as ws:
        # Hello
        ws.send_json({
            "type": "hello",
            "protocol": "1.0",
            "robot_id": "elo-test-01",
            "session_id": str(uuid.uuid4()),
            "capabilities": {},
        })
        ws.receive_json()

        # Audio start
        req_id = str(uuid.uuid4())
        ws.send_json({
            "type": "audio_start",
            "request_id": req_id,
            "session_id": str(uuid.uuid4()),
        })

        # Audio end immediately with 0 bytes sent
        ws.send_json({
            "type": "audio_end",
            "request_id": req_id,
            "session_id": str(uuid.uuid4()),
        })

        err = ws.receive_json()
        assert err["type"] == "error"
        assert err["code"] == "STT_NO_SPEECH"
        assert err["request_id"] == req_id


def test_ready_endpoint(client):
    """Test /ready endpoint reporting component readiness."""
    resp = client.get("/ready")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert "components" in data
    assert data["components"]["database"] is True


