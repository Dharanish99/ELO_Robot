"""
ELO AI Backend — Kokoro TTS
Local TTS supporting both Kokoro ONNX (self-contained, Python 3.10+)
and official kokoro PyTorch library (KPipeline).
Output: WAV bytes at 24000 Hz (Kokoro sample rate).
"""

from __future__ import annotations

import asyncio
import io
import os
import time
from typing import Literal, Optional

import numpy as np
import soundfile as sf

from app.audio.models import AudioResult
from app.core.logging_setup import get_logger
from app.core.metrics import metrics

logger = get_logger(__name__)

# Kokoro outputs at 24000 Hz — this is the actual model output rate
KOKORO_SAMPLE_RATE = 24000


class KokoroTTS:
    """
    Kokoro TTS adapter supporting both kokoro-onnx and official kokoro library (KPipeline).
    Produces WAV audio at 24000 Hz sample rate.
    """

    def __init__(
        self,
        voice: str = "af_heart",
        lang_code: str = "a",
        device: str = "cpu",
        model_path: str = "models/kokoro/kokoro-v1.0.onnx",
        voices_path: str = "models/kokoro/voices-v1.0.bin",
    ) -> None:
        self.default_voice = voice
        self.lang_code = lang_code
        self.device = device
        self.model_path = model_path
        self.voices_path = voices_path
        self._pipeline = None
        self._onnx_kokoro = None
        self._engine: Literal["onnx", "pipeline"] | None = None
        self._loaded = False
        self._load_error: Optional[str] = None

    def load(self) -> None:
        """Load the Kokoro TTS engine (prefers ONNX if model files exist, falls back to KPipeline)."""
        if self._loaded:
            return

        logger.info(
            "Loading Kokoro TTS",
            voice=self.default_voice,
            lang_code=self.lang_code,
            device=self.device,
            model_path=self.model_path,
        )

        # 1. Try ONNX runtime if kokoro_onnx is available and model files exist
        if os.path.exists(self.model_path) and os.path.exists(self.voices_path):
            try:
                import kokoro_onnx  # noqa: PLC0415

                self._onnx_kokoro = kokoro_onnx.Kokoro(
                    model_path=self.model_path,
                    voices_path=self.voices_path,
                )
                self._engine = "onnx"
                self._loaded = True
                logger.info("Kokoro ONNX TTS loaded successfully", model=self.model_path)
                return
            except Exception as onnx_exc:
                logger.warning(
                    "Kokoro ONNX initialization failed, trying PyTorch KPipeline",
                    error=str(onnx_exc),
                )

        # 2. Fall back to official PyTorch kokoro KPipeline
        try:
            from kokoro import KPipeline  # noqa: PLC0415

            self._pipeline = KPipeline(lang_code=self.lang_code)
            self._engine = "pipeline"
            self._loaded = True
            logger.info("Kokoro PyTorch KPipeline loaded successfully")
            return

        except ImportError as exc:
            msg = (
                "Kokoro TTS engine not available. Please install kokoro-onnx or kokoro soundfile.\n"
                f"ONNX model missing at '{self.model_path}' or voices missing at '{self.voices_path}'."
            )
            self._load_error = msg
            logger.error("Kokoro import failed", error=str(exc))
            raise RuntimeError(msg) from exc

        except Exception as exc:
            self._load_error = str(exc)
            logger.error("Kokoro initialization failed", error=str(exc))
            raise RuntimeError(f"Kokoro initialization failed: {exc}") from exc

    @property
    def is_available(self) -> bool:
        return self._loaded and (self._onnx_kokoro is not None or self._pipeline is not None)

    async def synthesize(
        self,
        text: str,
        voice: Optional[str] = None,
    ) -> AudioResult:
        """
        Synthesize text to WAV audio bytes using Kokoro (ONNX or PyTorch).
        Sample rate: 24000 Hz (Kokoro model output).
        """
        if not self.is_available:
            return AudioResult(
                audio_bytes=b"",
                sample_rate=KOKORO_SAMPLE_RATE,
                format="wav",
                error=self._load_error or "Kokoro TTS not loaded",
            )

        if not text or not text.strip():
            return AudioResult(
                audio_bytes=b"",
                sample_rate=KOKORO_SAMPLE_RATE,
                format="wav",
                error="Empty text provided to TTS",
            )

        t0 = time.monotonic()
        effective_voice = voice or self.default_voice

        try:
            # ── ONNX Execution ────────────────────────────────────────────────
            if self._engine == "onnx" and self._onnx_kokoro is not None:
                # Map lang_code to onnx language identifier
                lang = "en-gb" if (self.lang_code == "b" or effective_voice.startswith("b")) else "en-us"
                samples, sample_rate = await asyncio.to_thread(
                    self._onnx_kokoro.create,
                    text,
                    voice=effective_voice,
                    speed=1.0,
                    lang=lang,
                )

                if samples is None or len(samples) == 0:
                    return AudioResult(
                        audio_bytes=b"",
                        sample_rate=KOKORO_SAMPLE_RATE,
                        format="wav",
                        error="Kokoro ONNX produced no audio samples",
                    )

                wav_buffer = io.BytesIO()
                sf.write(
                    wav_buffer,
                    samples,
                    sample_rate or KOKORO_SAMPLE_RATE,
                    format="WAV",
                    subtype="PCM_16",
                )
                wav_bytes = wav_buffer.getvalue()

            # ── PyTorch KPipeline Execution ───────────────────────────────────
            else:
                all_chunks = []
                generator = self._pipeline(text, voice=effective_voice)

                for _gs, _ps, audio_chunk in generator:
                    if audio_chunk is not None and len(audio_chunk) > 0:
                        chunk_arr = np.array(audio_chunk, dtype=np.float32)
                        all_chunks.append(chunk_arr)

                if not all_chunks:
                    return AudioResult(
                        audio_bytes=b"",
                        sample_rate=KOKORO_SAMPLE_RATE,
                        format="wav",
                        error="Kokoro produced no audio chunks",
                    )

                full_audio = np.concatenate(all_chunks, axis=0)
                wav_buffer = io.BytesIO()
                sf.write(
                    wav_buffer,
                    full_audio,
                    KOKORO_SAMPLE_RATE,
                    format="WAV",
                    subtype="PCM_16",
                )
                wav_bytes = wav_buffer.getvalue()

            latency_ms = (time.monotonic() - t0) * 1000
            metrics().record_latency("tts_latency_ms", latency_ms)
            metrics().increment("tts_calls")

            logger.debug(
                "Kokoro TTS synthesis complete",
                voice=effective_voice,
                engine=self._engine,
                text_length=len(text),
                audio_bytes=len(wav_bytes),
                latency_ms=round(latency_ms, 1),
            )

            return AudioResult(
                audio_bytes=wav_bytes,
                sample_rate=KOKORO_SAMPLE_RATE,
                format="wav",
                latency_ms=latency_ms,
            )

        except Exception as exc:
            latency_ms = (time.monotonic() - t0) * 1000
            logger.error("Kokoro TTS synthesis error", error=str(exc))
            metrics().increment("tts_errors")
            return AudioResult(
                audio_bytes=b"",
                sample_rate=KOKORO_SAMPLE_RATE,
                format="wav",
                latency_ms=latency_ms,
                error=str(exc),
            )
