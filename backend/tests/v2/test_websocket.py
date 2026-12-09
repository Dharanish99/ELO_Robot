from uuid import uuid4

import numpy as np
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.main import create_app
from app.v2.protocol import decode_pcm


@pytest.fixture
def client():
    with TestClient(create_app()) as result:
        yield result


def test_v2_socket_roundtrip_and_reconnect(client):
    sessions = []
    for _ in range(2):
        with client.websocket_connect(
            "/ws/robot/v2", headers={"Authorization": "Bearer test-token-12345"}
        ) as ws:
            ws.send_json({"type": "hello", "protocol": "2.0", "robot_id": "test-robot"})
            ready = ws.receive_json()
            assert ready["type"] == "ready" and ready["simulated"]
            sessions.append(ready["session_id"])
            turn = str(uuid4())
            common = {"session_id": ready["session_id"], "turn_id": turn}
            ws.send_json({"type": "turn_start", **common})
            assert ws.receive_json()["type"] == "turn_started"
            frame = (np.sin(np.arange(320) * 0.1) * 5000).astype("<i2").tobytes()
            for _ in range(25):
                ws.send_bytes(frame)
            ws.send_json({"type": "turn_end", **common})
            sequence = 1
            got_pcm = False
            while True:
                incoming = ws.receive()
                if "bytes" in incoming:
                    event = decode_pcm(incoming["bytes"])
                    got_pcm = True
                else:
                    import json

                    event = json.loads(incoming["text"])
                assert event["seq"] == sequence
                assert event["turn_id"] == turn
                sequence += 1
                if event.get("type") == "turn_done":
                    assert event["status"] == "ok"
                    break
            assert got_pcm
    assert sessions[0] != sessions[1]


def test_v2_socket_auth_and_bad_messages(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/robot/v2"):
            pytest.fail("Unauthenticated socket accepted")
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/ws/robot/v2", headers={"Authorization": "test-token-12345"}
        ):
            pytest.fail("Non-Bearer token accepted")
    with client.websocket_connect(
        "/ws/robot/v2", headers={"Authorization": "Bearer test-token-12345"}
    ) as ws:
        ws.send_text("[]")
        assert ws.receive_json()["code"] == "INVALID_MESSAGE"
        ws.send_json({"type": "hello", "protocol": "1.0", "robot_id": "elo"})
        assert ws.receive_json()["code"] == "INVALID_MESSAGE"
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"
