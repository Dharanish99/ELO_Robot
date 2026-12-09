# Simulated Latency Benchmarks & Performance Targets

> **Scope Warning:** All measurements below come from localhost WebSocket orchestration (`DEV_MODE=true`, deterministic STT/LLM, silent `FakeTTS`, synthetic 500 ms input tone). They validate protocol overhead, cancellation guards, and queueing behavior—**not** live Groq/Kokoro inference latency or Pi audio/DAC timings.

## Localhost Protocol 2.0 Simulation (`2026-09-28`)

Environment: Windows, Python 3.12, CPU, Uvicorn localhost, persistent `/ws/robot/v2`. Machine-readable artifacts are stored under [`../validation/`](../validation/).

| Metric | Samples | p50 (ms) | p95 (ms) | p99 (ms) |
| :--- | ---: | ---: | ---: | ---: |
| Client `turn_end` to first PCM packet receipt | 50 | `12.845` | `18.928` | `28.599` |
| Backend endpoint to first PCM send | 50 | `11.984` | `17.929` | `27.660` |
| Backend LLM request to first token | 50 | `0.026` | `0.039` | `0.056` |
| Client `cancel` request to terminal receipt | 10 | `0.971` | `47.573` | `77.973` |
| Backend `cancel` receipt to terminal send | 10 | `0.149` | `0.219` | `0.244` |

- **Turn completion:** `50/50` simulated turns succeeded (`0` failures).
- **Interruption & reconnect:** `10/10` cancellation cycles terminated cleanly and reconnected with fresh session IDs.
- **Emotion ordering:** `emotion` preceded the first speech clause in `50/50` conversational turns.

---

## Production Performance Targets (Pending Live Measurement)

Live acceptance requires repeating `backend/scripts/v2_simulator.py --wav <16k-mono.wav> --realtime` and `v2_prompt_eval.py --live` with real Groq credentials, Kokoro weights, and physical Pi audio:

| Target | Goal | Status |
| :--- | :--- | :--- |
| Endpoint to first meaningful spoken PCM | `p50 <= 1.3 s`, `p95 <= 2.0 s` | **NOT VERIFIED** |
| Spoken clause naturalness & crossfade | Audible continuity without clipping | **NOT VERIFIED** |
| Emotion timing before speech | `>= 95%` timely emission | **NOT VERIFIED** (live LLM) |
| Barge-in playback flush | Zero stale-turn audio after ring flush | **NOT VERIFIED** (live hardware) |
