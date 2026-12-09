# Test Results & Engineering Validation Ledger

This ledger separates **verified local software/simulation checks** from **on-Pi bench observations** and **pending commissioning gates**.

---

## 1. Local Monorepo Verification (2026-12-09)

Verified on Windows 11 (`Python 3.12.6`, `Node v24.19.0`) after consolidating the repository structure:

| Check | Command | Observed Result | Scope & Notes |
| :--- | :--- | :--- | :--- |
| **Backend Automated Suite** | `DEV_MODE=true ROBOT_DEVICE_TOKEN=test-token pytest tests -q` | **200 passed** (`25.68 s`) | Covers V1 + V2 unit, streaming parser, cancellation races, YAML safety (22 categories), FTS5 memory, reports, WebSocket protocol, and Laptop Audio Mode using fake adapters |
| **Dashboard Typecheck** | `npm run typecheck` (`tsc --noEmit`) | **Passed (0 errors)** | Validates all active TypeScript screens, navigation stacks, API client normalizers, and hooks |
| **Robot Hardware Schema** | `python -B tools/verify_hardware.py --json` | **`ok: true`** | Validates `hardware.toml` schema, GPIO collision-free reservations, and `detect.tflite` SHA-256 match; reports expected uncalibrated warnings |
| **Robot Golden Suite** | `python -B tools/run_golden_suite.py` | **16/16 `SIMULATED PASS`** | Deterministic replay verification; `physical_authority: disabled` |
| **Robot Unit & Replay Suite** | `python -B -m unittest discover -s tests -q` | **93/94 passed** (`18.76 s`) | 1 failure in `test_actual_core_workers_stream_turn_privacy_stop_and_shutdown` (`elo-voice` `SpawnProcess` exited on Windows spawn context); see [Known Limitations](known-limitations.md) |
| **Contract Audit** | `python -B tools/verify_contract.py` | **Passed** | Verifies cross-file protocol tokens across `robot/` and `docs/protocols/` |

---

## 2. Historical Raspberry Pi 5 Live Bench Report (2026-11-15)

Recorded on physical hardware (`raspberrypi5`, `aarch64`, Raspberry Pi OS kernel `6.18.34+rpt-rpi-2712`, motor battery disconnected / `ELO_MOTION_ENABLED=0`):

### Passed on Hardware
- `tools/verify_hardware.py --probe --json`: `ok=true` — detected `gpiochip4`, `/dev/ttyAMA0`, ALSA `ELOAUDIO` capture/playback, GPIO18–21 I2S mux, and `detect.tflite` SHA-256.
- **Camera & Detector:** `rpicam-still` detected `OV5647` (`640×480`); on-demand preview returned live JPEG at `32.4 fps`; `tools/test_detection.py` completed 30 frames.
- **Audio Playback & Capture:** `arecord` captured 4 s @ `48 kHz` stereo `S32_LE` (channel 0 RMS `0.0645`); local reflex WAV playback exited `0` on `plughw:ELOAUDIO,1`.
- **Privacy Mute & Motion Gate:** `POST /api/privacy/mute` returned `200` with `microphoneMuted=true` and `capture_ready=false`; `FOLLOW` was rejected (`400`) while `STOP` succeeded with `motion.enabled=false`.
- **Motor Direction Smoke (Wheels Secured):** Fixed `20%` PWM pulses confirmed correct forward/reverse/turn directions and full stop after each pulse.
- **Pi Unit Suite:** `78 tests passed` on the Pi in `7.672 s` (software/mock paths).

### Unresolved / Pending from Live Bench
- **Mic Channel 1 Silent:** Capture channel 1 measured `0.0` RMS; channel order and spacing remain unverified (`signed DOA` withheld).
- **ESP32 UART ACKs:** Physical UART opened, but sample counters recorded `370` frames sent vs `6` ACKs (`360` timeouts) — inspect firmware/UART cable timing before declaring display transport accepted.
- **Ultrasonic Distance Accuracy:** Sensors returned ~`57–63 cm` readings with occasional spikes (`211 cm`); controlled known-distance measurements remain pending.
- **Calibration & Live Voice Turn:** Camera, range, and drive calibration files are not yet measured; live Pi ↔ Backend end-to-end audio turn remains pending.

---

## 3. Continuous Integration (`.github/workflows/ci.yml`)

GitHub Actions executes three jobs on pushes and pull requests to `main`:
1. **`backend`:** `ruff check` (`E9,F63,F7,F82,F401,I`) + `pytest tests -q` in `DEV_MODE=true`.
2. **`robot`:** `verify_hardware.py --json`, `verify_contract.py`, `run_golden_suite.py`, and `unittest discover -s tests -q`.
3. **`dashboard`:** `npm ci` + `npm run typecheck` (`tsc --noEmit`).
