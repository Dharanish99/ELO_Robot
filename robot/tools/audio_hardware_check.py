#!/usr/bin/env python3
"""Safely verify ELO's physical microphone and speaker from the Pi.

The program reads the existing ``hardware.toml`` audio profile; it does not
change ALSA defaults, GPIO, or ELO settings.  It records a short physical
microphone WAV, reports per-channel signal levels, creates a stereo test tone,
and sends that tone to the configured ELO speaker using ``aplay``.

Run it while the ELO Core is stopped, because Core owns the same capture and
playback devices during normal operation.
"""
from __future__ import annotations

import argparse
import math
import shutil
import subprocess
import sys
import time
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from elo_hal.config import load_hardware_config


def dbfs(level: float) -> float:
    return -120.0 if level <= 1e-12 else 20.0 * math.log10(level)


def analyse_wav(path: Path) -> tuple[dict, list[dict]]:
    """Return validated WAV metadata and normalized level statistics per channel."""
    with wave.open(str(path), "rb") as wav:
        metadata = {
            "rate_hz": wav.getframerate(),
            "channels": wav.getnchannels(),
            "sample_width_bytes": wav.getsampwidth(),
            "frames": wav.getnframes(),
        }
        raw = wav.readframes(metadata["frames"])
    if metadata["channels"] < 1 or metadata["sample_width_bytes"] not in (2, 4):
        raise ValueError("recorded WAV is not PCM16 or PCM32 audio")
    dtype = "<i2" if metadata["sample_width_bytes"] == 2 else "<i4"
    samples = np.frombuffer(raw, dtype=dtype)
    if samples.size == 0 or samples.size % metadata["channels"]:
        raise ValueError("recorded WAV has no complete PCM frames")
    full_scale = float(2 ** (metadata["sample_width_bytes"] * 8 - 1))
    shaped = samples.reshape(-1, metadata["channels"]).astype(np.float64) / full_scale
    channels = []
    for index in range(metadata["channels"]):
        stream = shaped[:, index]
        rms = float(np.sqrt(np.mean(stream * stream)))
        peak = float(np.max(np.abs(stream)))
        channels.append(
            {
                "channel": index + 1,
                "rms": rms,
                "rms_dbfs": dbfs(rms),
                "peak": peak,
                "peak_dbfs": dbfs(peak),
            }
        )
    metadata["duration_s"] = metadata["frames"] / metadata["rate_hz"]
    metadata["bytes"] = path.stat().st_size
    return metadata, channels


