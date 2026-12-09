from __future__ import annotations

import json
import base64
import threading
import time
import uuid

try:
    from websockets.sync.server import serve
    from websockets.exceptions import ConnectionClosed
except Exception:  # Optional at import time; dependency is declared for Pi deployments.
    serve = None


class DashboardWebSocket:
    """Additive V2 state stream; commands remain local requests to ELOCore."""

    def __init__(self, host: str, port: int, core, publish_hz: float = 10.0):
        self.host = host
        self.port = int(port)
        self.core = core
        self.publish_period = 1.0 / max(1.0, min(30.0, float(publish_hz)))
        self.server = None
        self.thread: threading.Thread | None = None
        self.stop_event = threading.Event()
        self.last_error = ""

    def _command(self, message: str, owner: str) -> dict:
        try:
            request = json.loads(message)
        except (TypeError, json.JSONDecodeError):
            return {"type": "command_result", "success": False, "error": "invalid_json"}
        if not isinstance(request, dict):
            return {"type": "command_result", "success": False, "error": "object_required"}
        command = str(request.get("type", ""))
        if command == "stop":
            self.core.stop_robot()
            return {"type": "command_result", "success": True, "state": "stopped"}
        if command == "set_demo_mode":
            enabled = request.get("enabled")
            if not isinstance(enabled, bool):
                return {"type": "command_result", "success": False,
                        "command": "set_demo_mode",
                        "error": "demo_mode_enabled_must_be_boolean"}
            ok, reason = self.core.set_demo_mode(enabled)
            return {"type": "command_result", "success": ok, "command": "set_demo_mode", "reason": reason,
                    "enabled": bool(self.core.demo_mode_enabled)}
        if command == "select_target":
            ok, reason, result = self.core.select_target_at(
                request.get("x"), request.get("y"), request.get("frame_timestamp", request.get("frame_ts")),
                request.get("tolerance", 0.04),
            )
            return {"type": "command_result", "success": ok, "reason": reason,
                    "target_id": result.track_id}
        if command in {"audio_start","audio_end"}:
            if command == "audio_start":
                ok, reason = self.core.start_recording()
                return {"type":"command_result", "success":ok, "reason":reason}
            return {"type":"command_result", **self.core.stop_recording()}
        if command == "follow":
            ok, reason = self.core.set_mode("FOLLOW")
            return {"type": "command_result", "success": ok, "reason": reason}
        if command == "behavior":
            requested = str(request.get("behavior", "")).strip().lower()
            if requested in {"follow", "person_follow"}:
                ok, reason = self.core.set_mode("FOLLOW")
            elif requested in {"conversation", "converse"}:
                ok, reason = self.core.start_interaction()
            elif requested in {"stop", "safety_stop"}:
                self.core.stop_robot()
                ok, reason = True, "stopped"
            elif requested in {"observe", "idle_observe"}:
                self.core.acquire_capability("vision", owner, ttl_s=5.0)
                ok, reason = True, "observe_requested"
            else:
                return {"type": "command_result", "success": False, "error": "unsupported_behavior"}
            return {"type": "command_result", "success": ok, "behavior": requested, "reason": reason}
        if command == "interact":
            ok, reason = self.core.start_interaction()
            return {"type": "command_result", "success": ok, "reason": reason}
        if command == "end_interaction":
            self.core.end_interaction()
            return {"type": "command_result", "success": True}
        if command == "autonomy":
            ok, reason = self.core.set_autonomy_level(request.get("level", ""))
            return {"type": "command_result", "success": ok, "reason": reason}
        if command == "preview_subscription":
            enabled = bool(request.get("enabled"))
            if enabled:
                self.core.acquire_capability("camera_preview", owner, ttl_s=2.0)
            else:
                self.core.release_capability("camera_preview", owner)
            return {"type": "command_result", "success": True, "preview": enabled}
        if command == "capability":
            name = str(request.get("name", ""))
            if name not in {"vision", "camera_preview"}:
                return {"type": "command_result", "success": False, "error": "unsupported_capability"}
            action = str(request.get("action", ""))
            if action == "acquire":
                self.core.acquire_capability(name, owner, ttl_s=2.0)
                return {"type": "command_result", "success": True, "capability": name}
            if action == "release":
                self.core.release_capability(name, owner)
                return {"type": "command_result", "success": True, "capability": name}
        return {"type": "command_result", "success": False, "error": "unsupported_command"}

    def _connection(self, websocket):
        request_path = getattr(getattr(websocket, "request", None), "path", "/v2/ws")
        if request_path not in {"/v2/ws", "/ws/app"}:
            websocket.close(code=1008, reason="unsupported path")
            return
        owner = f"dashboard-ws:{uuid.uuid4()}"
        preview = False
        next_publish = 0.0
        try:
            while not self.stop_event.is_set():
                try:
                    incoming = websocket.recv(timeout=0.02)
                except TimeoutError:
                    incoming = None
                except Exception:
                    break
                if incoming is not None:
                    result = self._command(incoming, owner)
                    if result.get("type") == "command_result" and result.get("preview") is not None:
                        preview = bool(result["preview"])
                    websocket.send(json.dumps(result, separators=(",", ":")))
                now = time.monotonic()
                if preview:
                    self.core.acquire_capability("camera_preview", owner, ttl_s=2.0)
                if now >= next_publish:
                    frame = self.core.camera_jpeg() if preview else None
                    payload = {"type": "state", **self.core.v2_snapshot()}
                    if preview:
                        if frame:
                            payload["preview_jpeg_b64"] = base64.b64encode(frame).decode("ascii")
                    websocket.send(json.dumps(payload, separators=(",", ":"), allow_nan=False))
                    next_publish = now + self.publish_period
        except ConnectionClosed:
            pass
        finally:
            self.core.release_capability("camera_preview", owner)
            self.core.release_capability("vision", owner)

    def start(self):
        if serve is None:
            self.last_error = "websockets.sync.server is unavailable"
            return
        try:
            self.server = serve(
                self._connection,
                self.host,
                self.port,
                compression=None,
                max_size=256 * 1024,
                max_queue=1,
                ping_interval=20,
                ping_timeout=20,
            )
        except Exception as exc:
            self.last_error = f"V2 dashboard websocket bind failed: {exc}"
            return
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       name="elo-dashboard-ws", daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.server is not None:
            try:
                self.server.shutdown()
            except Exception:
                pass
        if self.thread is not None and self.thread.is_alive():
            self.thread.join(timeout=2.0)
