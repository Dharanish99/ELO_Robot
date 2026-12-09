"""Windowed incremental recognition; never accumulates a full long utterance."""

from __future__ import annotations

import asyncio
import re

from app.v2.audio import Conditioner, StreamingVAD
from app.v2.protocol import ProtocolError


def merge_overlap(previous: str, current: str) -> str:
    left, right = previous.split(), current.split()
    normalized = lambda words: [re.sub(r"\W", "", word).lower() for word in words]
    # Only compare the short overlap tail. A match is heuristic, not forced alignment.
    for count in range(min(12, len(left), len(right)), 0, -1):
        if normalized(left[-count:]) == normalized(right[:count]):
            return " ".join(left + right[count:])
    return " ".join(left + right)


async def recognize(session, turn):
    services, settings = session.services, session.services.settings
    conditioner = Conditioner(
        min(settings.AUDIO_INPUT_GAIN_DB, settings.AUDIO_MAX_GAIN_DB),
        settings.AUDIO_LIMITER_CEILING_DB,
        settings.AUDIO_DC_BLOCK,
    )
    vad = await services.vad_worker.run(
        StreamingVAD, services.vad_model, settings.VAD_THRESHOLD, settings.DEV_MODE
    )
    window = bytearray()
    window_size = settings.V2_STT_WINDOW_MS * 32
    overlap = settings.V2_STT_OVERLAP_MS * 32
    new_bytes = 0
    voiced = False
    text = ""
    last_result = None

    async def transcribe(final=False):
        nonlocal text, last_result
        try:
            async with asyncio.timeout(settings.V2_PROVIDER_TIMEOUT):
                result = await services.providers.transcribe(bytes(window))
        except TimeoutError as exc:
            raise ProtocolError("STT_TIMEOUT", "Speech recognition timed out") from exc
        if result.error:
            raise ProtocolError("STT_FAILED", "Speech recognition failed")
        if result.text.strip():
            text = merge_overlap(text, result.text.strip()) if text else result.text.strip()
            if len(text) > 2000:
                raise ProtocolError("TRANSCRIPT_LIMIT", "Transcript exceeds 2000 characters")
            last_result = result
            if not final:
                await session.emit(
                    turn,
                    "transcript_partial",
                    text=text,
                    engine=result.engine,
                    fallback_used=result.fallback_used,
                    provisional=True,
                )
                turn.trace.mark("stt_partial")

    while True:
        pcm = await turn.audio.get()
        if pcm is None:
            voiced = await services.vad_worker.run(vad.feed, b"", True) or voiced
            if new_bytes and voiced and vad.voiced_samples >= settings.VAD_MIN_SPEECH_MS * 16:
                await transcribe(final=True)
            break
        conditioned = conditioner.process(pcm)
        voiced = await services.vad_worker.run(vad.feed, conditioned) or voiced
        window.extend(conditioned)
        new_bytes += len(conditioned)
        if len(window) >= window_size:
            if voiced and vad.voiced_samples >= settings.VAD_MIN_SPEECH_MS * 16:
                await transcribe()
            window = bytearray(window[-overlap:]) if overlap else bytearray()
            new_bytes = 0
            voiced = False
    if not text or last_result is None:
        raise ProtocolError("NO_SPEECH", "No speech recognized")
    turn.trace.mark("stt_final")
    await session.emit(
        turn,
        "transcript_final",
        text=text,
        engine=last_result.engine,
        fallback_used=last_result.fallback_used,
        confidence=last_result.confidence,
    )
    return text
