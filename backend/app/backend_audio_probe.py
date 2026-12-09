#!/usr/bin/env python3
"""Probe ELO's /ws/robot backend and save the returned TTS WAV.

Run this on the LAPTOP that hosts the ELO AI backend. It does not touch the Pi.
It sends one existing PCM16 WAV through the same WebSocket contract used by ELO,
collects the backend's binary response, validates it as a WAV, prints audio stats,
and saves the exact bytes received from the backend.

Example:
  python backend_audio_probe.py input.wav \
      --ws ws://127.0.0.1:8000/ws/robot \
      --token YOUR_TOKEN

Optional local playback:
  python backend_audio_probe.py input.wav --play
"""
from __future__ import annotations

import argparse
import audioop
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import time
import uuid
import wave
from array import array
from pathlib import Path

try:
    from websockets.sync.client import connect
except Exception as exc:  # pragma: no cover
    print("ERROR: websockets>=14 is required: %s" % exc, file=sys.stderr)
    raise SystemExit(2)


def pcm16_stats(frames: bytes) -> tuple[float, float]:
    if not frames:
        return 0.0, 0.0
    samples = array("h")
    samples.frombytes(frames)
    if struct.pack("=h", 1) != struct.pack("<h", 1):
        samples.byteswap()
    peak = max(abs(v) for v in samples) / 32768.0
    rms = math.sqrt(sum((v / 32768.0) ** 2 for v in samples) / len(samples))
    return rms, peak


def pcm16_dbfs(rms: float) -> float:
    return -120.0 if rms <= 1e-12 else 20.0 * math.log10(rms)


def validate_wav(path: Path) -> dict:
    with wave.open(str(path), "rb") as wf:
        rate = wf.getframerate()
        channels = wf.getnchannels()
        width = wf.getsampwidth()
        frames_n = wf.getnframes()
        raw = wf.readframes(frames_n)
    rms, peak = pcm16_stats(raw) if width == 2 else (float("nan"), float("nan"))
    return {
        "bytes": path.stat().st_size,
        "rate": rate,
        "channels": channels,
        "sample_width_bytes": width,
        "frames": frames_n,
        "duration_s": frames_n / rate if rate else 0.0,
        "rms": rms,
        "rms_dbfs": pcm16_dbfs(rms) if width == 2 else float("nan"),
        "peak": peak,
    }


