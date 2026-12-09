# Raspberry Pi V2 Process & Safety Model

The active runtime entry point on the Raspberry Pi 5 is `robot/elo_core/main.py` (`ELOCore`).

## Running Topology

```text
elo_core.main (Parent Coordinator & Brain)
  ├── elo-vision (spawned on-demand via CapabilityRegistry leases)
  │     Picamera2 -> SSD-MobileNet V1 -> Tracker -> Sparse Optical Flow -> Observations / Preview JPEG
  │
  ├── elo-voice (persistent supervised child process)
  │     Nonblocking ALSA PCM -> Stereo Decimation & GCC-PHAT -> Protocol 2.0 WS -> Playback Ring + Reflex WAVs
  │
  ├── Plane R Thread (100 Hz deterministic reflex loop)
  │     Intent TTL -> Ultrasonic Freshness -> Safety / Slew / Reversal Dwell -> MotionOutputBoundary -> Motor HAL
  │
  ├── Display Scheduler + UART Sliding-Window Writer/Reader (/dev/ttyAMA0)
  └── REST API (:8090) + Dashboard Live WebSocket (:8091/v2/ws)
```

*(Note: Checked-in unit templates under `robot/deploy/systemd/` serve as offline IPC-contract fixtures; `robot/install_service.sh` installs the production `elo-core.service` coordinator unit.)*

## Vision Lifecycle (`CapabilityRegistry`)

Vision resources (`Picamera2` and TFLite inference) are reference-counted rather than held permanently open:
- Consumers (`follow`, `targets`, `camera_preview`, `idle_observe`, `attention`) acquire time-bounded leases.
- `elo-vision` starts capture and inference only while at least one lease is active, holds native resources across a short grace window, and shuts down cleanly when leases expire.
- Disabling `visibility` immediately revokes active vision paths and clears local target memory.

## Metric Target Model & Behavior Arbitration

1. **Perception Fusion (`elo_brain/target_model.py`):** Converts SSD-MobileNet detections into `TargetState` (range, bearing, radial/angular velocities, covariance, detection/identity/range confidence). Measured camera/range calibrations take precedence; conservative ultrasonic anchors provide low-confidence proximity cues below the translation-controller threshold.
2. **Behavior Arbitration (`elo_brain/behavior.py`):** `BehaviorArbiter` arbitrates `SafetyStop`, `Stuck`, `Converse`, `Greet`, `PersonFollow`, `AttentionTrack`, `React`, `IdleObserve`, and `Rest` with priority, dwell, hysteresis, and incumbency. Conversation and following operate as independent flags rather than mutually exclusive modes.
3. **Resource Governance (`elo_brain/resources.py`):** Samples parent and child RSS and applies ordered degradation—dropping JPEG preview, throttling vision rate, switching to fovea-only tracking, and suspending vision—while keeping brain, voice, display, and Plane R safety alive.
4. **Deterministic Replay (`elo_brain/replay.py`, `elo_brain/golden.py`):** `BoundedSessionRecorder` captures bounded observation/control/resource events for offline replay through the identical brain, safety, and expression modules (`tools/replay_session.py`, `tools/run_golden_suite.py`).
