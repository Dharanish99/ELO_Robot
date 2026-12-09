# ELO — Autonomous Human-Following & Conversational Companion Robot

[![CI](https://github.com/Dharanish99/ELO_Robot/actions/workflows/ci.yml/badge.svg)](https://github.com/Dharanish99/ELO_Robot/actions/workflows/ci.yml)
[![ELO Story](https://img.shields.io/badge/ELO_Story-Live_Website-000000?style=flat&logo=vercel&logoColor=white)](https://elo-story2.vercel.app/)

**ELO** is a child-safe, physical social companion robot engineered around a **4-node distributed architecture** with strict physical safety authority. It pairs onboard Raspberry Pi 5 perception, tracking, and deterministic obstacle avoidance with an interruptible streaming AI cognition server, a real-time ESP32-S3 vector face renderer, and a React Native parent control dashboard.

> **Core Engineering Principle:** *Reflexes, physical safety, and expressive character stay local on the Raspberry Pi. Cloud/host AI cognition is streamed, safety-filtered, and always interruptible.*

<p align="center">
  <img src="dashboard/assets/elo-robot.png" alt="ELO Companion Robot" width="320" />
  &nbsp;&nbsp;&nbsp;&nbsp;
  <img src="dashboard/assets/elo-dashboard-hero.png" alt="ELO Parent Dashboard" width="320" />
</p>

---

## System Architecture

ELO cleanly separates **real-time embedded embodiment** from **heavyweight speech/LLM inference** across four independent hardware nodes:

```mermaid
flowchart LR
    ESP["ESP32-S3 Display\n800x480 ST7265 RGB565\nGT911 Touch"]
    PI["Raspberry Pi 5 Body\nelo_core + elo_brain +\nelo_vision + elo_voice + elo_hal"]
    BE["AI Cognition Backend\nFastAPI + Silero VAD + STT +\nGroq LLM + YAML Safety + Kokoro TTS"]
    APP["Parent Dashboard\nReact Native / Expo / TypeScript\niOS / Android / Web"]

    PI <-->|"UART 460800 baud\nFRAME / ACK (/dev/ttyAMA0)"| ESP
    PI <-->|"WebSocket :8000/ws/robot/v2\nBearer Auth + 640B in / ELO2 52B PCM out"| BE
    APP <-->|"LAN REST :8090 & WS :8091/v2/ws\nTargets, Camera, Control, Safety"| PI
    APP <-->|"HTTP :8000\nSession Reports & Laptop Audio Mode"| BE
```

### Three-Plane Authority & Safety Model

Physical actuation is isolated from remote software and LLM outputs by three explicit authority planes:

| Plane | Owner | Responsibilities | Hard Restrictions |
| :--- | :--- | :--- | :--- |
| **Plane C (Cognition)** | `backend/` (Host Laptop / Server) | Streaming VAD/STT, Groq LLM reasoning, 22-category YAML child-safety checks, SQLite FTS5 memory, Kokoro-82M TTS | Never touches GPIO, motors, sensors, or UART. Action tags are suggestions only. |
| **Plane B (Brain)** | `robot/elo_brain/` (Raspberry Pi 5) | Affect model, `BehaviorArbiter`, metric target EKF, obstacle arc planner, layered `ExpressionDirector` | Never writes motor PWM directly; emits expiring motion intents only. |
| **Plane R (Reflex)** | `robot/elo_hal/` (`ReflexLoop` @ 100 Hz) | Intent TTL checks, HC-SR04 freshness validation, slew-rate & dwell limits, `MotionOutputBoundary` | Only path to `TB6612FNG` motors. Locked by default (`ELO_MOTION_ENABLED=0`) until calibrated & commissioned. |

---

## Repository Structure

Each top-level directory maps 1-to-1 to a physical compute node or shared documentation plane, allowing every subsystem to be developed, tested, and deployed independently:

| Directory | Compute Node | Purpose & Stack | Documentation |
| :--- | :--- | :--- | :--- |
| [`robot/`](robot/) | **Raspberry Pi 5** | Supervised multi-process robotics runtime (`elo_core`, `elo_vision`, `elo_voice`, `elo_brain`, `elo_hal`, `elo_runtime`), Picamera2 + SSD-MobileNet V1 TFLite detection, ALSA stereo capture & GCC-PHAT, local Piper reflex clips, and calibration/replay tooling | [robot/README.md](robot/README.md) |
| [`backend/`](backend/) | **Host Laptop / GPU Server** | FastAPI + Uvicorn cognitive server (`:8000`), Protocol 2.0 streaming pipeline, Silero VAD, Moonshine / `faster-whisper` / Groq Whisper STT, Groq LLM streaming, deterministic YAML child-safety engine, FTS5 memory, Kokoro TTS, and Laptop Audio Mode | [backend/README.md](backend/README.md) |
| [`dashboard/`](dashboard/) | **Parent Mobile / Web** | React Native + Expo TypeScript companion app ("Nothing OS"-inspired dark UI), live camera target tap-selection, `FOLLOW`/`INTERACT`/`STOP`, privacy switches, daily limits, pedagogical reports, and zero-dependency Node mock server | [dashboard/README.md](dashboard/README.md) |
| [`firmware/`](firmware/) | **ESP32-S3-WROOM-1** | Embedded C++ / Arduino face rasterizer driving an 800×480 ST7265 RGB565 display + GT911 touch with double-PSRAM framebuffers and back-pressured UART `FRAME`/`ACK` protocol | [firmware/esp32-face/README.md](firmware/esp32-face/README.md) |
| [`docs/`](docs/) | **Documentation** | Single source of truth for system architecture, WebSocket/UART contracts, Pi 5 BCM wiring & power distribution, 16-stage hardware validation runbook, benchmarks, and known limitations | [docs Index](#documentation-index) |

---

## Expressive Face V3 Showcase

The Pi's `ExpressionDirector` drives a 21-segment eye animation state machine (`elo_core/face/`) rendered locally at 30 FPS on the ESP32-S3 over 460800-baud UART:

| `intro_hii` | `05_curious` | `08_excited` | `13_cute_blush` | `14_thinking` | `20_sleep` |
| :---: | :---: | :---: | :---: | :---: | :---: |
| ![Hi](docs/assets/face-emotions/intro_hii.png) | ![Curious](docs/assets/face-emotions/05_curious.png) | ![Excited](docs/assets/face-emotions/08_excited.png) | ![Blush](docs/assets/face-emotions/13_cute_blush.png) | ![Thinking](docs/assets/face-emotions/14_thinking.png) | ![Sleep](docs/assets/face-emotions/20_sleep.png) |

See all 22 rendered emotional states and the UART protocol in [`docs/protocols/esp32-uart-face.md`](docs/protocols/esp32-uart-face.md).

---

## Key Technical Highlights

- **Interruptible Protocol 2.0 Audio Streaming (`/ws/robot/v2`):** Streams `20 ms` 16 kHz mono PCM16 input frames (`640 bytes`) over a persistent Bearer-authenticated WebSocket into continuous audio conditioning, per-turn Silero VAD, and bounded overlapping STT windows. Kokoro-82M synthesizes checked clauses into `48 kHz` stereo S16LE packets prefixed with a `52-byte` `ELO2` session/turn/epoch/sequence header so the Pi can flush stale audio instantly on barge-in.
- **Deterministic Child-Safety Guardrails (`backend/knowledge/safety/`):** Input and cumulative clause output checks enforce 22 child-safety categories (prompt injection, credential extraction, self-harm, violence, parental-control evasion, secrecy) purely in deterministic YAML/regex code before any clause enters TTS synthesis.
- **Leased Edge Vision & Metric Target Model (`robot/elo_vision/`, `robot/elo_brain/`):** Picamera2 + quantized `SSD-MobileNet V1` (`detect.tflite`) + sparse optical flow run inside a demand-leased worker process (`CapabilityRegistry`), feeding a Kalman-filtered metric target estimator (`MetricTargetModel`) and timestamped frame-history hit testing (`/v2/target/select`).
- **Dual Voice Routing (`dashboard/` + `backend/app/laptop_audio/`):** Parents can switch voice interaction cleanly between onboard Pi hardware (`ELO Hardware`) and the host computer's microphone/speakers (`Laptop Mode`) directly from Dashboard settings.
- **Hardware-Free Development & Replay:** Includes simulated `DEV_MODE=true` backend adapters, `ELOCore(replay_mode=True)` + 16 deterministic golden scenarios on the robot side, and a zero-dependency Node.js mock Pi server (`npm run mock`) for the mobile app.

---

## Quickstart (Local Development & Simulation Mode)

You can run the full software stack locally on a single machine without physical Raspberry Pi or ESP32 hardware.

### 1. Start the AI Backend (`DEV_MODE`)

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate   |   Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

Run with simulated STT/LLM/TTS adapters (no Groq API key or GPU models required):

```powershell
# PowerShell
$env:DEV_MODE = "true"
$env:ROBOT_DEVICE_TOKEN = "local-dev-token"
python run.py
```

```bash
# Linux / macOS
DEV_MODE=true ROBOT_DEVICE_TOKEN=local-dev-token python run.py
```

Verify at `http://127.0.0.1:8000/health` and exercise 50 simulated Protocol 2.0 WebSocket turns:

```bash
python scripts/v2_simulator.py --turns 50
pytest tests -q
```

### 2. Start the Parent Dashboard & Mock Robot Server

```bash
cd dashboard
npm install
cp .env.example .env   # Set EXPO_PUBLIC_ELO_CORE_URL=http://localhost:8090 for mock mode

# Terminal 1: Start zero-dependency mock Pi Core on :8090
npm run mock

# Terminal 2: Start Expo app (press w for Web, a for Android, i for iOS)
npm start
```

### 3. Run Robot Replay & Contract Checks

```bash
cd robot
pip install -r requirements.txt
python -B tools/verify_hardware.py --json
python -B tools/verify_contract.py
python -B tools/run_golden_suite.py
```

> For physical Raspberry Pi 5 deployment, hardware wiring, and staged commissioning, follow [`docs/hardware/wiring-and-power.md`](docs/hardware/wiring-and-power.md) and [`docs/hardware/validation-runbook.md`](docs/hardware/validation-runbook.md).

---

## Engineering Verification Status

This repository distinguishes verified software checks from pending physical hardware commissioning:

| Subsystem | Verification Scope | Observed Result | Remaining Hardware / Live Gate |
| :--- | :--- | :--- | :--- |
| **AI Backend** | `pytest tests -q` (`DEV_MODE=true`) | **200 passed** | Live Groq/Kokoro audio quality & latency measurements |
| **Backend Protocol Sim** | `v2_simulator.py` (localhost CPU, silent fake TTS) | **50/50 turns** + **10/10 cancels** passed | Recorded speech accuracy & live target latency (`p50 <= 1.3s`) |
| **Parent Dashboard** | `npm run typecheck` (`tsc --noEmit`) | **0 errors** | End-to-end live Pi Wi-Fi reconnect & camera stress test |
| **Robot Brain & HAL** | `verify_hardware.py`, `verify_contract.py`, `run_golden_suite.py` | **16/16 golden simulated**, schema & SHA-256 valid | Measured camera/range/drive calibration & physical E-stop |
| **Robot Unit & Replay** | `unittest discover -s tests` (Windows `.venv` + `.build-tools`) | **93/94 passed** (`test_live_v2` spawn failure) | Resolve integrated `elo-voice` spawn/backpressure timing & 2-hr Pi soak |
| **Pi 5 Live Bench** | On-Pi check (`2026-11-15`, motors disabled) | Camera `32.4 fps`, OV5647, `gpiochip4`, audio playback OK | Mic ch1 silent, ESP32 UART ACK timeouts, ultrasonic range check |

Full test evidence, logs, and caveats are documented in [`docs/engineering/test-and-validation.md`](docs/engineering/test-and-validation.md) and [`docs/engineering/known-limitations.md`](docs/engineering/known-limitations.md).

---

## Documentation Index

- **Project Story**
  - [ELO Story Showcase Website](https://elo-story2.vercel.app/) — External interactive project story for ELO
- **Architecture**
  - [System Overview & Responsibility Boundaries](docs/architecture/system-overview.md)
  - [Raspberry Pi V2 Process & Safety Model](docs/architecture/process-model.md)
  - [Streaming Cognition & Cancellation Architecture](docs/architecture/streaming-cognition.md)
- **Protocols & Contracts**
  - [Pi ↔ AI Backend Protocol 2.0 (`/ws/robot/v2`)](docs/protocols/pi-backend-v2.md)
  - [Pi ↔ Parent Dashboard REST & WebSocket Contract](docs/protocols/pi-dashboard-v2.md)
  - [ESP32-S3 UART Face Protocol & Emotion Reference](docs/protocols/esp32-uart-face.md)
- **Hardware & Commissioning**
  - [Raspberry Pi 5 GPIO Pinout, Power & Wiring](docs/hardware/wiring-and-power.md)
  - [Controlled Hardware Validation & Commissioning Runbook](docs/hardware/validation-runbook.md)
- **Engineering Records**
  - [Test Results & Validation Ledger](docs/engineering/test-and-validation.md)
  - [Simulated Latency Benchmarks](docs/engineering/latency-benchmarks.md)
  - [Known Limitations & Open Hardware Gates](docs/engineering/known-limitations.md)
  - [V1 → V2 Architecture Changelog](docs/engineering/changelog.md)
