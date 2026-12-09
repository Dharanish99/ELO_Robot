# Known Limitations & Open Engineering Gates

## 1. AI Cognition Backend (`backend/`)
- **Windowed STT vs Native Streaming:** Groq Whisper is a file transcription API; `app/v2/recognition.py` emulates streaming via overlapping `2000 ms` / `400 ms` WAV windows with heuristic tail/prefix word merging. Boundary word accuracy and remote STT cost need real speech evaluation.
- **Non-Preemptible Native Inference:** Cancelling a Python `asyncio` task cannot forcibly terminate an in-flight C++/PyTorch/ONNX call (`Moonshine`, `faster-whisper`, `Kokoro`). Fixed `NativeAdapter` permits keep resource usage bounded, but a permanently hung native library would require worker process isolation (future enhancement).
- **Deterministic Regex Safety Scope:** `backend/knowledge/safety/` guarantees fast, deterministic filtering across 22 categories, not full semantic moderation. Clauses already sent over the WebSocket before a late cumulative match cannot be retracted remotely—the Pi must flush its playback ring on `SAFETY_REJECTED`.
- **Single-Process Prototype Limits:** Default transport bounds allow 4 concurrent `/ws/robot/v2` sessions per process (`run.py`).

## 2. Raspberry Pi Robotics Runtime (`robot/`)
- **Physical Commissioning Pending:** Measured `camera_calibration.toml`, `range_calibration.toml`, and `drive_calibration.toml` records are not yet captured; `ELO_MOTION_ENABLED` must stay `0` until commissioned.
- **No Dedicated Hardware E-Stop Pin:** Current wiring omits a GPIO E-stop input. Powered motor testing requires an accessible physical battery disconnect switch.
- **TB6612FNG Thermal Headroom:** Paralleling two motors per channel on a single TB6612FNG requires stall-current and temperature monitoring under load.
- **Microphone Channel 1 & Signed DOA:** Live Pi audio testing (`2026-11-15`) measured `0.0` RMS on channel 1; signed sound-source bearing (`elo_voice/gcc_phat.py`) remains disabled until hardware channel order and `0.08 m` spacing are verified.
- **Integrated Voice Worker Timing:** Recorded live tests and Windows subprocess runs flagged a voice worker startup/backpressure timing issue (`test_live_v2.py` spawn failure / `capture_network_backpressure` noted in live Pi runbooks).

## 3. ESP32-S3 Display & Dashboard (`firmware/`, `dashboard/`)
- **ESP32 UART ACK Dropouts:** Live Pi bench logs (`2026-11-15`) recorded high ACK timeouts (`370` sent, `6` ACKs) on `/dev/ttyAMA0`; physical UART cable integrity, baud stability, and ESP32 loop timing need hardware verification.
- **Trusted-LAN Unauthenticated Boundary:** Pi REST (`:8090`) and Dashboard WebSocket (`:8091`) assume an isolated private Wi-Fi LAN without per-request user authentication.
