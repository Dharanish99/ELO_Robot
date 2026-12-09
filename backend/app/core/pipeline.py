"""
ELO AI Backend — Core Audio→Response Pipeline
Orchestrates the full request lifecycle:
Raw PCM → Input Amplification & Conditioning → Silero VAD → STT (Moonshine / Whisper)
→ Input Safety → Memory Retrieval → ELO Prompt → Groq LLM → Output Safety → Kokoro TTS → Storage.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import List, Optional

from app.ai.client import GroqClient
from app.ai.prompts import build_prompt
from app.ai.schemas import ELOResponse, EmotionEnum, IntentEnum
from app.audio.models import AudioResult, AudioSegment, TranscriptionResult
from app.audio.preprocessing import AudioPreprocessor, ProcessedAudio, normalize_audio
from app.audio.vad import SileroVAD
from app.core.logging_setup import get_logger, set_request_context
from app.core.metrics import metrics
from app.core.state import RobotState
from app.memory.policy import MemoryGate
from app.memory.retrieval import MemoryRetrieval
from app.memory.store import MemoryStore
from app.safety.engine import InputSafetyEngine, OutputSafetyEngine
from app.sessions.manager import SessionManager
from app.stt.fallback import FallbackSTT
from app.tts.base import TTSEngine

logger = get_logger(__name__)


@dataclass
class PipelineResult:
    """Complete result of a pipeline run with structured error tracking."""

    request_id: str
    transcript: Optional[TranscriptionResult] = None
    elo_response: Optional[ELOResponse] = None
    audio_result: Optional[AudioResult] = None

    vad_has_speech: bool = False
    vad_rejection_reason: Optional[str] = None

    safety_action: Optional[str] = None
    safety_blocked: bool = False

    processed_audio: Optional[ProcessedAudio] = None

    total_latency_ms: float = 0.0
    error: Optional[str] = None
    error_code: Optional[str] = None

    @property
    def has_response(self) -> bool:
        return self.elo_response is not None and self.audio_result is not None


class AudioPipeline:
    """
    Full audio-to-response pipeline.
    Ensures input amplification occurs BEFORE Silero VAD.
    Each step is independent, observable, and fails with structured codes.
    """

    def __init__(
        self,
        vad: SileroVAD,
        stt: FallbackSTT,
        llm: GroqClient,
        tts: TTSEngine,
        input_safety: InputSafetyEngine,
        output_safety: OutputSafetyEngine,
        memory_store: MemoryStore,
        memory_retrieval: MemoryRetrieval,
        memory_gate: MemoryGate,
        session_manager: SessionManager,
        context_turns: int = 10,
        max_memory_items: int = 5,
        max_memory_chars: int = 1500,
        preprocessor: Optional[AudioPreprocessor] = None,
    ) -> None:
        self.vad = vad
        self.stt = stt
        self.llm = llm
        self.tts = tts
        self.input_safety = input_safety
        self.output_safety = output_safety
        self.memory_store = memory_store
        self.memory_retrieval = memory_retrieval
        self.memory_gate = memory_gate
        self.session_manager = session_manager
        self.context_turns = context_turns
        self.max_memory_items = max_memory_items
        self.max_memory_chars = max_memory_chars

        if preprocessor is None:
            from app.config import get_settings  # noqa: PLC0415
            s = get_settings()
            self.preprocessor = AudioPreprocessor(
                gain_db=s.AUDIO_INPUT_GAIN_DB,
                max_gain_db=s.AUDIO_MAX_GAIN_DB,
                limiter_ceiling_db=s.AUDIO_LIMITER_CEILING_DB,
                auto_gain=s.AUDIO_AUTO_GAIN,
                target_rms_dbfs=s.AUDIO_TARGET_RMS_DBFS,
                auto_gain_max_db=s.AUDIO_AUTO_GAIN_MAX_DB,
                dc_block=s.AUDIO_DC_BLOCK,
                highpass_enabled=s.AUDIO_HIGHPASS_ENABLED,
            )
        else:
            self.preprocessor = preprocessor

    async def process(
        self,
        audio: AudioSegment,
        session_id: str,
        robot_id: str,
        robot_state: Optional[RobotState] = None,
        request_id: Optional[str] = None,
    ) -> PipelineResult:
        """
        Full pipeline: audio → response.
        Never raises; errors captured with structured codes in PipelineResult.
        """
        if not request_id:
            request_id = str(uuid.uuid4())

        set_request_context(
            request_id=request_id,
            session_id=session_id,
            robot_id=robot_id,
        )

        t_total = time.monotonic()
        result = PipelineResult(request_id=request_id)

        # ── Step 1: Input Amplification & Conditioning (BEFORE VAD) ───────────
        try:
            processed = self.preprocessor.process(
                pcm_bytes=audio.raw_bytes,
                sample_rate=audio.sample_rate,
                channels=audio.channels,
            )
            result.processed_audio = processed
            metrics().record_latency("audio_preprocessing_gain_db", processed.gain_db_applied)
            if processed.clipped_samples > 0:
                metrics().increment("audio_clipping_count", processed.clipped_samples)

            logger.info(
                f"[AUDIO] input_rms_dbfs={processed.original_rms_dbfs} processed_rms_dbfs={processed.processed_rms_dbfs} gain_db={processed.gain_db_applied} clipped_samples={processed.clipped_samples} duration_ms={processed.duration_ms}",
                input_rms_dbfs=processed.original_rms_dbfs,
                processed_rms_dbfs=processed.processed_rms_dbfs,
                gain_db=processed.gain_db_applied,
                clipped_samples=processed.clipped_samples,
                duration_ms=processed.duration_ms,
            )

            # Update audio segment with amplified/conditioned PCM16
            audio = AudioSegment(
                raw_bytes=processed.pcm_bytes,
                sample_rate=processed.sample_rate,
                channels=1,
                encoding="pcm_s16le",
            )
        except Exception as exc:
            logger.error("Audio preprocessing failed", error=str(exc))
            result.error = f"Audio preprocessing failed: {exc}"
            result.error_code = "AUDIO_PREPROCESSING_FAILED"
            result.total_latency_ms = (time.monotonic() - t_total) * 1000
            return result

        # ── Step 2: Silero VAD ────────────────────────────────────────────────
        logger.info("[VAD] started")
        try:
            vad_result = self.vad.analyze(audio)
            result.vad_has_speech = vad_result.has_speech
            result.vad_rejection_reason = vad_result.rejection_reason

            if not vad_result.has_speech:
                logger.info(
                    "[VAD] no speech detected",
                    reason=vad_result.rejection_reason,
                    voiced_duration_ms=vad_result.voiced_duration_ms,
                )
                result.error = "No speech detected after audio preprocessing."
                result.error_code = "STT_NO_SPEECH"
                result.total_latency_ms = (time.monotonic() - t_total) * 1000
                return result

            # Use trimmed audio for STT if available
            if vad_result.trimmed_audio:
                audio = AudioSegment(
                    raw_bytes=vad_result.trimmed_audio,
                    sample_rate=audio.sample_rate,
                    channels=audio.channels,
                )
        except Exception as exc:
            logger.error("VAD step failed", error=str(exc))
            result.vad_has_speech = True  # Assume speech on VAD failure, proceed

        # ── Step 3: STT (Moonshine primary + Whisper fallback) ────────────────
        try:
            transcript = await self.stt.transcribe(audio, vad_result=vad_result if 'vad_result' in dir() else None)
            result.transcript = transcript

            if transcript.is_empty or transcript.error:
                logger.warning(
                    "STT produced empty or error result",
                    error=transcript.error,
                    engine=transcript.engine,
                )
                result.error = transcript.error or "STT returned empty transcript"
                if transcript.fallback_used or transcript.engine == "whisper":
                    result.error_code = "STT_WHISPER_FAILED"
                else:
                    result.error_code = "STT_MOONSHINE_FAILED"
                result.total_latency_ms = (time.monotonic() - t_total) * 1000
                return result

            metrics().record_latency("stt_latency_ms", transcript.latency_ms)

        except Exception as exc:
            logger.error("STT step failed", error=str(exc))
            result.error = f"STT failed: {exc}"
            result.error_code = "STT_MOONSHINE_FAILED"
            result.total_latency_ms = (time.monotonic() - t_total) * 1000
            return result

        user_text = transcript.text
        logger.info(f'[STT] engine={transcript.engine} transcript="{user_text}"')

        # ── Step 4: Input Safety Check ─────────────────────────────────────────
        safety_result = self.input_safety.check(user_text)
        result.safety_action = safety_result.action.value
        logger.info(f"[SAFETY] action={result.safety_action}")

        if safety_result.is_blocked:
            result.safety_blocked = True
            result.error_code = "SAFETY_REJECTED"
            metrics().increment("safety_block_count")
            elo_response = safety_result.safe_response
        else:
            # ── Step 5: Memory Retrieval ───────────────────────────────────────
            logger.info("[MEMORY] retrieving relevant memories...")
            try:
                memories = await self.memory_retrieval.retrieve_relevant(
                    query=user_text,
                    robot_id=robot_id,
                    limit=self.max_memory_items,
                    max_chars=self.max_memory_chars,
                )
                logger.info(f"[MEMORY] retrieved={len(memories)} memories")
            except Exception as exc:
                logger.error("Memory retrieval failed", error=str(exc))
                memories = []

            # ── Step 6: Build Prompt ───────────────────────────────────────────
            recent_turns = self.session_manager.get_recent_turns(
                session_id, max_turns=self.context_turns
            )

            messages = build_prompt(
                user_message=user_text,
                recent_turns=recent_turns,
                memories=memories,
                robot_state=robot_state,
                safety_context=safety_result.safety_context,
            )

            # ── Step 7: LLM Inference ──────────────────────────────────────────
            t_llm = time.monotonic()
            logger.info("[LLM] started")
            try:
                elo_response = await self.llm.complete(
                    messages=messages,
                    request_id=request_id,
                )
                logger.info(
                    f"[LLM] completed emotion={elo_response.emotion.value if elo_response.emotion else 'neutral'}",
                    emotion=elo_response.emotion.value if elo_response.emotion else "neutral",
                )
            except Exception as exc:
                logger.error("LLM step failed", error=str(exc))
                result.error = f"LLM failed: {exc}"
                result.error_code = "LLM_FAILED"
                from app.ai.client import _get_fallback_response  # noqa: PLC0415
                elo_response = _get_fallback_response()

            llm_latency_ms = (time.monotonic() - t_llm) * 1000
            metrics().record_latency("llm_latency_ms", llm_latency_ms)

            # ── Step 8: Output Safety Check ────────────────────────────────────
            try:
                elo_response = self.output_safety.check(elo_response)
            except Exception as exc:
                logger.error("Output safety check failed", error=str(exc))
                result.error_code = "OUTPUT_SAFETY_FAILED"

            # ── Step 9: Memory Writes ──────────────────────────────────────────
            if elo_response.memory_candidates:
                approved = self.memory_gate.filter_candidates(
                    [c.model_dump() for c in elo_response.memory_candidates]
                )
                for candidate in approved:
                    try:
                        await self.memory_store.write(robot_id=robot_id, candidate=candidate)
                    except Exception as exc:
                        logger.error("Memory write failed", error=str(exc))

        result.elo_response = elo_response

        # ── Step 10: Store Turns ───────────────────────────────────────────────
        try:
            await self.session_manager.add_turn(
                session_id=session_id,
                speaker="child",
                text=user_text,
            )
            await self.session_manager.add_turn(
                session_id=session_id,
                speaker="elo",
                text=elo_response.text,
                emotion=elo_response.emotion.value if elo_response.emotion else None,
                intent=elo_response.intent.value if elo_response.intent else None,
                topics=elo_response.topics,
                vocabulary=elo_response.vocabulary,
                stt_engine=result.transcript.engine if result.transcript else None,
                stt_latency_ms=result.transcript.latency_ms if result.transcript else None,
                llm_latency_ms=locals().get("llm_latency_ms"),
                fallback_used=result.transcript.fallback_used if result.transcript else False,
                safety_action=result.safety_action if result.safety_blocked else None,
            )
        except Exception as exc:
            logger.error("Turn storage failed", error=str(exc))
            # Continue — do not crash the pipeline over a storage failure

        # ── Step 11: TTS ───────────────────────────────────────────────────────
        t_tts = time.monotonic()
        logger.info("[TTS] started")
        try:
            audio_result = await self.tts.synthesize(elo_response.text)
            result.audio_result = audio_result
            metrics().record_latency("tts_latency_ms", audio_result.latency_ms)
            logger.info(f"[TTS] completed audio_bytes={len(audio_result.audio_bytes)}")
        except Exception as exc:
            logger.error("TTS step failed", error=str(exc))
            result.error = f"TTS failed: {exc}"
            result.error_code = "TTS_FAILED"
            result.audio_result = AudioResult(
                audio_bytes=b"",
                error=str(exc),
            )

        result.total_latency_ms = (time.monotonic() - t_total) * 1000
        metrics().record_latency("total_response_latency_ms", result.total_latency_ms)

        logger.info(
            "Pipeline complete",
            total_latency_ms=round(result.total_latency_ms, 1),
            engine=result.transcript.engine if result.transcript else "none",
            emotion=elo_response.emotion.value if elo_response else "none",
            safety_blocked=result.safety_blocked,
        )

        return result