def make_stereo_tone(path: Path, seconds: float, rate_hz: int = 48000) -> None:
    """Create a left/right sweep without needing a network or a TTS provider."""
    samples = max(1, int(seconds * rate_hz))
    t = np.arange(samples, dtype=np.float64) / rate_hz
    # First half: left 660 Hz; second half: right 880 Hz; final 100 ms is quiet.
    left = np.where(t < seconds / 2, 0.22 * np.sin(2 * np.pi * 660 * t), 0.0)
    right = np.where(t >= seconds / 2, 0.22 * np.sin(2 * np.pi * 880 * t), 0.0)
    fade_samples = min(int(rate_hz * 0.02), samples // 2)
    if fade_samples:
        ramp = np.linspace(0.0, 1.0, fade_samples)
        left[:fade_samples] *= ramp
        right[:fade_samples] *= ramp
        left[-fade_samples:] *= ramp[::-1]
        right[-fade_samples:] *= ramp[::-1]
    pcm = np.column_stack((left, right))
    pcm16 = (np.clip(pcm, -1, 1) * 32767).astype("<i2").tobytes()
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(2)
        wav.setsampwidth(2)
        wav.setframerate(rate_hz)
        wav.writeframes(pcm16)


def run_checked(command: list[str], description: str) -> None:
    print(f"[ELO AUDIO CHECK] {description}")
    completed = subprocess.run(command, check=False)
    if completed.returncode:
        raise RuntimeError(f"{description} failed with exit code {completed.returncode}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=5, help="microphone recording duration (default: 5)")
    parser.add_argument("--tone-seconds", type=float, default=2.0, help="speaker tone duration (default: 2)")
    parser.add_argument("--hardware", default="hardware.toml")
    parser.add_argument("--output-dir", type=Path, default=Path("runtime/audio_hardware_check"))
    parser.add_argument("--min-rms-dbfs", type=float, default=-55.0,
                        help="speech-level pass threshold per microphone channel (default: -55 dBFS)")
    parser.add_argument("--play-recording", action="store_true",
                        help="also play the recorded microphone WAV through ELO's speaker")
    args = parser.parse_args()

    if not 1 <= args.seconds <= 30:
        parser.error("--seconds must be between 1 and 30")
    if not 0.5 <= args.tone_seconds <= 10.0:
        parser.error("--tone-seconds must be between 0.5 and 10")
    for executable in ("arecord", "aplay"):
        if not shutil.which(executable):
            print(f"FAIL: {executable} is not installed on this Pi", file=sys.stderr)
            return 2

    config = load_hardware_config(args.hardware)
    audio = config.audio
    output_dir = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    capture_wav = output_dir / "microphone_capture.wav"
    tone_wav = output_dir / "speaker_left_right_tone.wav"

    print("ELO audio hardware check")
    print(f"  Capture : {audio.capture_device} ({audio.capture_physical_rate_hz} Hz, "
          f"{audio.capture_physical_channels} ch, {audio.capture_physical_format})")
    print(f"  Playback: {audio.playback_device} ({audio.playback_rate_hz} Hz, "
          f"{audio.playback_channels} ch, {audio.playback_format})")
    print(f"  Output  : {output_dir.resolve()}")
    print("Speak normally near ELO's microphone for the whole recording window.")
    time.sleep(1.0)

    try:
        run_checked(
            [
                "arecord", "-q", "-D", audio.capture_device,
                "-f", audio.capture_physical_format,
                "-c", str(audio.capture_physical_channels),
                "-r", str(audio.capture_physical_rate_hz),
                "-d", str(args.seconds), "-t", "wav", str(capture_wav),
            ],
            f"recording microphone for {args.seconds} seconds",
        )
        metadata, channels = analyse_wav(capture_wav)
        print("[MIC] WAV verified: " + ", ".join(f"{k}={v}" for k, v in metadata.items()))
        active_channels = 0
        for result in channels:
            active = result["rms_dbfs"] >= args.min_rms_dbfs
            active_channels += int(active)
            marker = "PASS" if active else "LOW/SILENT"
            print(f"[MIC] channel {result['channel']}: {marker}; "
                  f"rms={result['rms_dbfs']:.1f} dBFS peak={result['peak_dbfs']:.1f} dBFS")
        if not active_channels:
            print("[MIC] FAIL: no channel reached the speech-level threshold. "
                  "Check microphone power/connection, ALSA capture controls, then repeat while speaking close to ELO.")
            mic_ok = False
        else:
            print(f"[MIC] PASS: {active_channels}/{len(channels)} channel(s) received a usable signal.")
            mic_ok = True

        make_stereo_tone(tone_wav, args.tone_seconds, audio.playback_rate_hz)
        run_checked(["aplay", "-q", "-D", audio.playback_device, str(tone_wav)],
                    "playing left/right speaker test tone")
        print("[SPEAKER] PASS: ALSA accepted the test tone. You should have heard 660 Hz then 880 Hz.")
        if args.play_recording:
            run_checked(["aplay", "-q", "-D", audio.playback_device, str(capture_wav)],
                        "playing recorded microphone WAV")
            print("[SPEAKER] recorded microphone playback completed.")
    except (OSError, ValueError, RuntimeError, wave.Error) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        print("Tip: stop the ELO Core before this direct ALSA test, then start it again afterwards.", file=sys.stderr)
        return 3

    print("RESULT: " + ("PASS" if mic_ok else "SPEAKER PASS / MICROPHONE NEEDS ATTENTION"))
    return 0 if mic_ok else 4


if __name__ == "__main__":
    raise SystemExit(main())
