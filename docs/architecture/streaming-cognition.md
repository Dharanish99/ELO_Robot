# Streaming Cognition & Cancellation Architecture (`backend/`)

ELO Backend V2 turns remote cognition from a blocking request-and-wait chatbot into an **interruptible, bounded streaming pipeline** over `/ws/robot/v2`. The V1 batch `/ws/robot` route remains intact for backward compatibility.

## Execution Pipeline

```text
WebSocket Receiver (always nonblocking for turn controls & cancel)
  -> 100-frame bounded input queue (2 s capacity at 20 ms/frame)
  -> Continuous DC blocker, fixed/auto gain, & limiter
  -> Per-turn Silero VAD recurrent state (512 samples/step)
  -> Windowed Groq Whisper STT (2000 ms windows / 400 ms overlap)
     [Fallback on provider failure: local int8 faster-whisper -> Moonshine]
  -> Deterministic Input Safety Engine (22 YAML categories)
  -> <=50 ms SQLite FTS5 BM25 memory lookup + bounded persona prompt
  -> Streaming Groq LLM (fast vs deterministic reasoning route)
  -> Incremental tag/word parser (emotion + allowlisted action + short clauses)
  -> Cumulative fail-closed Output Safety Engine (pre-TTS & pre-send)
  -> Bounded 2-clause queue -> Kokoro-82M TTS -> 24k mono to 48k stereo S16LE
  -> Guarded JSON/Binary WebSocket Writer (shared seq + epoch)
  -> Post-terminal metadata extraction & gated persistence (off speech critical path)
```

## Key Engineering Decisions

### 1. Windowed Incremental Recognition
Groq Whisper exposes a file transcription API rather than native bidirectional token streaming. Rather than buffering an unbounded utterance, `app/v2/recognition.py` maintains at most one `2000 ms` sliding audio window (`400 ms` overlap) and merges matching tail/prefix words into `transcript_partial` updates, finalized on `turn_end`. Slow STT filling the 100-frame input queue emits explicit `AUDIO_BACKPRESSURE`.

### 2. Bounded Native Inference Workers (`app/v2/workers.py`)
Local STT (`faster-whisper`, `Moonshine`) and `Kokoro` execute blocking C++/PyTorch/ONNX code. Cancelling an `asyncio` task cannot forcibly kill an in-flight native call. Therefore, V1 and V2 share single-worker `NativeAdapter` permits that stay held until the native thread actually exits, preventing concurrent GPU/CPU corruption or unbounded executor pileups. Output writer guards check object identity, session lifetime, turn epoch, and state before transmitting anything after cancellation.

### 3. Fail-Closed Multi-Stage Safety (`app/safety/`)
- Safety relies strictly on deterministic regex/rule matching against `backend/knowledge/safety/*.yaml` (no secondary LLM call).
- **Input Safety** checks transcripts for 6 action tiers (`ALLOW`, `ALLOW_WITH_CAUTION`, `REFUSE`, `REDIRECT`, `TRUSTED_ADULT`, `EMERGENCY`). Refusals/emergencies bypass LLM generation and speak curated ELO-voiced templates with an extended 30-second audio budget so critical guidance is never truncated.
- **Output Safety** checks accumulating LLM text before clause synthesis, before socket send, and at completion. Any match or checker exception aborts the turn immediately.

### 4. Race-Safe Cancellation & Barge-In
Turn states progress strictly through `receiving -> stt_final -> llm_streaming -> speech_streaming -> done` (or `cancelling -> cancelled`). Receiving `cancel` invalidates the active epoch immediately before yielding, serializes one terminal `cancelled` event behind any in-flight write, tears down the producer/TTS `TaskGroup`, and guarantees no stale old-turn events leak after termination.

### 5. Off-Critical-Path Persistence & Bounded Telemetry
- FTS5 memory retrieval runs under a strict `50 ms` budget (`empty` fallback on timeout).
- Turn persistence and memory extraction run asynchronously **after** speech terminal publication and are skipped entirely on cancelled/errored turns or when `REPORT_VISIBILITY=false`.
- Rotating JSONL stage traces (`logs/v2-traces.jsonl`, 1024-entry queue, `5 MB × 3` backups) capture timings without storing transcripts, raw audio, or credentials. Rolling `/metrics` histograms cap at `4096` samples per metric.
