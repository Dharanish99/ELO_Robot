"""Streaming conditioning, Silero state, and the single PCM output conversion."""

from __future__ import annotations

import copy
import io

import numpy as np
import soundfile as sf

from app.v2.protocol import ProtocolError


class Conditioner:
    def __init__(self, gain_db=12.0, ceiling_db=-1.0, dc_block=True):
        self.gain = 10 ** (gain_db / 20)
        self.ceiling = 10 ** (ceiling_db / 20)
        self.dc_block = dc_block
        self.prev_x = self.prev_y = 0.0

    def process(self, pcm: bytes) -> bytes:
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        if self.dc_block:
            # Continuous one-pole DC blocker: retain state across 20 ms frames.
            for i, value in enumerate(samples):
                y = float(value) - self.prev_x + 0.995 * self.prev_y
                self.prev_x, self.prev_y = float(value), y
                samples[i] = y
        samples = np.clip(samples * self.gain, -self.ceiling, self.ceiling)
        return (samples * 32767).astype("<i2").tobytes()


class StreamingVAD:
    def __init__(self, model=None, threshold=0.5, simulated=False):
        self.model = copy.deepcopy(model) if model is not None else None
        self.threshold = threshold
        self.simulated = simulated
        self.pending = bytearray()
        self.voiced_samples = 0
        if self.model is not None:
            self.model.reset_states()
        elif not simulated:
            raise ProtocolError("VAD_UNAVAILABLE", "Streaming VAD is unavailable")

    def feed(self, pcm: bytes, final=False) -> bool:
        self.pending.extend(pcm)
        voiced = False
        while len(self.pending) >= 1024 or (final and self.pending):
            if len(self.pending) < 1024:
                self.pending.extend(bytes(1024 - len(self.pending)))
            samples = (
                np.frombuffer(bytes(self.pending[:1024]), dtype="<i2").astype(np.float32) / 32768
            )
            del self.pending[:1024]
            if self.simulated:
                probability = float(np.sqrt(np.mean(samples**2)) > 0.005)
            else:
                import torch

                with torch.inference_mode():
                    probability = float(self.model(torch.from_numpy(samples), 16000).item())
            if probability >= self.threshold:
                self.voiced_samples += 512
                voiced = True
        return voiced


def wav_to_pcm(wav: bytes, max_seconds: float, fade_ms=5) -> bytes:
    """Decode a bounded clause; resample 24k mono to 48k stereo S16LE once.

    A short fade at each clause edge removes discontinuities without overlapping
    speech. Client playback must concatenate packets without per-packet fades.
    """
    with sf.SoundFile(io.BytesIO(wav)) as source:
        if source.samplerate != 24000 or source.channels != 1:
            raise ProtocolError("TTS_AUDIO_FORMAT", "Kokoro must produce 24 kHz mono audio")
        if source.frames <= 0 or source.frames > 24000 * 30:
            raise ProtocolError("TTS_AUDIO_LIMIT", "Clause audio is empty or exceeds 30 seconds")
        samples = source.read(frames=min(source.frames, int(max_seconds * 24000)), dtype="float32")
    if not len(samples) or not np.isfinite(samples).all():
        raise ProtocolError("TTS_INVALID_AUDIO", "Invalid synthesized samples")
    # 2x interpolation is bounded and avoids an additional resampling dependency.
    out = np.interp(np.arange(len(samples) * 2) / 2, np.arange(len(samples)), samples)
    n = min(int(fade_ms * 48), len(out) // 2)
    if n:
        ramp = np.linspace(0, 1, n)
        out[:n] *= ramp
        out[-n:] *= ramp[::-1]
    mono = (np.clip(out, -1, 1) * 32767).astype("<i2")
    return np.repeat(mono[:, None], 2, axis=1).tobytes()
