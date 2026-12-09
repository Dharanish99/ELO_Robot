# V1 → V2 Architectural Changelog

Consolidated summary of the V2 system evolution across the Raspberry Pi runtime, AI cognition backend, parent dashboard, and monorepo layout.

---

## Monorepo Integration
- Unified three distributed repositories (`PI_Integrated_V2`, `ELO_Backend_V2`, `ELO_Parent_Dashboard_v1`) into a single hardware-aligned monorepo (`robot/`, `backend/`, `dashboard/`, `firmware/`, `docs/`).
- Extracted ESP32-S3 Arduino firmware out of documentation folders into `firmware/esp32-face/esp32_face.ino`.
- Consolidated duplicated protocol/handoff documents into canonical `docs/` with automated GitHub Actions CI (`.github/workflows/ci.yml`), unified `.gitignore`, LF `.gitattributes`, and sanitized `.env.example` templates.

## Robot Runtime (`robot/`)
- **Centralized Hardware Profile:** Replaced scattered pin/device constants with validated `hardware.toml` and `elo_hal/` boundaries.
- **3-Plane Authority Split:** Added `elo_brain/`, `elo_runtime/`, and 100 Hz **Plane R** `MotionOutputBoundary` with fail-closed calibration/commissioning gates (`ELO_MOTION_ENABLED=0` default).
- **Demand-Leased Vision:** Moved `Picamera2` + `SSD-MobileNet V1` + sparse optical flow into a leased `elo-vision` child process (`CapabilityRegistry` + `ResourceGovernor`).
- **Metric Target Tracking & Obstacle Planner:** Replaced raw bounding-box area heuristics with `MetricTargetModel` (EKF projection), timestamped `/v2/target/select`, and freshness-checked HC-SR04 obstacle fusion.
- **Streaming Voice Worker (`elo-voice`):** Replaced per-turn `arecord`/`aplay` shellouts and whole-WAV buffering with persistent nonblocking ALSA PCM, stereo decimation, local Piper reflex WAVs, and Protocol 2.0 cancellation.
- **UART Sliding Window Display:** Added bounded ACK window and stale-frame drop protection for Face V3 over `/dev/ttyAMA0`.

## AI Backend (`backend/`)
- **Protocol 2.0 WebSocket (`/ws/robot/v2`):** Added Bearer-authenticated streaming sessions, `640`-byte 20 ms PCM input framing, monotonic epochs, shared sequence numbers, and `52`-byte `ELO2` 48 kHz stereo output packets (preserving V1 `/ws/robot`).
- **Incremental Pipeline:** Added continuous conditioning, per-turn Silero VAD, windowed Groq Whisper STT with local int8 `faster-whisper`/`Moonshine` fallback, streaming Groq LLM with tag parsing, and clause-level Kokoro TTS.
- **Fail-Closed Safety & Off-Path Persistence:** Enforced cumulative YAML safety checks prior to TTS/transmission and moved SQLite FTS5 memory/report writes off the speech critical path.
- **Laptop Audio Mode:** Added `/api/laptop-audio/*` push-to-talk endpoints for hardware-free Dashboard voice testing via `sounddevice`.

## Parent Dashboard (`dashboard/`)
- Added live camera preview viewport (`/camera/frame` polling), normalized bounding-box overlays, and timestamped `/v2/target/select` locking.
- Integrated `/v2/state` motion-gate lock awareness, Diagnostics & Pi Connection screens, and Settings Voice Route switcher (`ELO Hardware` vs `Laptop Mode`).
- Synced `mock-server/server.js` with V2 target geometry, demo-mode endpoints, and motion-gate simulation.
