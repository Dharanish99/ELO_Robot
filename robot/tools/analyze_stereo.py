#!/usr/bin/env python3
"""Report measured WAV channel levels and relative delay without assigning mic labels."""
from __future__ import annotations

import argparse
import json
import sys
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from elo_voice.gcc_phat import gcc_phat


def analyze(path: str | Path, microphone_spacing_m: float = 0.08) -> dict:
    with wave.open(str(path), "rb") as audio:
        channels = audio.getnchannels()
        width = audio.getsampwidth()
        sample_rate = audio.getframerate()
        frames = audio.readframes(audio.getnframes())
    if channels != 2 or width not in (2, 4) or sample_rate <= 0:
        raise ValueError("input must be a 2-channel PCM16 or PCM32 WAV")
    dtype = "<i2" if width == 2 else "<i4"
    samples = np.frombuffer(frames, dtype=dtype)
    if samples.size < 16 or samples.size % 2:
        raise ValueError("input WAV has too few or incomplete stereo samples")
    stereo = samples.reshape(-1, 2).astype(np.float64)
    scale = float(1 << (8 * width - 1))
    stereo /= scale
    left, right = stereo[:, 0], stereo[:, 1]
    rms = [float(np.sqrt(np.mean(channel * channel))) for channel in (left, right)]
    peaks = [float(np.max(np.abs(channel))) for channel in (left, right)]
    denominator = float(np.linalg.norm(left) * np.linalg.norm(right))
    correlation = float(np.dot(left, right) / denominator) if denominator > 1e-12 else 0.0
    estimate = gcc_phat(left, right, sample_rate, microphone_spacing_m,
                         channel_order_verified=False)
    return {
        "evidence": "measured audio file statistics; channel-to-microphone mapping still requires a known-source test",
        "path": str(Path(path)),
        "sample_rate_hz": sample_rate,
        "sample_width_bits": width * 8,
        "frames": int(stereo.shape[0]),
        "channel_rms": {"channel_0": rms[0], "channel_1": rms[1]},
        "channel_peak": {"channel_0": peaks[0], "channel_1": peaks[1]},
        "normalized_channel_correlation": correlation,
        "gcc_phat_delay_samples": estimate.delay_samples,
        "gcc_phat_delay_seconds": estimate.delay_seconds,
        "bearing_rad": None,
        "channel_order_verified": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wav", help="stereo PCM16/PCM32 WAV captured from both microphones")
    parser.add_argument("--microphone-spacing-m", type=float, default=0.08)
    args = parser.parse_args()
    try:
        report = analyze(args.wav, args.microphone_spacing_m)
    except (OSError, ValueError, wave.Error) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
