"""
ELO AI Backend — FastAPI Application
Lifespan manages all model loading, database init, and singleton wiring.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from fastapi import FastAPI

from app.core.logging_setup import configure_logging, get_logger

if TYPE_CHECKING:
    from app.ai.client import GroqClient
    from app.audio.vad import SileroVAD
    from app.core.pipeline import AudioPipeline
    from app.sessions.events import RobotEventHandler
    from app.sessions.manager import SessionManager
    from app.sessions.reports import ReportGenerator
    from app.stt.fallback import FallbackSTT
    from app.tts.base import TTSEngine

logger = get_logger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# Singletons (populated during lifespan startup)
# ─────────────────────────────────────────────────────────────────────────────

_vad: "SileroVAD | None" = None
_stt: "FallbackSTT | None" = None
_tts: "TTSEngine | None" = None
_llm: "GroqClient | None" = None
_pipeline: "AudioPipeline | None" = None
_session_manager: "SessionManager | None" = None
_report_generator: "ReportGenerator | None" = None
_event_handler: "RobotEventHandler | None" = None


def get_vad() -> "SileroVAD":
    assert _vad is not None, "VAD not initialized"
    return _vad


def get_stt() -> "FallbackSTT":
    assert _stt is not None, "STT not initialized"
    return _stt


def get_tts() -> "TTSEngine":
    assert _tts is not None, "TTS not initialized"
    return _tts


def get_llm_client() -> "GroqClient":
    assert _llm is not None, "LLM client not initialized"
    return _llm


def get_pipeline() -> "AudioPipeline":
    assert _pipeline is not None, "Pipeline not initialized"
    return _pipeline


def get_session_manager() -> "SessionManager":
    assert _session_manager is not None, "Session manager not initialized"
    return _session_manager


def get_report_generator() -> "ReportGenerator":
    assert _report_generator is not None, "Report generator not initialized"
    return _report_generator


def get_event_handler() -> "RobotEventHandler":
    assert _event_handler is not None, "Event handler not initialized"
    return _event_handler


# ─────────────────────────────────────────────────────────────────────────────
# Lifespan
# ─────────────────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Startup: initialize all models and services in dependency order.
    Shutdown: release resources.
    """
    global _vad, _stt, _tts, _llm, _pipeline, _session_manager, _report_generator, _event_handler

    from app.config import get_settings  # noqa: PLC0415
    settings = get_settings()

    configure_logging(log_level=settings.LOG_LEVEL, json_logs=settings.LOG_JSON)

    logger.info("=" * 60)
    logger.info("ELO AI Backend starting up")
    if settings.DEV_MODE:
        logger.warning("[!] DEV_MODE ACTIVE -- fake adapters in use. NOT for production.")
    logger.info(f"Groq model: {settings.GROQ_MODEL}")
    logger.info(f"STT: {settings.MOONSHINE_MODEL} (primary) / {settings.WHISPER_MODEL} (fallback)")
    logger.info(f"TTS: Kokoro voice={settings.KOKORO_VOICE}")
    logger.info(f"Device: {settings.effective_device}")
    logger.info("=" * 60)

    # ── Database ──────────────────────────────────────────────────────────────
    from app.core.database import init_database  # noqa: PLC0415
    await init_database(settings.DATABASE_URL)

    # ── Safety Knowledge ──────────────────────────────────────────────────────
    from app.safety.engine import InputSafetyEngine, OutputSafetyEngine  # noqa: PLC0415
    from app.safety.matcher import SafetyMatcher  # noqa: PLC0415
    from app.safety.responses import SafetyResponses  # noqa: PLC0415
    from app.safety.rules import SafetyRuleEvaluator  # noqa: PLC0415

    safety_path = settings.safety_knowledge_path()
    matcher = SafetyMatcher(safety_path)
    matcher.load()

    evaluator = SafetyRuleEvaluator(safety_path)
    evaluator.load()

    responses = SafetyResponses(safety_path)
    responses.load()

    input_safety = InputSafetyEngine(matcher, evaluator, responses)
    output_safety = OutputSafetyEngine(matcher, responses)

    # ── VAD ───────────────────────────────────────────────────────────────────
    if settings.DEV_MODE:
        from app.audio.dev_fake import FakeVAD  # noqa: PLC0415
        vad = FakeVAD(
            threshold=settings.VAD_THRESHOLD,
            min_speech_ms=settings.VAD_MIN_SPEECH_MS,
            min_silence_ms=settings.VAD_MIN_SILENCE_MS,
            max_utterance_ms=settings.VAD_MAX_UTTERANCE_MS,
        )
    else:
        from app.audio.vad import SileroVAD  # noqa: PLC0415
        vad = SileroVAD(
            threshold=settings.VAD_THRESHOLD,
            min_speech_ms=settings.VAD_MIN_SPEECH_MS,
            min_silence_ms=settings.VAD_MIN_SILENCE_MS,
            max_utterance_ms=settings.VAD_MAX_UTTERANCE_MS,
        )
        vad.load()
    _vad = vad

    # ── STT ───────────────────────────────────────────────────────────────────
    from app.stt.fallback import FallbackSTT  # noqa: PLC0415

    if settings.DEV_MODE:
        from app.stt.dev_fake import FakeSTT  # noqa: PLC0415

        class _FakeFallback:
            primary = FakeSTT()
            fallback = FakeSTT("Fake fallback transcript")
            is_available = True
            async def transcribe(self, audio, vad_result=None):
                return await self.primary.transcribe(audio)

        _stt = _FakeFallback()  # type: ignore
    else:
        from app.stt.moonshine import MoonshineSTT  # noqa: PLC0415
        from app.stt.whisper import WhisperSTT  # noqa: PLC0415

        primary_stt = MoonshineSTT(
            model_id=settings.MOONSHINE_MODEL,
            device=settings.effective_stt_device,
        )
        fallback_stt = WhisperSTT(
            model_size=settings.WHISPER_MODEL,
            device=settings.effective_stt_device,
            compute_type="int8" if settings.V2_ENABLED else None,
        )

        primary_load_ok = False
        try:
            primary_stt.load()
            primary_load_ok = True
        except Exception as exc:
            logger.error("Moonshine STT failed to load, will use Whisper only", error=str(exc))

        try:
            fallback_stt.load()
        except Exception as exc:
            logger.error("Whisper STT failed to load", error=str(exc))
            if not primary_load_ok:
                raise RuntimeError("Both STT engines failed to load. Cannot start.") from exc

        _stt = FallbackSTT(primary=primary_stt, fallback=fallback_stt)

    # ── TTS ───────────────────────────────────────────────────────────────────
    if settings.DEV_MODE:
        from app.tts.dev_fake import FakeTTS  # noqa: PLC0415
        _tts = FakeTTS()
    else:
        from app.tts.kokoro import KokoroTTS  # noqa: PLC0415
        tts = KokoroTTS(
            voice=settings.KOKORO_VOICE,
            lang_code=settings.KOKORO_LANG_CODE,
            device=settings.effective_tts_device,
            model_path=settings.KOKORO_MODEL_PATH,
            voices_path=settings.KOKORO_VOICES_PATH,
        )
        try:
            tts.load()
        except Exception as exc:
            raise RuntimeError(f"Kokoro TTS failed to load: {exc}") from exc
        _tts = tts

    # ── LLM (Groq) ────────────────────────────────────────────────────────────
    if settings.DEV_MODE:
        from app.ai.dev_fake import FakeGroqClient  # noqa: PLC0415
        _llm = FakeGroqClient()  # type: ignore
    else:
        from app.ai.client import GroqClient  # noqa: PLC0415
        groq_client = GroqClient(
            api_key=settings.GROQ_API_KEY,
            model=settings.GROQ_MODEL,
        )
        # !! Startup validation — fail loud if model not available !!
        await groq_client.validate_model()
        _llm = groq_client

    # ── Memory ────────────────────────────────────────────────────────────────
    from app.memory.policy import MemoryGate  # noqa: PLC0415
    from app.memory.retrieval import MemoryRetrieval  # noqa: PLC0415
    from app.memory.store import MemoryStore  # noqa: PLC0415

    memory_store = MemoryStore()
    memory_retrieval = MemoryRetrieval()
    memory_gate = MemoryGate()

    # ── Session Manager ───────────────────────────────────────────────────────
    from app.sessions.manager import SessionManager  # noqa: PLC0415
    _session_manager = SessionManager()

    # ── Report Generator ──────────────────────────────────────────────────────
    from app.sessions.reports import ReportGenerator  # noqa: PLC0415
    _report_generator = ReportGenerator(
        llm_summary_enabled=settings.REPORT_LLM_SUMMARY,
        llm_client=_llm if settings.REPORT_LLM_SUMMARY else None,
    )

    # ── Robot State & Event Handler ───────────────────────────────────────────
    from app.core.state import RobotState  # noqa: PLC0415
    from app.sessions.events import RobotEventHandler  # noqa: PLC0415
    robot_state = RobotState()
    _event_handler = RobotEventHandler(robot_state)

    # ── Core Pipeline ─────────────────────────────────────────────────────────
    from app.v2.workers import NativeAdapter
    _stt = NativeAdapter(_stt, "elo-stt")
    _tts = NativeAdapter(_tts, "elo-tts")
    from app.core.pipeline import AudioPipeline  # noqa: PLC0415
    _pipeline = AudioPipeline(
        vad=_vad,
        stt=_stt,
        llm=_llm,
        tts=_tts,
        input_safety=input_safety,
        output_safety=output_safety,
        memory_store=memory_store,
        memory_retrieval=memory_retrieval,
        memory_gate=memory_gate,
        session_manager=_session_manager,
        context_turns=settings.SESSION_CONTEXT_TURNS,
        max_memory_items=settings.MEMORY_MAX_ITEMS,
        max_memory_chars=settings.MEMORY_MAX_CHARS,
    )

    # Laptop Mode owns Windows audio only after an explicit Dashboard action.
    # It shares the established AI pipeline and never opens a device at startup.
    from app.laptop_audio.service import LaptopAudioService  # noqa: PLC0415
    laptop_audio = LaptopAudioService(settings, _pipeline, _session_manager, _report_generator)
    app.state.laptop_audio = laptop_audio

    app.state.session_manager = _session_manager
    app.state.event_handler = _event_handler
    app.state.robot_state = robot_state

    from app.v2.service import Services
    v2 = Services(settings, _pipeline, _report_generator) if settings.V2_ENABLED else None
    if v2:
        app.state.v2 = v2
        try:
            await v2.start()
        except BaseException:
            await v2.close()
            _stt.close()
            _tts.close()
            from app.core.database import close_database
            await close_database()
            raise

    logger.info("ELO AI Backend ready [OK]")

    yield

    # ── Shutdown ──────────────────────────────────────────────────────────────
    logger.info("ELO AI Backend shutting down...")
    await laptop_audio.close()
    if v2:
        await v2.close()
    _stt.close()
    _tts.close()
    from app.core.database import close_database  # noqa: PLC0415
    await close_database()
    logger.info("Shutdown complete.")


# ─────────────────────────────────────────────────────────────────────────────
# App Factory
# ─────────────────────────────────────────────────────────────────────────────

from .routers.robot_events import router as robot_events_router  # noqa: E402


def create_app() -> FastAPI:
    from app.api.health import router as health_router  # noqa: PLC0415
    from app.api.laptop_audio import router as laptop_audio_router
    from app.api.reports import router as reports_router  # noqa: PLC0415
    from app.api.websocket import router as ws_router  # noqa: PLC0415
    from app.api.websocket_v2 import router as ws_v2_router

    app = FastAPI(
        title="ELO AI Backend",
        description="Cognitive layer for the ELO companion robot",
        version="2.0.0",
        lifespan=lifespan,
    )

    from fastapi.middleware.cors import CORSMiddleware  # noqa: PLC0415
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health_router)
    app.include_router(reports_router)
    app.include_router(ws_router)
    app.include_router(ws_v2_router)
    app.include_router(laptop_audio_router)
    app.include_router(robot_events_router)

    return app


app = create_app()

