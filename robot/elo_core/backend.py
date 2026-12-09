from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
import uuid
import wave
from pathlib import Path
from typing import Any

try:
    from websockets.sync.client import connect as ws_connect
except Exception:
    ws_connect = None


class AIBackendClient:
    """Pi-side client for the laptop AI backend. No AI inference runs on the Pi."""

    def __init__(self, cfg, state, display):
        self.cfg = cfg
        self.state = state
        self.display = display
        self.stop_evt = threading.Event()
        self.health_thread = threading.Thread(target=self._health_loop, name="elo-ai-health", daemon=True)
        self.last_error = ""
        self.last_health_at = 0.0

    @property
    def auth_headers(self):
        return {"Authorization": f"Bearer {self.cfg.robot_device_token}"} if self.cfg.robot_device_token else {}

    def start(self):
        self.health_thread.start()

    def stop(self):
        self.stop_evt.set()
        if self.health_thread.is_alive():
            self.health_thread.join(timeout=2)

    def _request_json(self, path: str, method: str = "GET", body: dict[str, Any] | None = None, timeout: float | None = None):
        timeout = timeout or self.cfg.backend_timeout_s
        url = self.cfg.backend_http_url.rstrip("/") + path
        data = None
        headers = {"Accept": "application/json", **self.auth_headers}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return json.loads(raw.decode("utf-8")) if raw else {}

    def health(self) -> bool:
        try:
            result = self._request_json("/health", timeout=2.5)
            ok = result.get("status") in {"ok", "ready"} or result.get("ok") is True
            with self.state.lock:
                self.state.backend_connected = bool(ok)
                self.state.ai_last_error = "" if ok else "backend health rejected"
            return bool(ok)
        except Exception as exc:
            with self.state.lock:
                self.state.backend_connected = False
                self.state.ai_last_error = str(exc)[:300]
            return False

    def _health_loop(self):
        while not self.stop_evt.is_set():
            self.health()
            self.last_health_at = time.time()
            self.stop_evt.wait(max(1.0, self.cfg.backend_health_interval_s))

    def send_event(self, event: str, session_id: str | None = None, data: dict[str, Any] | None = None):
        body = {
            "event_id": str(uuid.uuid4()),
            "robot_id": "elo-01",
            "session_id": session_id,
            "event": event,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "data": data or {},
        }
        try:
            self._request_json("/api/robot/events", method="POST", body=body, timeout=3.5)
            return True
        except Exception as exc:
            self.last_error = f"event:{event}: {exc}"
            return False

    def get_json(self, path: str):
        return self._request_json(path, timeout=self.cfg.backend_timeout_s)

    def post_json(self, path: str, body: dict[str, Any]):
        return self._request_json(path, method="POST", body=body, timeout=self.cfg.backend_timeout_s)

    def send_audio(self, wav_path: Path, session_id: str, request_id: str) -> dict[str, Any]:
        if ws_connect is None:
            raise RuntimeError("websockets>=14 is required for AI backend communication")
        if not self.cfg.robot_device_token:
            raise RuntimeError("ROBOT_DEVICE_TOKEN is not configured")

        headers = self.auth_headers
        with ws_connect(
            self.cfg.backend_v1_ws_url,
            additional_headers=headers,
            open_timeout=min(self.cfg.backend_timeout_s, 10),
            close_timeout=2,
            ping_interval=20,
            max_size=8 * 1024 * 1024,
        ) as ws:
            ws.send(json.dumps({
                "type": "hello",
                "protocol": "1.0",
                "robot_id": "elo-01",
                "session_id": session_id,
                "capabilities": {"audio": True, "face": True, "reports": True},
            }))
            ws.send(json.dumps({
                "type": "audio_start",
                "session_id": session_id,
                "request_id": request_id,
                "encoding": "pcm_s16le",
                "sample_rate": self.cfg.audio_sample_rate,
                "channels": self.cfg.audio_channels,
            }))

            with wave.open(str(wav_path), "rb") as wf:
                if wf.getnchannels() != self.cfg.audio_channels or wf.getsampwidth() != 2 or wf.getframerate() != self.cfg.audio_sample_rate:
                    raise RuntimeError(
                        f"unexpected capture format: channels={wf.getnchannels()} width={wf.getsampwidth()} rate={wf.getframerate()}"
                    )
                chunk = 32 * 1024
                while True:
                    pcm = wf.readframes(chunk // (self.cfg.audio_channels * 2))
                    if not pcm:
                        break
                    ws.send(pcm)

            ws.send(json.dumps({
                "type": "audio_end",
                "session_id": session_id,
                "request_id": request_id,
            }))

            transcript = ""
            text = ""
            emotion = "neutral"
            engine = None
            fallback_used = False
            audio_parts: list[bytes] = []
            deadline = time.monotonic() + self.cfg.backend_timeout_s

            while time.monotonic() < deadline:
                message = ws.recv(timeout=max(0.5, deadline - time.monotonic()))
                if isinstance(message, bytes):
                    audio_parts.append(message)
                    continue
                obj = json.loads(message)
                typ = obj.get("type")
                if typ == "transcript_final":
                    transcript = str(obj.get("text") or "")
                    engine = obj.get("engine")
                    fallback_used = bool(obj.get("fallback_used", False))
                elif typ == "response_start":
                    text = str(obj.get("text") or "")
                    emotion = str(obj.get("emotion") or "neutral")
                elif typ == "response_end":
                    break
                elif typ == "error":
                    raise RuntimeError(str(obj.get("message") or obj.get("error") or "AI backend error"))

            return {
                "user_text": transcript,
                "text": text,
                "emotion": emotion,
                "audio": b"".join(audio_parts),
                "stt_engine": engine,
                "fallback_used": fallback_used,
            }
