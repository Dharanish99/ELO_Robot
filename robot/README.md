# ELO Robot Runtime (`robot/`)

Onboard Raspberry Pi 5 robotics software for **ELO**. This directory is self-contained so it can be copied or packaged cleanly onto the Pi (`tools/package_pi.py`) without pulling down the backend server or mobile app.

---

## Architecture Summary

The entry point is `elo_core.main` (`ELOCore`). It owns local state, APIs, behavior arbitration, metric target modeling, obstacle planning, ultrasonic sensing, UART display scheduling, and the **100 Hz Plane R reflex loop**, while supervising two isolated worker processes:

- **`elo-vision` (`elo_vision/`):** Demand-leased via `CapabilityRegistry`. Acquires `Picamera2`, `SSD-MobileNet V1` (`models/detect.tflite`), tracker, sparse optical flow, and JPEG preview frames only when active consumers (`follow`, `targets`, `camera_preview`, `idle_observe`) hold a lease.
- **`elo-voice` (`elo_voice/`):** Persistent nonblocking ALSA PCM capture (`48 kHz` stereo S32_LE decimated to `16 kHz` mono) and playback (`48 kHz` stereo S16_LE), GCC-PHAT localization, playback-aware ego-speech gating, pre-rendered Piper reflex clips (`assets/reflex/`), and the Protocol 2.0 WebSocket client to `backend/`.

> **Safety Gate:** Motor output is disabled by default (`ELO_MOTION_ENABLED=0`). `MotionOutputBoundary` unlocks physical translation only when valid measured camera, range, and drive calibration files, a matching configuration-bound acceptance record (`tools/commission_motion.py`), and `ELO_MOTION_ENABLED=1` are all present. Dashboard and backend commands can never bypass Plane R.

---

## Directory Layout

| Path | Responsibility |
| :--- | :--- |
| `elo_core/` | Coordinator (`core.py`), REST server `:8090` (`api.py`), Dashboard WS `:8091` (`ws_api.py`), settings, display scheduler, and Face V3 state machine (`face/`) |
| `elo_brain/` | Affect, attention, `BehaviorArbiter`, `MetricTargetModel` (EKF), obstacle-aware motion planner, `ResourceGovernor`, replay & 16 golden scenarios |
| `elo_vision/` | Leased vision worker, letterbox & fovea preprocessing, sparse optical flow |
| `elo_voice/` | Stereo ALSA capture/playback, GCC-PHAT DOA, Protocol 2.0 client, mock backend peer |
| `elo_hal/` | Hardware Abstraction Layer (`motor.py`, `ultrasonic.py`, `camera.py`, `display_uart.py`, `pcm.py`, `motion_output.py`, `replay_devices.py`) |
| `elo_runtime/` | Multi-process IPC contracts, bounded queues, process supervisor, and simulators |
| `elo_follow/` | Retained V1 compatibility shims (legacy standalone entrypoint blocked unless `ELO_ENABLE_LEGACY_FOLLOW=1`) |
| `hardware.toml` | Single source of truth for GPIO reservations, TB6612FNG, HC-SR04s, Picamera2, UART, and ALSA devices |
| `config/config.toml` | Behavioral tuning defaults |
| `assets/reflex/` | 14 pre-rendered 48 kHz stereo Piper local reflex audio clips (`acknowledgement`, `apology`, `backchannel`, `confusion`, `delight`, `thinking`) |
| `models/` | `detect.tflite` (quantized SSD-MobileNet V1), `detect.tflite.sha256`, and COCO `labels.txt` |
| `tools/` | Calibration (`calibrate_*.py`), commissioning (`commission_motion.py`), hardware checks (`verify_hardware.py`), contract checks, replay, and Pi packaging |
| `deploy/systemd/` | Offline IPC-contract service unit templates (production service is installed via `install_service.sh`) |
| `tests/` | Unit, safety, protocol, display transport, and replay test suite |

---

## Setup & Operation on Raspberry Pi 5

### 1. Bootstrap Environment (64-bit Raspberry Pi OS)

```bash
cd ~/elo/robot   # or extracted Pi bundle root
chmod +x *.sh tools/*.sh
./setup_pi.sh
cp -n .env.example .env
nano .env        # Set BACKEND_HTTP_URL, BACKEND_WS_URL, ROBOT_DEVICE_TOKEN; keep ELO_MOTION_ENABLED=0
```

### 2. Verify Hardware Configuration (Motors Disconnected)

```bash
source .venv/bin/activate
python -B tools/verify_hardware.py --probe --json
```

### 3. Run Foreground or Install Systemd Service

```bash
# Foreground
./start.sh

# Or install elo-core.service
./install_service.sh
```

- **REST API:** `http://<PI-IP>:8090`
- **Dashboard WebSocket:** `ws://<PI-IP>:8091/v2/ws` (alias `/ws/app`)

---

## Development Host Verification

Run replay, contract, hardware-schema, and unit tests without Pi hardware:

```bash
python -B tools/verify_hardware.py --json
python -B tools/verify_contract.py
python -B tools/run_golden_suite.py
python -B -m unittest discover -s tests -q
```

For detailed wiring, pinouts, and the 16-stage commissioning checklist, see:
- [`../docs/hardware/wiring-and-power.md`](../docs/hardware/wiring-and-power.md)
- [`../docs/hardware/validation-runbook.md`](../docs/hardware/validation-runbook.md)
- [`../docs/architecture/process-model.md`](../docs/architecture/process-model.md)
