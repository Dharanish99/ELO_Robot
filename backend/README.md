# ELO AI Cognition Backend (`backend/`)

FastAPI + Uvicorn cognitive server for the **ELO** companion robot. Serves the **Protocol 2.0 streaming voice pipeline (`/ws/robot/v2`)**, legacy batch WebSocket (`/ws/robot`), Dashboard **Laptop Audio Mode (`/api/laptop-audio/*`)**, and parental session report APIs (`/api/reports/*`).

> **Boundary Guarantee:** The AI backend never controls motors, GPIO, or ultrasonic sensors. The Raspberry Pi retains sole authority over physical motion and safety stops.

---

## Pipeline Overview

```text
Pi / Laptop Mic (20 ms 16 kHz mono PCM)
  └─> DC Blocker / Gain / Limiter
  └─> Per-Turn Silero VAD (512-sample recurrent state)
  └─> Windowed STT (Groq Whisper w/ local Moonshine + faster-whisper fallback)
  └─> Deterministic Input Safety (22 YAML categories) + <=50 ms SQLite FTS5 Memory Lookup
  └─> Streaming Groq LLM + Incremental Emotion/Action Tag Parser
  └─> Cumulative Fail-Closed Output Safety Engine
  └─> Clause-by-Clause Kokoro-82M TTS (24 kHz mono -> 48 kHz stereo S16LE + ELO2 header)
  └─> Async Metadata & Report Persistence (off speech critical path)
```

---

## Prerequisites

| Requirement | Notes |
| :--- | :--- |
| **Python 3.11 or 3.12** | Required by runtime dependencies (`pyproject.toml`) |
| **`espeak-ng`** | Required by Kokoro TTS (`apt install espeak-ng`, `brew install espeak-ng`, or Windows release on `PATH`) |
| **NVIDIA GPU (Optional)** | CUDA speeds up Moonshine / `faster-whisper`; CPU fallback is automatic |
| **Groq API Key** | Required only when `DEV_MODE=false` |

---

## Quickstart

### 1. Install Dependencies & Configure Environment

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate   |   Linux/macOS: source .venv/bin/activate
pip install --upgrade pip
pip install -e ".[dev]"
cp .env.example .env
```

### 2. Development Mode (No API Keys or Models Required)

Runs deterministic fake STT/LLM/TTS adapters and marks `ready.simulated = true` in `/ws/robot/v2`:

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

### 3. Production Mode (With Real Models & Groq)

1. Fill in `GROQ_API_KEY`, `ROBOT_DEVICE_TOKEN` (matching `robot/.env`), `GROQ_MODEL`, `V2_FAST_MODEL`, and `V2_STT_MODEL` in `.env` with `DEV_MODE=false`.
2. Download local VAD/STT/TTS assets:
   ```bash
   python scripts/download_models.py
   ```
3. Start the server (listens on `0.0.0.0:8000` by default):
   ```bash
   python run.py
   ```
4. Verify `http://127.0.0.1:8000/health` and `http://127.0.0.1:8000/ready`.

---

## Key Endpoints

| Protocol / Method | Path | Purpose |
| :--- | :--- | :--- |
| `WS` | `/ws/robot/v2` | Protocol 2.0 streaming session (Bearer auth, 640B input, `ELO2` 52B PCM output, cancel/barge-in) |
| `WS` | `/ws/robot` | Legacy V1 batch turn protocol (retained for rollback) |
| `GET` | `/health`, `/ready`, `/metrics` | Service liveness, component readiness, rolling latency histograms & counters |
| `GET` | `/api/reports?limit=15`, `/api/reports/{id}`, `/api/session/current` | Parent session summaries, transcripts, and active session progress |
| `GET` / `POST` | `/api/restrictions`, `/api/privacy/visibility`, `/api/privacy/mute` | Parental time limit and privacy controls |
| `GET` / `POST` | `/api/laptop-audio/{status,session/start,session/end,start,stop,cancel,mute}` | Explicit push-to-talk local laptop microphone/speaker mode |

---

## Testing & Verification Tools

```bash
# Run full automated suite (200 tests, DEV_MODE)
DEV_MODE=true ROBOT_DEVICE_TOKEN=test-token pytest tests -q

# Lint syntax and imports
ruff check app scripts tests/v2 --select E9,F63,F7,F82,F401,I

# Protocol 2.0 stress simulation (against running server)
ROBOT_DEVICE_TOKEN=local-dev-token python scripts/v2_simulator.py --turns 50
ROBOT_DEVICE_TOKEN=local-dev-token python scripts/v2_simulator.py --turns 10 --cancel-after-ms 0 --reconnect

# Aggregate JSONL traces & run fixed prompt/safety evaluation
python scripts/v2_latency_report.py logs/v2-traces.jsonl
python scripts/v2_prompt_eval.py
```

For full protocol framing and streaming design details, see [`../docs/architecture/streaming-cognition.md`](../docs/architecture/streaming-cognition.md) and [`../docs/protocols/pi-backend-v2.md`](../docs/protocols/pi-backend-v2.md).
