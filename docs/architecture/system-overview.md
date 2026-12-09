# System Overview & Responsibility Boundaries

[![ELO Story](https://img.shields.io/badge/ELO_Story-Live_Website-000000?style=flat&logo=vercel&logoColor=white)](https://elo-story2.vercel.app/)

ELO is designed around a strict separation between **embodied safety/reflexes** and **remote cognitive intelligence**. No network outage, LLM hallucination, or parent-app command can bypass local physical safety stops on the robot body. For the narrative project showcase, visit the [ELO Story Website](https://elo-story2.vercel.app/).

## Four-Node Compute Topology

```text
+-------------------------------------------------------------------+
|  Parent Dashboard (dashboard/)                                    |
|  React Native + Expo (iOS / Android / Web)                        |
|  - Live camera viewport & timestamped target tap-selection        |
|  - FOLLOW / INTERACT / STOP controls & daily time limits          |
|  - Privacy toggles (Hardware Mic Mute, Report Visibility)         |
|  - Voice route selector: ELO Hardware vs Laptop Mode              |
+------------------+----------------------------------+-------------+
                   | LAN HTTP :8090 / WS :8091        | HTTP :8000 (Laptop Mode & Reports)
                   v                                  v
+--------------------------------------+   +------------------------------------------+
|  Raspberry Pi 5 Body (robot/)        |   |  AI Cognition Backend (backend/)         |
|  - elo_core: coordinator & API       |   |  - FastAPI + Uvicorn                     |
|  - elo_vision: Picamera2 + TFLite    |   |  - Silero VAD + Moonshine/Whisper/Groq   |
|  - elo_voice: ALSA + GCC-PHAT +      |<->|  - Groq LLM + Deterministic Safety YAML  |
|    Protocol 2.0 WS client            |   |  - SQLite FTS5 Memory + Kokoro-82M TTS   |
|  - elo_brain: Affect, Arbiter, EKF   |   |  - Laptop Audio PTT Service              |
|  - Plane R (100 Hz) -> TB6612FNG     |   +------------------------------------------+
+------------------+-------------------+
                   | UART /dev/ttyAMA0 @ 460800 baud (FRAME / ACK)
                   v
+--------------------------------------+
|  ESP32-S3 Face Display (firmware/)   |
|  - ESP32-S3-WROOM-1 N8R8             |
|  - 800x480 ST7265 RGB565 + GT911     |
|  - Dual PSRAM framebuffers           |
+--------------------------------------+
```

## Authority Planes (C / B / R)

| Plane | Component | Owns | Prohibited Actions |
| :--- | :--- | :--- | :--- |
| **Plane C** | `backend/` | STT, LLM dialogue, deterministic safety evaluation, memory retrieval/storage, Kokoro TTS, session reporting | Commanding GPIO, motors, ultrasonic triggers, or UART directly |
| **Plane B** | `robot/elo_brain/` | Drive/affect state, `BehaviorArbiter`, `MetricTargetModel` EKF, obstacle-aware planner, `ExpressionDirector` | Writing PWM directly to `TB6612FNG` |
| **Plane R** | `robot/elo_hal/` (`ReflexLoop` @ 100 Hz) | Intent TTL expiry, HC-SR04 freshness validation, hard obstacle stop, slew-rate & reversal dwell, `MotionOutputBoundary` | Accepting uncalibrated translation or raw remote motor requests |

## Non-Negotiable Safety Invariants

1. **Fail-Closed Motion Gate:** `ELO_MOTION_ENABLED` defaults to `0`. Unlocking physical translation requires measured camera, range, and drive calibration records, a configuration-bound physical acceptance record (`tools/commission_motion.py`), and `ELO_MOTION_ENABLED=1`. Editing `hardware.toml` or any calibration file automatically invalidates the acceptance digest.
2. **Stale/Unknown Ultrasonic Readings Stop Motion:** An absent, timed-out, or stale HC-SR04 reading (> `300 ms`) is never treated as clear space; Plane R immediately inhibits forward translation.
3. **Local `STOP` Independence:** Dashboard `STOP`, target loss, or backend disconnect triggers immediate local motor zeroing and audio/interaction cleanup without waiting for remote acknowledgment.
4. **Raw Audio Privacy:** Microphone PCM streams are buffered in memory only during active turns and discarded after VAD/STT; raw audio files are never persisted by default (`REPORT_VISIBILITY` governs transcript text persistence).
