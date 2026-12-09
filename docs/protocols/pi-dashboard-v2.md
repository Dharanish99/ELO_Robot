# Pi ↔ Parent Dashboard REST & WebSocket Contract

The Raspberry Pi (`robot/elo_core/`) hosts the primary control plane over a trusted local Wi-Fi network:
- **HTTP REST API:** `http://<PI_IP>:8090` (`elo_core/api.py`)
- **Live Telemetry & Control WebSocket:** `ws://<PI_IP>:8091/v2/ws` and compatibility alias `/ws/app` (`elo_core/ws_api.py`)
- **AI Backend `/ws/robot/v2` Compatibility:** Backend cognitive voice runs independently on port `:8000` (`Laptop Mode` uses `/api/laptop-audio/*`).

> **Security Boundary:** Ports `8090` and `8091` carry no application-layer authentication and assume a trusted private LAN. Do not expose them to the public Internet.

---

## 1. Raspberry Pi HTTP REST Endpoints (`:8090`)

### Health, Status & Telemetry
| Method & Path | Description |
| :--- | :--- |
| `GET /health` | Liveness heartbeat (`status`, `service`, `serverTime`) |
| `GET /ready` | Checks camera, ESP32 display, and AI connectivity (`503` if degraded) |
| `GET /status` | Compatibility summary snapshot (`online`, `state`, `mode`, `target_id`, `obstacle`, `ai_connected`, `audio_ready`) |
| `GET /v2/state` | Full V2 state (`schema_version: 2`, `robot`, `targets`, `selection`, `behavior`, `affect`, `obstacles`, `motion.enabled`, `capabilities`, `diagnostics`) |
| `GET /v2/targets` | Timestamped person detections, normalized `bbox`, and metric range/bearing estimates |
| `GET /v2/metrics` | Resource RSS, display ACK counters, and replay buffer counters |

### Vision, Camera Preview & Target Selection
| Method & Path | Description |
| :--- | :--- |
| `GET /targets` | Active target list with `bbox`, `frame_timestamp`, and frame dimensions |
| `GET /camera/status` | Camera availability, frame rate, and lease state |
| `GET /camera/frame` | Latest single JPEG frame (`640x480` preferred for React Native polling at 8–10 FPS) |
| `GET /camera/stream` | `multipart/x-mixed-replace` MJPEG stream (for browser/Web clients) |
| `POST /v2/target/select` | Resolve normalized tap `{ "x", "y", "frame_timestamp", "tolerance" }` against frame history |
| `POST /v2/target/clear` | Clear active target lock |
| `POST /target` | Legacy ID-only selection (returns `400` under V2; kept for strict compatibility checks) |
| `POST /v2/capabilities` | Acquire/release short `vision` or `camera_preview` TTL leases (`0.1–30.0 s`) |

### Locomotion, Interaction, Privacy & Reports
| Method & Path | Description |
| :--- | :--- |
| `POST /mode` | Request `{"mode": "FOLLOW" \| "INTERACT" \| "STOP"}` (`FOLLOW` rejected while `motion.enabled == false`) |
| `POST /stop` | Immediate local emergency stop (disengages motors regardless of backend/UI state) |
| `POST /v2/autonomy` | Set `parked`, `supervised`, or `free` (`free` locked until commissioning) |
| `POST /v2/demo-mode` | Toggle supervised uncalibrated demo mode (only active when booted with `--demo-uncalibrated`) |
| `GET /audio/status` | Active V2 voice worker state (`IDLE`, `RECORDING`, `PROCESSING`, `SPEAKING`, `capture_ready`, `backend_connected`) |
| `POST /interaction/start`, `POST /interaction/end` | Start or end conversational session |
| `POST /audio/start`, `POST /audio/stop` | Manual push-to-talk capture triggers |
| `GET /api/session/current` | Active session elapsed time vs daily limit |
| `GET /api/restrictions`, `POST /api/restrictions` | Read or update `dailyLimitMinutes` |
| `GET /api/privacy` | Current `visibilityEnabled` and `microphoneMuted` flags |
| `POST /api/privacy/visibility`, `POST /api/privacy/mute` | Toggle transcript storage and hardware microphone capture |
| `GET /api/reports?limit=15`, `GET /api/reports/{id}` | Proxied to AI Backend (`:8000`) |
| `POST /api/robot/events` | Backend HTTP robot event ingestion (`backend/app/routers/robot_events.py`) |

---

## 2. Pi Live Application WebSocket (`:8091/v2/ws` & `/ws/app`)

Emits `state` JSON snapshots at up to `10 Hz` (`preview_jpeg_b64` included only when subscribed):
- **Supported Client Commands:** `select_target`, `preview_subscription`, `stop`, `behavior`, `autonomy`, `interact`, `end_interaction`, `audio_start`, `audio_end`, `capability`.
- Every command receives an explicit `command_result` ack; client disconnect automatically releases that socket's capability leases.

---

## 3. Backend Laptop Audio Mode Endpoints (`:8000/api/laptop-audio/*`)

Used by the Dashboard when **Settings → Voice Route** is set to **Laptop Mode**:
- `GET /api/laptop-audio/status`
- `POST /api/laptop-audio/session/start`, `POST /api/laptop-audio/session/end`
- `POST /api/laptop-audio/start`, `POST /api/laptop-audio/stop`, `POST /api/laptop-audio/cancel`
- `POST /api/laptop-audio/mute` (`{"enabled": boolean}`)
