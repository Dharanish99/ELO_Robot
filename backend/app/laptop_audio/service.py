"""Laptop-owned push-to-talk service used by the Dashboard's Laptop Mode.

Audio remains on the laptop that runs the backend.  The service deliberately
does not open any input or output device until Dashboard requests a turn.
"""

from __future__ import annotations

import asyncio
import io
import threading
import time
from dataclasses import dataclass
from typing import Any

import numpy as np
import soundfile as sf

from app.audio.models import AudioSegment
from app.core.logging_setup import get_logger

logger = get_logger(__name__)


class LaptopAudioError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class LaptopAudioDevices:
    input_ready: bool
    output_ready: bool
    error: str = ""


class LaptopAudioService:
    """Own exactly one local push-to-talk turn at a time.

    The capture callback only appends bounded PCM bytes.  STT, AI and TTS run
    after the recording has stopped, keeping PortAudio's real-time callback
    free of inference or network work.
    """

    def __init__(self, settings, pipeline, session_manager, report_generator):
        self.settings = settings
        self.pipeline = pipeline
        self.session_manager = session_manager
        self.report_generator = report_generator
        self._lock = threading.RLock()
        self._input_stream = None
        self._process_task: asyncio.Task | None = None
        self._capture = bytearray()
        self._capture_overflow = False
        self._generation = 0
        self._session_id: str | None = None
        self._status = "IDLE"
        self._muted = False
        self._last_error = ""
        self._last_user_text = ""
        self._last_reply = ""
        self._last_activity = time.time()

    @property
    def _input_device(self):
        return self.settings.LAPTOP_AUDIO_INPUT_DEVICE or None

    @property
    def _output_device(self):
        return self.settings.LAPTOP_AUDIO_OUTPUT_DEVICE or None

    def _sounddevice(self):
        try:
            import sounddevice as sd
        except ImportError as exc:
            raise LaptopAudioError(
                "LAPTOP_AUDIO_UNAVAILABLE",
                "Laptop audio support is not installed in the backend environment.",
            ) from exc
        return sd

    def _devices(self) -> LaptopAudioDevices:
        if not self.settings.LAPTOP_AUDIO_ENABLED:
            return LaptopAudioDevices(False, False, "Laptop Mode is disabled on this backend.")
        try:
            sd = self._sounddevice()
            sd.query_devices(self._input_device, "input")
            sd.query_devices(self._output_device, "output")
            return LaptopAudioDevices(True, True)
        except Exception as exc:
            return LaptopAudioDevices(False, False, str(exc)[:240])

    def snapshot(self) -> dict[str, Any]:
        devices = self._devices()
        with self._lock:
            return {
                "mode": "laptop",
                "status": self._status,
                "active": self._session_id is not None,
                "session_id": self._session_id,
                "recording": self._status == "RECORDING",
                "processing": self._status == "THINKING",
                "speaking": self._status == "SPEAKING",
                "muted": self._muted,
                "capture_ready": devices.input_ready,
                "playback_ready": devices.output_ready,
                "input_device": self.settings.LAPTOP_AUDIO_INPUT_DEVICE or "system-default",
                "output_device": self.settings.LAPTOP_AUDIO_OUTPUT_DEVICE or "system-default",
                "last_error": self._last_error or devices.error,
                "last_user_text": self._last_user_text,
                "last_reply": self._last_reply,
                "timestamp": self._last_activity,
            }

    async def start_session(self) -> dict[str, Any]:
        with self._lock:
            if self._session_id:
                return self.snapshot()
        if not self.settings.LAPTOP_AUDIO_ENABLED:
            raise LaptopAudioError("LAPTOP_AUDIO_DISABLED", "Laptop Mode is disabled on this backend.")
        session_id = await self.session_manager.create_session(
            self.settings.LAPTOP_AUDIO_ROBOT_ID, self.settings.REPORT_VISIBILITY
        )
        with self._lock:
            if self._session_id is None:
                self._session_id = session_id
                self._status = "IDLE"
                self._last_error = ""
                self._last_user_text = ""
                self._last_reply = ""
                self._last_activity = time.time()
                return self.snapshot()
        # A concurrent start won the race. Close the unused durable session.
        await self.session_manager.end_session(session_id)
        return self.snapshot()

    def _stop_input_locked(self) -> None:
        stream, self._input_stream = self._input_stream, None
        if stream is not None:
            try:
                stream.stop()
            finally:
                stream.close()

    def _capture_callback(self, indata, frames, time_info, status) -> None:
        del frames, time_info
        if status:
            logger.warning("laptop_audio_capture_status", status=str(status))
        payload = bytes(indata)
        limit = self.settings.LAPTOP_AUDIO_MAX_SECONDS * self.settings.LAPTOP_AUDIO_SAMPLE_RATE * 2
        with self._lock:
            available = limit - len(self._capture)
            if available <= 0:
                self._capture_overflow = True
                return
            self._capture.extend(payload[:available])
            if len(payload) > available:
                self._capture_overflow = True

    async def start_recording(self) -> dict[str, Any]:
        with self._lock:
            if self._muted:
                raise LaptopAudioError("MICROPHONE_MUTED", "Laptop microphone is muted.")
            if self._status == "RECORDING":
                raise LaptopAudioError("ALREADY_RECORDING", "Laptop recording is already active.")
            if self._status in {"THINKING", "SPEAKING"}:
                raise LaptopAudioError("TURN_BUSY", "Wait for ELO to finish the current reply.")
        if self._session_id is None:
            await self.start_session()
        devices = self._devices()
        if not devices.input_ready:
            raise LaptopAudioError("LAPTOP_MICROPHONE_UNAVAILABLE", devices.error or "No laptop microphone is available.")
        try:
            sd = self._sounddevice()
            stream = sd.RawInputStream(
                samplerate=self.settings.LAPTOP_AUDIO_SAMPLE_RATE,
                channels=1,
                dtype="int16",
                device=self._input_device,
                callback=self._capture_callback,
            )
            stream.start()
        except Exception as exc:
            raise LaptopAudioError("LAPTOP_MICROPHONE_UNAVAILABLE", str(exc)) from exc
        with self._lock:
            self._generation += 1
            self._capture.clear()
            self._capture_overflow = False
            self._last_error = ""
            self._input_stream = stream
            self._status = "RECORDING"
            self._last_activity = time.time()
        return self.snapshot()

    async def stop_recording(self) -> dict[str, Any]:
        with self._lock:
            if self._status != "RECORDING":
                raise LaptopAudioError("NOT_RECORDING", "Laptop recording is not active.")
            self._stop_input_locked()
            pcm = bytes(self._capture)
            overflowed = self._capture_overflow
            generation = self._generation
            session_id = self._session_id
            self._status = "THINKING"
            self._last_activity = time.time()
        if not pcm:
            self._fail(generation, "EMPTY_AUDIO")
            raise LaptopAudioError("EMPTY_AUDIO", "No microphone audio was captured.")
        if overflowed:
            self._fail(generation, "AUDIO_LIMIT")
            raise LaptopAudioError("AUDIO_LIMIT", "Recording reached the maximum duration.")
        self._process_task = asyncio.create_task(self._process_turn(generation, session_id, pcm))
        return self.snapshot()

    def _fail(self, generation: int, code: str) -> None:
        with self._lock:
            if generation != self._generation:
                return
            self._status = "IDLE"
            self._last_error = code
            self._last_activity = time.time()

    def _play_wav(self, audio_bytes: bytes) -> None:
        sd = self._sounddevice()
        with sf.SoundFile(io.BytesIO(audio_bytes)) as source:
            samples = source.read(dtype="float32", always_2d=True)
            sample_rate = source.samplerate
        if not len(samples):
            raise LaptopAudioError("TTS_EMPTY", "ELO created an empty audio reply.")
        sd.play(samples, sample_rate, device=self._output_device, blocking=True)

    async def _process_turn(self, generation: int, session_id: str | None, pcm: bytes) -> None:
        if not session_id:
            self._fail(generation, "SESSION_UNAVAILABLE")
            return
        try:
            result = await self.pipeline.process(
                AudioSegment(pcm, sample_rate=self.settings.LAPTOP_AUDIO_SAMPLE_RATE, channels=1),
                session_id=session_id,
                robot_id=self.settings.LAPTOP_AUDIO_ROBOT_ID,
            )
            # The legacy pipeline can attach a recoverable provider warning and
            # still return a safe fallback response with valid speech audio.
            if not result.has_response or not result.audio_result:
                self._fail(generation, result.error_code or "TURN_FAILED")
                return
            with self._lock:
                if generation != self._generation:
                    return
                self._last_user_text = result.transcript.text if result.transcript else ""
                self._last_reply = result.elo_response.text if result.elo_response else ""
                self._status = "SPEAKING"
                self._last_activity = time.time()
            await asyncio.to_thread(self._play_wav, result.audio_result.audio_bytes)
            with self._lock:
                if generation == self._generation:
                    self._status = "IDLE"
                    self._last_activity = time.time()
        except LaptopAudioError as exc:
            self._fail(generation, exc.code)
        except Exception as exc:
            logger.exception("laptop_audio_turn_failed", error=str(exc))
            self._fail(generation, "LAPTOP_PLAYBACK_FAILED")

    async def set_muted(self, enabled: bool) -> dict[str, Any]:
        with self._lock:
            self._muted = bool(enabled)
        if enabled:
            await self.cancel()
        return self.snapshot()

    async def cancel(self) -> dict[str, Any]:
        with self._lock:
            self._generation += 1
            self._stop_input_locked()
            self._capture.clear()
            self._status = "IDLE"
            self._last_activity = time.time()
        try:
            self._sounddevice().stop()
        except Exception:
            pass
        return self.snapshot()

    async def end_session(self) -> dict[str, Any]:
        await self.cancel()
        with self._lock:
            session_id, self._session_id = self._session_id, None
        if session_id:
            try:
                await self.session_manager.end_session(session_id)
                await self.report_generator.generate(session_id)
            except Exception as exc:
                logger.warning("laptop_audio_session_finalize_failed", error=str(exc))
        return self.snapshot()

    async def close(self) -> None:
        await self.end_session()
