#!/usr/bin/env python3
"""Exercise one real Protocol 2 voice turn and optionally play the returned PCM.

Run from the Pi deployment after exporting its .env.  The probe uses the same
``elo_voice.protocol_v2.BackendV2Session`` implementation as the active voice
worker, so it validates authentication, STT, LLM, V2 output framing and the
configured ALSA playback path without exposing the device token.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from elo_hal.config import load_hardware_config
from elo_voice.protocol_v2 import BackendV2Session, INPUT_FRAME_BYTES


def read_input(path: Path) -> bytes:
    with wave.open(str(path), "rb") as wav:
        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (16000, 1, 2):
            raise ValueError("input must be a 16 kHz, mono, PCM16 WAV")
        frames = wav.readframes(wav.getnframes())
    if not frames:
        raise ValueError("input contains no PCM frames")
    # Speech synthesis WAVs do not necessarily end exactly on a 20 ms boundary.
    # Pad only the last partial frame; the V2 wire contract still sees exact
    # 640-byte frames and the tail is silence.
    trailing = len(frames) % INPUT_FRAME_BYTES
    if trailing:
        frames += b"\0" * (INPUT_FRAME_BYTES - trailing)
    return frames


def receive_until(session: BackendV2Session, expected: str, deadline: float) -> dict:
    while time.monotonic() < deadline:
        event = session.receive(timeout_s=min(0.5, max(0.01, deadline - time.monotonic())))
        if event and event.get("type") == expected:
            return event
    raise TimeoutError(f"timed out waiting for {expected}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("input_wav", type=Path)
    parser.add_argument("--ws", default=os.getenv("BACKEND_WS_URL", ""))
    parser.add_argument("--token", default=os.getenv("ROBOT_DEVICE_TOKEN", ""))
    parser.add_argument("--hardware", default="hardware.toml")
    parser.add_argument("--out", type=Path, default=Path("runtime/v2_audio_probe_reply.wav"))
    parser.add_argument("--play", action="store_true", help="write to the configured Pi speaker")
    parser.add_argument("--timeout", type=float, default=45.0)
    args = parser.parse_args()

    if not args.ws or not args.token:
        print("FAIL: BACKEND_WS_URL and ROBOT_DEVICE_TOKEN must be exported", file=sys.stderr)
        return 2
    try:
        source_pcm = read_input(args.input_wav)
    except (OSError, wave.Error, ValueError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 2

    session = BackendV2Session(args.ws, robot_id="elo-v2-audio-probe", timeout_s=5, device_token=args.token)
    output = bytearray()
    transcript = ""
    reply = ""
    terminal: dict | None = None
    try:
        session.connect()
        session.begin_turn(state={"doing": "audio diagnostic", "can": []})
        receive_until(session, "turn_started", time.monotonic() + 5)
        next_frame_at = time.monotonic()
        for offset in range(0, len(source_pcm), INPUT_FRAME_BYTES):
            session.send_audio(source_pcm[offset : offset + INPUT_FRAME_BYTES])
            # The production worker receives one 20 ms capture frame at a time.
            # Preserve that cadence so this probe validates normal backend queue
            # behaviour instead of flooding its deliberately bounded buffer.
            next_frame_at += 0.020
            delay = next_frame_at - time.monotonic()
            if delay > 0:
                time.sleep(delay)
        session.end_input()

        deadline = time.monotonic() + args.timeout
        while time.monotonic() < deadline:
            event = session.receive(timeout_s=min(0.5, max(0.01, deadline - time.monotonic())))
            if not event:
                continue
            kind = event.get("type")
            if kind == "transcript_final":
                transcript = str(event.get("text", ""))
            elif kind == "clause":
                reply = (reply + " " + str(event.get("text", ""))).strip()
            elif kind == "pcm_output":
                output.extend(event["pcm_s16le"])
            elif kind == "turn_done":
                terminal = event
                break
    except Exception as exc:
        print(f"FAIL: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3
    finally:
        session.close()

    if not terminal or terminal.get("status") not in {"ok", "safety_response"}:
        print(f"FAIL: backend terminal event={terminal}", file=sys.stderr)
        return 4
    if not output or len(output) % 4:
        print("FAIL: backend returned no valid 48 kHz stereo PCM", file=sys.stderr)
        return 5

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(args.out), "wb") as wav:
        wav.setnchannels(2)
        wav.setsampwidth(2)
        wav.setframerate(48000)
        wav.writeframes(output)

    duration_s = len(output) / (48000 * 2 * 2)
    print(f"PASS: transcript={transcript!r}")
    print(f"PASS: reply={reply!r}")
    print(f"PASS: output_pcm_bytes={len(output)} duration_s={duration_s:.2f} saved={args.out}")

    if args.play:
        device = load_hardware_config(args.hardware).audio.playback_device
        result = subprocess.run(["aplay", "-D", device, str(args.out)], check=False)
        if result.returncode:
            print(f"FAIL: aplay exited {result.returncode}", file=sys.stderr)
            return 6
        print(f"PASS: ALSA accepted backend reply on {device}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
