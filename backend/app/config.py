"""
ELO AI Backend — Configuration
Loads all settings from environment variables / .env file.
Validates critical settings at startup.
"""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Server ────────────────────────────────────────────────────────────────
    APP_HOST: str = "0.0.0.0"
    APP_PORT: int = 8000
    DEV_MODE: bool = False

    # ── Authentication ────────────────────────────────────────────────────────
    ROBOT_DEVICE_TOKEN: str = Field(
        default="",
        description="Bearer token for Pi → Backend authentication",
    )

    # ── Groq LLM ──────────────────────────────────────────────────────────────
    GROQ_API_KEY: str = Field(default="", description="Groq API key")
    GROQ_MODEL: str = Field(
        default="qwen/qwen3.8-27b",
        description="Groq model ID — must be available in your account",
    )

    # ── Device ────────────────────────────────────────────────────────────────
    DEVICE: Literal["cuda", "cpu"] = "cuda"
    STT_DEVICE: Literal["cuda", "cpu"] = "cuda"
    TTS_DEVICE: Literal["cuda", "cpu"] = "cuda"

    # ── Moonshine STT ─────────────────────────────────────────────────────────
    STT_PRIMARY: Literal["moonshine"] = "moonshine"
    MOONSHINE_MODEL: str = "UsefulSensors/moonshine-base"

    # ── faster-whisper ────────────────────────────────────────────────────────
    WHISPER_MODEL: str = "small.en"

    # ── Hugging Face ──────────────────────────────────────────────────────────
    HF_TOKEN: str = Field(
        default="",
        description="Optional Hugging Face user access token for authenticated downloads",
    )

    # ── Kokoro TTS ────────────────────────────────────────────────────────────
    KOKORO_VOICE: str = "af_heart"
    KOKORO_LANG_CODE: str = "a"
    KOKORO_MODEL_PATH: str = "models/kokoro/kokoro-v1.0.onnx"
    KOKORO_VOICES_PATH: str = "models/kokoro/voices-v1.0.bin"

    # ── Silero VAD ────────────────────────────────────────────────────────────
    VAD_THRESHOLD: float = Field(default=0.5, ge=0.0, le=1.0)
    VAD_MIN_SPEECH_MS: int = Field(default=250, ge=0)
    VAD_MIN_SILENCE_MS: int = Field(default=100, ge=0)
    VAD_MAX_UTTERANCE_MS: int = Field(default=30000, ge=1000)

    # ── Audio Preprocessing & Input Amplification ─────────────────────────────
    AUDIO_INPUT_GAIN_DB: float = Field(default=12.0, ge=0.0)
    AUDIO_MAX_GAIN_DB: float = Field(default=18.0, ge=0.0)
    AUDIO_LIMITER_CEILING_DB: float = Field(default=-1.0, le=0.0)
    AUDIO_AUTO_GAIN: bool = True
    AUDIO_TARGET_RMS_DBFS: float = -24.0
    AUDIO_AUTO_GAIN_MAX_DB: float = 18.0
    AUDIO_DC_BLOCK: bool = True
    AUDIO_HIGHPASS_ENABLED: bool = False

    # ── Laptop Mode local audio ──────────────────────────────────────────────
    # Devices are opened only after an explicit Dashboard start request.
    LAPTOP_AUDIO_ENABLED: bool = True
    LAPTOP_AUDIO_INPUT_DEVICE: str = ""
    LAPTOP_AUDIO_OUTPUT_DEVICE: str = ""
    LAPTOP_AUDIO_SAMPLE_RATE: int = Field(default=16000, ge=8000, le=48000)
    LAPTOP_AUDIO_MAX_SECONDS: int = Field(default=30, ge=1, le=60)
    LAPTOP_AUDIO_ROBOT_ID: str = "elo-laptop"

    # ── Reports ───────────────────────────────────────────────────────────────
    REPORT_LLM_SUMMARY: bool = False
    REPORT_LLM_MAX_TOKENS: int = 150
    REPORT_VISIBILITY: bool = True

    # ── Database ──────────────────────────────────────────────────────────────
    DATABASE_URL: str = "sqlite+aiosqlite:///./elo_ai.db"

    # ── Logging ───────────────────────────────────────────────────────────────
    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    LOG_JSON: bool = False

    # ── Session / Memory ──────────────────────────────────────────────────────
    SESSION_CONTEXT_TURNS: int = Field(default=10, ge=1, le=50)
    MEMORY_MAX_ITEMS: int = Field(default=5, ge=0, le=20)
    MEMORY_MAX_CHARS: int = Field(default=1500, ge=0)

    # V2 is additive: V1 /ws/robot retains its wire contract.
    V2_ENABLED: bool = True
    V2_FAST_MODEL: str = "llama-3.1-8b-instant"
    V2_REASONING_MODEL: str = ""  # opt in after account validation/evaluation
    V2_STT_MODEL: str = "whisper-large-v3-turbo"
    V2_STT_WINDOW_MS: int = Field(default=2000, ge=500, le=5000)
    V2_STT_OVERLAP_MS: int = Field(default=400, ge=0, le=499)
    V2_AUDIO_QUEUE_FRAMES: int = Field(default=100, ge=10, le=250)
    V2_MAX_TURN_SECONDS: float = Field(default=30, ge=1, le=60)
    V2_MAX_CONNECTIONS: int = Field(default=4, ge=1, le=16)
    V2_MAX_SESSION_TURNS: int = Field(default=1000, ge=1, le=10000)
    V2_PROVIDER_TIMEOUT: float = Field(default=10, gt=0, le=60)
    V2_SEND_TIMEOUT: float = Field(default=2, gt=0, le=10)
    V2_TURN_TIMEOUT: float = Field(default=60, ge=1, le=120)
    V2_IDLE_TIMEOUT: float = Field(default=60, ge=1, le=600)
    V2_MAX_TOKENS: int = Field(default=128, ge=16, le=512)
    V2_MAX_WORDS: int = Field(default=16, ge=4, le=100)
    V2_MAX_CLAUSES: int = Field(default=2, ge=1, le=8)
    V2_MAX_SENTENCES: int = Field(default=2, ge=1, le=5)
    V2_MAX_AUDIO_SECONDS: float = Field(default=6, ge=1, le=20)
    V2_MEMORY_TIMEOUT: float = Field(default=0.05, gt=0, le=0.5)
    V2_TRACE_PATH: str = "logs/v2-traces.jsonl"

    # ── Derived ───────────────────────────────────────────────────────────────
    @property
    def effective_device(self) -> str:
        """Return DEVICE with automatic CPU fallback if CUDA is unavailable."""
        if self.DEVICE == "cuda":
            try:
                import torch  # noqa: PLC0415

                if not torch.cuda.is_available():
                    return "cpu"
            except ImportError:
                return "cpu"
        return self.DEVICE

    @property
    def effective_stt_device(self) -> str:
        if self.STT_DEVICE == "cuda":
            try:
                import torch  # noqa: PLC0415

                if not torch.cuda.is_available():
                    return "cpu"
            except ImportError:
                return "cpu"
        return self.STT_DEVICE

    @property
    def effective_tts_device(self) -> str:
        if self.TTS_DEVICE == "cuda":
            try:
                import torch  # noqa: PLC0415

                if not torch.cuda.is_available():
                    return "cpu"
            except ImportError:
                return "cpu"
        return self.TTS_DEVICE

    @field_validator("ROBOT_DEVICE_TOKEN")
    @classmethod
    def token_must_be_set(cls, v: str) -> str:
        # Allow empty in DEV_MODE — validated later in startup
        return v

    @model_validator(mode="after")
    def validate_production_settings(self) -> "Settings":
        if self.HF_TOKEN:
            os.environ["HF_TOKEN"] = self.HF_TOKEN
            os.environ["HUGGING_FACE_HUB_TOKEN"] = self.HF_TOKEN
        if not self.DEV_MODE:
            if not self.GROQ_API_KEY or self.GROQ_API_KEY.startswith("gsk_your"):
                raise ValueError(
                    "GROQ_API_KEY is not set or is still the placeholder value. "
                    "Please set it in your .env file."
                )
            if not self.ROBOT_DEVICE_TOKEN or self.ROBOT_DEVICE_TOKEN == "change-me-to-a-secure-random-token":
                raise ValueError(
                    "ROBOT_DEVICE_TOKEN is not set or is still the placeholder value. "
                    "Please set it in your .env file."
                )
        return self

    def safety_knowledge_path(self) -> str:
        """Absolute path to the safety knowledge directory."""
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        return os.path.join(base, "knowledge", "safety")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached singleton Settings instance."""
    return Settings()
