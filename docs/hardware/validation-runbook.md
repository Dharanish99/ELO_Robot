# Controlled Hardware Validation & Commissioning Runbook

**Purpose:** Staged verification and commissioning sequence for the physical **Raspberry Pi 5** + **ESP32-S3** + **AI Backend** assembly. Software simulations (`SIMULATED PASS`) never substitute for physical hardware checks.

---

## Global Safety Controls

- Keep the **motor battery disconnected** and `ELO_MOTION_ENABLED=0` for Tests 1–6, 8–9, and 13–16.
- Keep a clear floor area and a second operator at a physical motor-battery disconnect for any powered motor check (Tests 7, 10–12).
- Never bypass calibration or acceptance gates; do not populate `robot/data/*calibration.toml` with estimated/synthetic numbers.

---

## Staged Hardware Validation Matrix (Tests 1–16)

| Test | Stage | Hardware State | Primary Command / Verification |
| :---: | :--- | :--- | :--- |
| **1** | **Boot & Profile Probe** | Battery disconnected | `python -B tools/verify_hardware.py --probe --json`, `pinctrl get 7`, `pinctrl get 18-21`, `arecord -l`, `aplay -l` |
| **2** | **Audio Loopback** | Battery disconnected, low speaker volume | `speaker-test -D plughw:ELOAUDIO,1 -c 2 -r 48000 -F S16_LE -t sine -f 1000` + `arecord`/`aplay` loopback |
| **3** | **Stereo Mic Verification** | Battery disconnected | `arecord -D hw:ELOAUDIO,0 -f S32_LE -c 2 -r 48000 -d 5 /tmp/elo-stereo.wav` -> `tools/analyze_stereo.py` (confirm L/R channel mapping before enabling signed DOA) |
| **4** | **UART Display Soak (30 min)** | Battery disconnected, ESP32 connected | `./start.sh` + sample `GET /v2/metrics` for `display.transport` ACKs, timeouts, and rolling p99 latency |
| **5** | **Camera & Intrinsics** | Battery disconnected | `rpicam-hello -t 3000`; capture >=5 checkerboard images -> `tools/calibrate_camera.py ... --output data/camera_calibration.toml` |
| **6** | **Detector Startup** | Battery disconnected | `python -B tools/test_detection.py` (30 frames, valid SHA-256 & finite normalized boxes) |
| **7** | **Wheels-Lifted Motor & Stop** | Chassis elevated on stand, cutoff ready | `sudo -E .venv/bin/python tools/test_motors.py`, verify direction, slew trace, and physical battery disconnect stop |
| **8** | **Ultrasonic Geometry** | Battery disconnected, level shifters verified | `sudo -E .venv/bin/python tools/test_ultrasonic.py` with tape-measured targets on front, left, and right sensors |
| **9** | **Target Range Calibration** | Stationary robot, motors disabled | Record `data/range_observations.csv` (`0.6–3.0 m`) -> `tools/calibrate_range.py ... --output data/range_calibration.toml` |
| **10** | **Stationary Target Follow** | Negative check first; then commissioned low-speed run | Confirm uncommissioned `POST /mode {"mode":"FOLLOW"}` returns `400`; after `tools/commission_motion.py`, verify proxemic stop & Dashboard `STOP` |
| **11** | **Walking Target Follow** | Tethered, clear level path, spotter ready | Timestamped selection + `FOLLOW`; verify target lock retention and immediate stop on target loss |
| **12** | **Obstacle Avoidance** | Tethered, soft obstacles | Verify front/dead-end/unknown ultrasonic readings stop translation; turns only into measured clear arcs |
| **13** | **Barge-In & Cancellation** | Motors disconnected, live backend `/ws/robot/v2` | Interrupt playback mid-response via `/interaction/end` and acoustic barge-in; confirm immediate playback flush |
| **14** | **Backend Disconnect Recovery** | Motors disconnected | Stop backend mid-session; verify local Pi `STOP`/API/affect remain responsive and reconnects cleanly |
| **15** | **Dashboard Disconnect Recovery** | Motors disconnected | Disconnect Dashboard mid-preview; confirm preview lease auto-expires and reconnect acquires fresh state |
| **16** | **Two-Hour Thermal/RSS Soak** | Bench stationary, motors disabled | Poll `/v2/metrics` & `/v2/state` for 2 hours; verify bounded queues, RSS stability, and zero sensor/lease leaks |

---

## Commissioning & Motion Gate Workflow

Physical translation unlocks only after all three measured calibrations and physical acceptance are recorded:

```bash
cd robot
source .venv/bin/activate
# 1. Generate data/camera_calibration.toml, data/range_calibration.toml, data/drive_calibration.toml
# 2. Record verified acceptance evidence:
python -B tools/commission_motion.py
# 3. Verify GET /v2/state reports local_acceptance_recorded
# 4. Explicitly set ELO_MOTION_ENABLED=1 in robot/.env for the commissioned Pi deployment
```

---

## Supervised Uncalibrated Demo Mode (`--demo-uncalibrated`)

For controlled, short recordings prior to full metric calibration, `elo_core.main` supports an isolated `--demo-uncalibrated` mode with strict hardcoded guardrails (`robot/elo_core/demo_uncalibrated.py`):
- Starts with **Demo Motion disabled** (must be explicitly armed via Dashboard switch + target lock + `Follow`).
- Hard-capped at **25% PWM**, `15%/s` ramp, forward-only differential steering.
- Stops automatically if any ultrasonic sensor drops `<= 35 cm`, becomes stale (`> 300 ms`), target ages out (`> 300 ms`), person fills `> 60%` of frame height, `200 ms` watchdog expires, or `60 s` drive limit elapses.
- Logs every commanded output to `robot/runtime/uncalibrated_demo_*.jsonl`.
