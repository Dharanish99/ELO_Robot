"""
Test running audio through the complete ELO AI Backend pipeline.
Takes 'hey_elo_direct.wav', resamples to 16kHz mono PCM16 (standard Pi input),
processes through:
  Preprocessor -> Silero VAD -> Moonshine STT -> Safety -> Groq LLM -> Kokoro TTS
And writes the resulting response audio to 'elo_pipeline_response.wav'.
"""

import asyncio
import io
import os
import sys
import wave

# Ensure project root is in sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
import soundfile as sf

from app.config import get_settings
from app.audio.models import AudioSegment
from app.core.database import init_database
from app.audio.vad import SileroVAD
from app.stt.moonshine import MoonshineSTT
from app.stt.whisper import WhisperSTT
from app.stt.fallback import FallbackSTT
from app.tts.kokoro import KokoroTTS
from app.ai.client import GroqClient
from app.safety.matcher import SafetyMatcher
from app.safety.rules import SafetyRuleEvaluator
from app.safety.responses import SafetyResponses
from app.safety.engine import InputSafetyEngine, OutputSafetyEngine
from app.memory.store import MemoryStore
from app.memory.retrieval import MemoryRetrieval
from app.memory.policy import MemoryGate
from app.sessions.manager import SessionManager
from app.core.pipeline import AudioPipeline
from app.core.state import RobotState


async def main():
    settings = get_settings()
    print("=" * 60)
    print("Testing Full ELO AI Pipeline with Real Models")
    print(f"Groq Model: {settings.GROQ_MODEL}")
    print(f"TTS Engine: Kokoro ({settings.KOKORO_VOICE})")
    print("=" * 60)

    # 1. Initialize Database
    await init_database(settings.DATABASE_URL)

    # 2. Safety Knowledge
    safety_path = settings.safety_knowledge_path()
    matcher = SafetyMatcher(safety_path)
    matcher.load()
    evaluator = SafetyRuleEvaluator(safety_path)
    evaluator.load()
    responses = SafetyResponses(safety_path)
    responses.load()
    input_safety = InputSafetyEngine(matcher, evaluator, responses)
    output_safety = OutputSafetyEngine(matcher, responses)

    # 3. Silero VAD
    vad = SileroVAD(
        threshold=settings.VAD_THRESHOLD,
        min_speech_ms=settings.VAD_MIN_SPEECH_MS,
        min_silence_ms=settings.VAD_MIN_SILENCE_MS,
        max_utterance_ms=settings.VAD_MAX_UTTERANCE_MS,
    )
    vad.load()

    # 4. Moonshine STT
    stt_primary = MoonshineSTT(
        model_id=settings.MOONSHINE_MODEL,
        device=settings.effective_stt_device,
    )
    stt_primary.load()

    stt_fallback = WhisperSTT(
        model_size=settings.WHISPER_MODEL,
        device=settings.effective_stt_device,
    )
    # Whisper loaded on demand if needed
    stt = FallbackSTT(primary=stt_primary, fallback=stt_fallback)

    # 5. Kokoro TTS
    tts = KokoroTTS(
        voice=settings.KOKORO_VOICE,
        lang_code=settings.KOKORO_LANG_CODE,
        device=settings.effective_tts_device,
        model_path=settings.KOKORO_MODEL_PATH,
        voices_path=settings.KOKORO_VOICES_PATH,
    )
    tts.load()

    # 6. Groq LLM
    llm = GroqClient(
        api_key=settings.GROQ_API_KEY,
        model=settings.GROQ_MODEL,
    )
    await llm.validate_model()

    # 7. Memory & Sessions
    memory_store = MemoryStore()
    memory_retrieval = MemoryRetrieval()
    memory_gate = MemoryGate()
    session_manager = SessionManager()

    # 8. AudioPipeline
    pipeline = AudioPipeline(
        vad=vad,
        stt=stt,
        llm=llm,
        tts=tts,
        input_safety=input_safety,
        output_safety=output_safety,
        memory_store=memory_store,
        memory_retrieval=memory_retrieval,
        memory_gate=memory_gate,
        session_manager=session_manager,
    )

    # 9. Load input audio ('hey_elo_direct.wav') and resample to 16kHz mono PCM16
    print("\n[IN] Loading 'hey_elo_direct.wav' as input audio...")
    data, sr = sf.read("hey_elo_direct.wav")
    if data.ndim > 1:
        data = data.mean(axis=1)

    # Resample to 16000 Hz if needed
    if sr != 16000:
        import scipy.signal
        num_samples = int(len(data) * 16000 / sr)
        data_16k = scipy.signal.resample(data, num_samples)
    else:
        data_16k = data

    pcm16_data = (np.clip(data_16k, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()

    segment = AudioSegment(
        raw_bytes=pcm16_data,
        sample_rate=16000,
        channels=1,
        encoding="pcm_s16le",
    )
    print(f"[IN] AudioSegment ready: {len(pcm16_data)} bytes, 16000 Hz, duration={segment.duration_ms:.1f}ms")

    # 10. Run through pipeline
    session_id = await session_manager.create_session("elo-test-probe")
    print(f"\n[PIPELINE] Processing utterance through pipeline...")
    result = await pipeline.process(
        audio=segment,
        session_id=session_id,
        robot_id="elo-test-probe",
        robot_state=RobotState(),
    )

    print("\n" + "=" * 60)
    print("PIPELINE EXECUTION RESULT")
    print("=" * 60)
    print(f"VAD Speech Detected : {result.vad_has_speech}")
    if result.transcript:
        print(f"STT Transcript      : {result.transcript.text!r}")
        print(f"STT Engine          : {result.transcript.engine}")
        print(f"STT Latency         : {result.transcript.latency_ms:.1f}ms")
    if result.elo_response:
        print(f"ELO Response Text   : {result.elo_response.text!r}")
        print(f"ELO Emotion         : {result.elo_response.emotion.value if result.elo_response.emotion else 'none'}")
        print(f"ELO Intent          : {result.elo_response.intent.value if result.elo_response.intent else 'none'}")
    if result.audio_result:
        print(f"TTS Audio Bytes     : {len(result.audio_result.audio_bytes)}")
        print(f"TTS Sample Rate     : {result.audio_result.sample_rate} Hz")
        print(f"TTS Format          : {result.audio_result.format}")
        print(f"TTS Latency         : {result.audio_result.latency_ms:.1f}ms")

        # Save output WAV file
        out_filename = "elo_pipeline_response.wav"
        with open(out_filename, "wb") as f:
            f.write(result.audio_result.audio_bytes)
        print(f"\n[OK] Saved ELO response WAV to: {out_filename}")

    print(f"Total Pipeline Latency: {result.total_latency_ms:.1f}ms")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
