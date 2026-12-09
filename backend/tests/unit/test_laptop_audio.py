from __future__ import annotations

import asyncio
import io
from types import SimpleNamespace
import wave

import numpy as np
import pytest

from app.audio.models import AudioResult, TranscriptionResult
from app.laptop_audio.service import LaptopAudioService


def wav_bytes() -> bytes:
    samples = (np.zeros((480, 1), dtype="<i2")).tobytes()
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(24000)
        wav.writeframes(samples)
    return buffer.getvalue()


class FakeInputStream:
    def __init__(self, callback):
        self.callback = callback
        self.started = False
        self.closed = False

    def start(self):
        self.started = True

    def stop(self):
        return None

    def close(self):
        self.closed = True


class FakeSoundDevice:
    def __init__(self):
        self.input_stream = None
        self.played = []
        self.stopped = False

    def query_devices(self, device, kind):
        return {"name": f"fake-{kind}"}

    def RawInputStream(self, **kwargs):
        self.input_stream = FakeInputStream(kwargs["callback"])
        return self.input_stream

    def play(self, samples, sample_rate, device=None, blocking=True):
        self.played.append((len(samples), sample_rate, device, blocking))

    def stop(self):
        self.stopped = True


class FakeSettings:
    LAPTOP_AUDIO_ENABLED = True
    LAPTOP_AUDIO_INPUT_DEVICE = ""
    LAPTOP_AUDIO_OUTPUT_DEVICE = ""
    LAPTOP_AUDIO_SAMPLE_RATE = 16000
    LAPTOP_AUDIO_MAX_SECONDS = 30
    LAPTOP_AUDIO_ROBOT_ID = "elo-laptop"
    REPORT_VISIBILITY = False


class FakeSessions:
    def __init__(self):
        self.ended = []

    async def create_session(self, robot_id, report_visible):
        assert (robot_id, report_visible) == ("elo-laptop", False)
        return "session-1"

    async def end_session(self, session_id):
        self.ended.append(session_id)


class FakeReports:
    async def generate(self, session_id):
        return None


class FakePipeline:
    async def process(self, audio, session_id, robot_id):
        assert audio.sample_rate == 16000
        assert audio.channels == 1
        assert session_id == "session-1"
        assert robot_id == "elo-laptop"
        return SimpleNamespace(
            has_response=True,
            error=None,
            error_code=None,
            transcript=TranscriptionResult(text="hello", engine="fake"),
            elo_response=SimpleNamespace(text="hello from ELO"),
            audio_result=AudioResult(audio_bytes=wav_bytes()),
        )


@pytest.mark.asyncio
async def test_laptop_audio_records_processes_and_plays_without_real_devices():
    sounddevice = FakeSoundDevice()
    service = LaptopAudioService(FakeSettings(), FakePipeline(), FakeSessions(), FakeReports())
    service._sounddevice = lambda: sounddevice  # type: ignore[method-assign]

    await service.start_session()
    recording = await service.start_recording()
    assert recording["status"] == "RECORDING"
    sounddevice.input_stream.callback(b"\x01\x00" * 320, 320, None, None)

    thinking = await service.stop_recording()
    assert thinking["status"] == "THINKING"
    await service._process_task

    state = service.snapshot()
    assert state["status"] == "IDLE"
    assert state["last_user_text"] == "hello"
    assert state["last_reply"] == "hello from ELO"
    assert sounddevice.played == [(480, 24000, None, True)]


@pytest.mark.asyncio
async def test_laptop_audio_mute_cancels_active_capture():
    sounddevice = FakeSoundDevice()
    service = LaptopAudioService(FakeSettings(), FakePipeline(), FakeSessions(), FakeReports())
    service._sounddevice = lambda: sounddevice  # type: ignore[method-assign]

    await service.start_recording()
    state = await service.set_muted(True)
    assert state["muted"] is True
    assert state["status"] == "IDLE"
    assert sounddevice.input_stream.closed is True
    with pytest.raises(Exception):
        await service.start_recording()