def maybe_play(path: Path) -> None:
    # Best-effort cross-platform local playback.
    commands = []
    if os.name == "nt":
        # PowerShell/.NET playback without an extra dependency.
        ps = (
            "Add-Type -AssemblyName presentationCore; "
            f"$p = New-Object System.Media.SoundPlayer '{path.resolve()}'; "
            "$p.PlaySync();"
        )
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=False)
        return
    for cmd in ("ffplay", "afplay", "aplay"):
        if shutil.which(cmd):
            commands.append(cmd)
            break
    if not commands:
        print("[PLAY] No ffplay/afplay/aplay found; WAV was saved instead.")
        return
    cmd = commands[0]
    if cmd == "ffplay":
        args = [cmd, "-nodisp", "-autoexit", "-loglevel", "warning", str(path)]
    else:
        args = [cmd, str(path)]
    print("[PLAY]", " ".join(args))
    subprocess.run(args, check=False)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("input_wav", type=Path)
    ap.add_argument("--ws", default=os.getenv("BACKEND_WS_URL", "ws://127.0.0.1:8000/ws/robot"))
    ap.add_argument("--token", default=os.getenv("ROBOT_DEVICE_TOKEN", ""))
    ap.add_argument("--robot-id", default="elo-audio-probe")
    ap.add_argument("--timeout", type=float, default=60.0)
    ap.add_argument("--play", action="store_true", help="play the saved backend response locally")
    ap.add_argument("--out", type=Path, default=None, help="output WAV path")
    args = ap.parse_args()

    if not args.input_wav.exists():
        print(f"ERROR: input WAV not found: {args.input_wav}", file=sys.stderr)
        return 2

    try:
        with wave.open(str(args.input_wav), "rb") as wf:
            in_rate = wf.getframerate()
            in_channels = wf.getnchannels()
            in_width = wf.getsampwidth()
            in_frames = wf.getnframes()
            in_pcm = wf.readframes(in_frames)
    except wave.Error as exc:
        print(f"ERROR: input is not a valid WAV: {exc}", file=sys.stderr)
        return 2

    if in_width != 2:
        print(f"ERROR: input must be PCM16; got sample_width={in_width}", file=sys.stderr)
        return 2

    in_rms, in_peak = pcm16_stats(in_pcm)
    print(f"[IN] {args.input_wav}")
    print(f"[IN] rate={in_rate}Hz channels={in_channels} frames={in_frames} "
          f"duration={in_frames / in_rate:.2f}s rms={in_rms:.4f} ({pcm16_dbfs(in_rms):.1f} dBFS) peak={in_peak:.4f}")

    session_id = str(uuid.uuid4())
    request_id = str(uuid.uuid4())
    headers = {"Authorization": f"Bearer {args.token}"} if args.token else None
    response_bytes = bytearray()
    transcript = ""
    response_text = ""
    emotion = "neutral"
    got_response_start = False
    got_response_end = False

    print(f"[WS] connecting {args.ws}")
    kwargs = dict(open_timeout=10, close_timeout=2, ping_interval=20, max_size=8 * 1024 * 1024)
    if headers:
        kwargs["additional_headers"] = headers
    with connect(args.ws, **kwargs) as ws:
        ws.send(json.dumps({
            "type": "hello",
            "protocol": "1.0",
            "robot_id": args.robot_id,
            "session_id": session_id,
            "capabilities": {"audio": True, "face": True, "reports": True},
        }))
        ws.send(json.dumps({
            "type": "audio_start",
            "session_id": session_id,
            "request_id": request_id,
            "encoding": "pcm_s16le",
            "sample_rate": in_rate,
            "channels": in_channels,
        }))
        chunk_bytes = 32 * 1024
        for pos in range(0, len(in_pcm), chunk_bytes):
            ws.send(in_pcm[pos:pos + chunk_bytes])
        print(f"[WS] sent input PCM bytes={len(in_pcm)}")
        ws.send(json.dumps({
            "type": "audio_end",
            "session_id": session_id,
            "request_id": request_id,
        }))

        deadline = time.monotonic() + args.timeout
        while time.monotonic() < deadline:
            message = ws.recv(timeout=max(0.5, deadline - time.monotonic()))
            if isinstance(message, bytes):
                response_bytes.extend(message)
                print(f"[WS] binary audio chunk bytes={len(message)} total={len(response_bytes)}")
                continue
            obj = json.loads(message)
            typ = obj.get("type")
            print(f"[WS] {typ}")
            if typ == "transcript_final":
                transcript = str(obj.get("text") or "")
                print(f"[STT] {transcript!r}")
            elif typ == "response_start":
                got_response_start = True
                response_text = str(obj.get("text") or "")
                emotion = str(obj.get("emotion") or "neutral")
                print(f"[TTS] response_start emotion={emotion} text={response_text!r}")
            elif typ == "response_end":
                got_response_end = True
                break
            elif typ == "error":
                print(f"[WS] ERROR: {obj}", file=sys.stderr)
                return 3

    stamp = time.strftime("%Y%m%d_%H%M%S")
    out = args.out or Path(f"backend_response_{stamp}_{request_id[:8]}.wav")
    out.write_bytes(response_bytes)

    print("\n=== BACKEND AUDIO RESULT ===")
    print(f"response_start received : {got_response_start}")
    print(f"response_end received   : {got_response_end}")
    print(f"binary bytes received   : {len(response_bytes)}")
    print(f"transcript              : {transcript!r}")
    print(f"response text           : {response_text!r}")
    print(f"emotion                 : {emotion}")
    print(f"saved                   : {out.resolve()}")

    if not response_bytes:
        print("RESULT: FAIL — backend sent no binary audio bytes.")
        return 4

    try:
        stats = validate_wav(out)
    except (wave.Error, EOFError) as exc:
        print(f"RESULT: FAIL — bytes were received but are not a valid WAV: {exc}")
        return 5

    print(
        "[OUT] rate={rate}Hz channels={channels} width={sample_width_bytes}B "
        "frames={frames} duration={duration_s:.2f}s rms={rms:.4f} ({rms_dbfs:.1f} dBFS) peak={peak:.4f}".format(**stats)
    )

    # A very small RMS can still be speech, but zero/near-zero proves silence.
    if stats["sample_width_bytes"] != 2:
        print("RESULT: FAIL — backend WAV is not PCM16.")
        return 6
    if stats["frames"] == 0 or stats["duration_s"] <= 0:
        print("RESULT: FAIL — backend WAV contains no audio frames.")
        return 7
    if stats["peak"] < 0.002 or stats["rms"] < 0.0005:
        print("RESULT: FAIL — backend WAV is effectively silent.")
        return 8

    print("RESULT: PASS — backend returned a non-silent PCM16 WAV.")
    if args.play:
        maybe_play(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
