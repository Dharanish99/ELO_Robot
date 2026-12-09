"""Real WebSocket protocol client; can stream microphone-format WAV fixtures.

Examples (token comes from the environment, never a command-line argument):
  python scripts/v2_simulator.py --turns 50 --output docs/simulated-benchmark.json
  python scripts/v2_simulator.py --wav sample.wav --realtime
  python scripts/v2_simulator.py --cancel-after-ms 100 --reconnect
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
import wave
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
from websockets.asyncio.client import connect

from app.v2.protocol import decode_pcm
from app.v2.telemetry import summarize


class PiSimulator:
    def __init__(self, url, token):
        self.url, self.token = url, token
        self.websocket = None
        self.session_id = None
        self.simulated = None

    async def connect(self):
        self.websocket = await connect(
            self.url,
            additional_headers={"Authorization": f"Bearer {self.token}"},
            max_size=65536,
            max_queue=16,
        )
        await self.websocket.send(
            json.dumps(dict(type="hello", protocol="2.0", robot_id="elo-simulator"))
        )
        ready = json.loads(await asyncio.wait_for(self.websocket.recv(), 5))
        if ready["type"] != "ready":
            raise RuntimeError(f"Handshake failed: {ready.get('code', ready['type'])}")
        self.session_id, self.simulated = ready["session_id"], ready["simulated"]

    async def close(self):
        if self.websocket:
            await self.websocket.close()

    async def turn(self, pcm, realtime=False, cancel_after_ms=None):
        turn_id = str(uuid4())
        start = time.perf_counter()
        stages = {"turn_start": 0.0}
        events, audio_bytes, seq = [], 0, 0

        async def send(kind, **fields):
            await self.websocket.send(
                json.dumps(dict(type=kind, session_id=self.session_id, turn_id=turn_id, **fields))
            )

        async def transmit():
            for offset in range(0, len(pcm), 640):
                await self.websocket.send(pcm[offset : offset + 640].ljust(640, b"\0"))
                # A small yield keeps an accelerated simulator from overflowing the bounded receiver.
                await asyncio.sleep(0.02 if realtime else 0.003)
            stages["endpoint"] = (time.perf_counter() - start) * 1000
            await send("turn_end")
            if cancel_after_ms is not None:
                await asyncio.sleep(cancel_after_ms / 1000)
                stages["cancel_requested"] = (time.perf_counter() - start) * 1000
                await send("cancel", reason="simulated_barge_in")

        await send("turn_start", state={"can": ["nod"]})
        sender = asyncio.create_task(transmit())
        try:
            async with asyncio.timeout(90):
                while True:
                    payload = await self.websocket.recv()
                    elapsed = (time.perf_counter() - start) * 1000
                    event = (
                        decode_pcm(payload) if isinstance(payload, bytes) else json.loads(payload)
                    )
                    if event.get("type") == "error":
                        raise RuntimeError(f"Protocol error: {event['code']}")
                    if (
                        event.get("turn_id") != turn_id
                        or event.get("session_id") != self.session_id
                    ):
                        raise AssertionError("Stale session/turn packet")
                    if event["seq"] != seq:
                        raise AssertionError("Out-of-order packet")
                    seq += 1
                    kind = event.get("type", "pcm")
                    if kind == "pcm":
                        audio_bytes += len(event["pcm"])
                        stages.setdefault(
                            "pcm_tx", elapsed
                        )  # client receipt; label described in output
                    elif kind == "emotion":
                        stages.setdefault("emotion", elapsed)
                    elif kind == "clause":
                        stages.setdefault("clause1", elapsed)
                    elif kind == "transcript_final":
                        stages.setdefault("stt_final", elapsed)
                    events.append(kind)
                    if kind in {"turn_done", "cancelled"}:
                        stages["cancel_complete" if kind == "cancelled" else "turn_done"] = elapsed
                        return dict(
                            turn_id=turn_id,
                            session_id=self.session_id,
                            simulated=self.simulated,
                            status="cancelled" if kind == "cancelled" else event["status"],
                            code=event.get("code"),
                            stages_ms=stages,
                            audio_bytes=audio_bytes,
                            events=events,
                        )
        finally:
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)


def fixture_audio(path=None):
    if path:
        with wave.open(str(path), "rb") as source:
            if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (
                1,
                2,
                16000,
            ):
                raise ValueError("Input fixture must be 16 kHz mono PCM16 WAV")
            if source.getnframes() > 16000 * 60:
                raise ValueError("Fixture exceeds 60 seconds")
            return source.readframes(source.getnframes())
    # Synthetic waveform exercises transport, not recognition accuracy.
    return (np.sin(np.arange(8000) * 2 * np.pi * 220 / 16000) * 6000).astype("<i2").tobytes()


async def run(args):
    token = os.environ.get("ROBOT_DEVICE_TOKEN", "")
    if not token:
        raise ValueError("Set ROBOT_DEVICE_TOKEN in the environment")
    simulator = PiSimulator(args.url, token)
    records = []
    await simulator.connect()
    try:
        if not simulator.simulated and not args.wav:
            raise ValueError("Supply --wav containing real speech for live-provider testing")
        pcm = fixture_audio(args.wav)
        for index in range(args.turns):
            records.append(await simulator.turn(pcm, args.realtime, args.cancel_after_ms))
            if args.reconnect and index + 1 < args.turns:
                old_id = simulator.session_id
                await simulator.close()
                await simulator.connect()
                assert simulator.session_id != old_id
    finally:
        await simulator.close()
    report = {
        "summary": summarize(records),
        "measurement": "client endpoint to first PCM receipt; no DAC timing",
        "input": "WAV speech fixture" if args.wav else "synthetic tone",
        "records": records,
    }
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="ws://127.0.0.1:8000/ws/robot/v2")
    parser.add_argument("--turns", type=int, default=1)
    parser.add_argument("--wav", type=Path)
    parser.add_argument("--realtime", action="store_true")
    parser.add_argument("--cancel-after-ms", type=float)
    parser.add_argument("--reconnect", action="store_true")
    parser.add_argument("--output", type=Path)
    asyncio.run(run(parser.parse_args()))
