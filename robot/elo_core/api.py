from __future__ import annotations

import json
import math
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs


class CoreAPI:
    def __init__(self, cfg, core):
        self.cfg = cfg
        self.core = core
        self.server = None
        self.thread = None

    def _handler(self):
        parent = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "ELO-Core/2.0"

            def log_message(self, *_):
                return

            def _json(self, data, code=200):
                payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Access-Control-Allow-Origin", parent.cfg.cors_origin)
                self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def _error(self, code, message, status=400):
                self._json({"success": False, "error": {"code": code, "message": message}}, status)

            def do_OPTIONS(self):
                self._json({}, 204)

            def _body(self):
                n = int(self.headers.get("Content-Length", "0"))
                if not 0 <= n <= 65536:
                    raise ValueError("request body exceeds 64 KiB")
                raw = self.rfile.read(n) if n else b"{}"
                try:
                    return json.loads(raw or b"{}")
                except Exception:
                    return {}

            def _proxy_backend_get(self, path):
                try:
                    result = parent.core.backend.get_json(path)
                    self._json(result); return True
                except Exception as exc:
                    self._error("AI_BACKEND_UNAVAILABLE", str(exc), 503); return False

            def _proxy_backend_post(self, path, body):
                try:
                    result = parent.core.backend.post_json(path, body)
                    self._json(result); return True
                except Exception as exc:
                    self._error("AI_BACKEND_UNAVAILABLE", str(exc), 503); return False

            def do_GET(self):
                parsed = urlparse(self.path)
                p = parsed.path
                if p == "/" or p == "/health":
                    self._json({
                        "status": "ok",
                        "service": "elo-core",
                        "serverTime": __import__('time').strftime("%Y-%m-%dT%H:%M:%S%z"),
                    }); return
                if p == "/ready":
                    snap = parent.core.snapshot()
                    camera = parent.core.camera_status()
                    ready = bool(camera["available"] and snap["display_connected"] and snap["online"])
                    self._json({"status": "ready" if ready else "not_ready", "checks": {"camera": camera["available"], "display": snap["display_connected"], "ai": snap["ai_connected"]}}, 200 if ready else 503); return
                if p == "/status":
                    self._json(parent.core.snapshot()); return
                if p == "/v2/state":
                    self._json(parent.core.v2_snapshot()); return
                if p == "/v2/targets":
                    result = parent.core.targets()
                    self._json({"schema_version": 2, **result}); return
                if p == "/v2/metrics":
                    self._json({
                        "schema_version": 2,
                        "resources": dict(parent.core.resource_metrics),
                        "display": parent.core.display.snapshot(),
                        "replay": {"buffered_events": len(parent.core.replay.snapshot()),
                                   "dropped_events": parent.core.replay.dropped_events},
                    }); return
                if p == "/targets":
                    self._json(parent.core.targets()); return
                if p == "/camera/status":
                    self._json(parent.core.camera_status()); return
                if p == "/camera/frame":
                    frame = parent.core.camera_jpeg()
                    if not frame:
                        self._error("CAMERA_UNAVAILABLE", "No camera frame is available yet", 503); return
                    self.send_response(200)
                    self.send_header("Content-Type", "image/jpeg")
                    self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
                    self.send_header("Pragma", "no-cache")
                    self.send_header("X-Frame-Timestamp", str(parent.core.camera_frame_timestamp() or ""))
                    self.send_header("Access-Control-Allow-Origin", parent.cfg.cors_origin)
                    self.send_header("Content-Length", str(len(frame)))
                    self.end_headers()
                    self.wfile.write(frame)
                    return
                if p == "/camera/stream":
                    # MJPEG is kept for browser/Web consumers. React Native should prefer /camera/frame polling.
                    boundary = b"--elo-frame"
                    self.send_response(200)
                    self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=elo-frame")
                    self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
                    self.send_header("Pragma", "no-cache")
                    self.send_header("Access-Control-Allow-Origin", parent.cfg.cors_origin)
                    self.end_headers()
                    interval = 1.0 / max(1.0, float(parent.cfg.camera_stream_fps))
                    last = None
                    while True:
                        frame = parent.core.camera_jpeg()
                        if frame and frame != last:
                            packet = (boundary + b"\r\n"
                                      + b"Content-Type: image/jpeg\r\n"
                                      + f"X-Frame-Timestamp: {parent.core.camera_frame_timestamp() or ''}\r\n".encode("ascii")
                                      + f"Content-Length: {len(frame)}\r\n\r\n".encode("ascii")
                                      + frame + b"\r\n")
                            self.wfile.write(packet)
                            self.wfile.flush()
                            last = frame
                        time.sleep(interval)
                    return
                if p == "/audio/status":
                    self._json(parent.core.audio.snapshot()); return
                if p == "/api/session/current":
                    self._json(parent.core.session_current()); return
                if p == "/api/reports":
                    limit = parse_qs(parsed.query).get("limit", ["15"])[0]
                    try: limit_i = max(1, min(100, int(limit)))
                    except Exception: limit_i = 15
                    return self._proxy_backend_get(f"/api/reports?limit={limit_i}")
                if p.startswith("/api/reports/"):
                    report_id = p.split("/api/reports/", 1)[1]
                    if not report_id or "/" in report_id:
                        self._error("INVALID_REPORT_ID", "Invalid report id", 400); return
                    return self._proxy_backend_get(f"/api/reports/{report_id}")
                if p == "/api/restrictions":
                    self._json({"dailyLimitMinutes": parent.core.settings.snapshot()["dailyLimitMinutes"]}); return
                if p == "/api/privacy":
                    s = parent.core.settings.snapshot()
                    self._json({"visibilityEnabled": bool(s["visibilityEnabled"]), "microphoneMuted": bool(s["microphoneMuted"]) }); return
                self._error("NOT_FOUND", "Endpoint not found", 404)

            def do_POST(self):
                p = urlparse(self.path).path
                try:
                    data = self._body()
                    if not isinstance(data,dict):
                        self._error("INVALID_BODY", "JSON object required", 400); return
                    if p == "/v2/demo-mode":
                        enabled = data.get("enabled")
                        if not isinstance(enabled, bool):
                            self._error("INVALID_DEMO_MODE", "enabled must be a boolean", 400); return
                        ok, message = parent.core.set_demo_mode(enabled)
                        self._json({"success": ok, "enabled": bool(parent.core.demo_mode_enabled),
                                    "message": message}, 200 if ok else 409); return
                    if p == "/v2/target/select":
                        ok, reason, result = parent.core.select_target_at(
                            data.get("x"), data.get("y"), data.get("frame_timestamp", data.get("frame_ts")),
                            data.get("tolerance", 0.04),
                        )
                        self._json({"success": ok, "reason": reason, "target_id": result.track_id,
                                    "pending": result.pending}, 200 if ok else 400); return
                    if p == "/v2/target/clear":
                        ok, message = parent.core.clear_target_selection()
                        self._json({"success": ok, "target_id": None, "message": message}, 200 if ok else 400); return
                    if p == "/v2/capabilities":
                        name = str(data.get("name", ""))
                        action = str(data.get("action", ""))
                        if name not in {"vision", "camera_preview"}:
                            self._error("UNSUPPORTED_CAPABILITY", "Capability is not available through Dashboard API", 400); return
                        owner = f"http:{self.client_address[0]}"
                        if action == "acquire":
                            try:
                                ttl_s = float(data.get("ttl_s", 10.0))
                                if not math.isfinite(ttl_s):
                                    raise ValueError("non-finite ttl")
                                ttl_s = max(0.1, min(30.0, ttl_s))
                            except (TypeError, ValueError):
                                self._error("INVALID_TTL", "ttl_s must be a finite number"); return
                            capabilities = parent.core.acquire_capability(name, owner, ttl_s=ttl_s)
                        elif action == "release":
                            capabilities = parent.core.release_capability(name, owner)
                        else:
                            self._error("INVALID_ACTION", "action must be acquire or release"); return
                        self._json({"success": True, "capabilities": capabilities}); return
                    if p == "/v2/autonomy":
                        ok, reason = parent.core.set_autonomy_level(data.get("level", ""))
                        self._json({"success": ok, "level": parent.core.autonomy_level, "message": reason},
                                   200 if ok else 400); return
                    if p == "/target":
                        ok, msg = parent.core.select_target(data.get("target_id"))
                        self._json({"success": ok, "target_id": str(data.get("target_id")) if ok else None, "message": msg}, 200 if ok else 400); return
                    if p == "/mode":
                        mode = str(data.get("mode", "")).upper()
                        ok, msg = parent.core.set_mode(mode)
                        self._json({"success": ok, "state": parent.core.snapshot()["state"], "mode": parent.core.snapshot()["mode"], "message": msg}, 200 if ok else 400); return
                    if p == "/stop":
                        parent.core.stop_robot()
                        self._json({"success": True, "state": "stopped"}); return
                    if p == "/interaction/start":
                        ok, msg = parent.core.start_interaction()
                        self._json({"success": ok, "message": msg}, 200 if ok else 400); return
                    if p == "/audio/start":
                        ok, msg = parent.core.start_recording()
                        self._json({"success": ok, "message": msg}, 200 if ok else 400); return
                    if p == "/audio/stop":
                        result = parent.core.stop_recording()
                        self._json(result, 200 if result.get("success") else 400); return
                    if p == "/interaction/end":
                        parent.core.end_interaction()
                        self._json({"success": True}); return
                    if p == "/api/restrictions":
                        value = data.get("dailyLimitMinutes")
                        if value is None:
                            self._error("MISSING_DAILY_LIMIT", "dailyLimitMinutes is required"); return
                        minutes = parent.core.settings.set_limit(int(value))
                        try: parent.core.backend.post_json("/api/restrictions", {"dailyLimitMinutes": minutes})
                        except Exception: pass
                        self._json({"dailyLimitMinutes": minutes}); return
                    if p == "/api/privacy/visibility":
                        enabled = bool(data.get("enabled"))
                        parent.core.settings.set_visibility(enabled)
                        try: parent.core.backend.post_json("/api/privacy/visibility", {"enabled": enabled})
                        except Exception: pass
                        self._json({"enabled": enabled}); return
                    if p == "/api/privacy/mute":
                        enabled = bool(data.get("enabled"))
                        parent.core.settings.set_microphone_muted(enabled)
                        with parent.core.state.lock: parent.core.state.audio_muted = enabled
                        if enabled:
                            parent.core.end_interaction()
                        parent.core._queue_backend_event("privacy_changed", None, {"microphoneMuted":enabled})
                        self._json({"enabled": enabled}); return
                except Exception as exc:
                    self._error("INTERNAL_ERROR", str(exc), 500); return
                self._error("NOT_FOUND", "Endpoint not found", 404)

        return Handler

    def start(self):
        self.server = ThreadingHTTPServer((self.cfg.api_host, self.cfg.api_port), self._handler())
        self.thread = threading.Thread(target=self.server.serve_forever, name="elo-core-api", daemon=True)
        self.thread.start()

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
