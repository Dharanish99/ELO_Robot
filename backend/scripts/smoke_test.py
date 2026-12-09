#!/usr/bin/env python3
"""
ELO AI Backend — End-to-End Smoke Test
Tests the complete pipeline: start server → WebSocket → audio → response.
Requires the backend to be running (or starts it in DEV_MODE).

Usage:
    # Terminal 1: DEV_MODE=true python run.py
    # Terminal 2: python scripts/smoke_test.py

Or with auto-start:
    DEV_MODE=true python scripts/smoke_test.py --auto-start
"""

from __future__ import annotations

import asyncio
import json
import os
import struct
import sys
import time
import uuid
import argparse
import subprocess
from typing import Optional

import numpy as np

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv
load_dotenv()

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

HOST = os.getenv("APP_HOST", "127.0.0.1")
if HOST in ("0.0.0.0", "", "localhost"):
    HOST = "127.0.0.1"
PORT = int(os.getenv("APP_PORT", "8000"))
TOKEN = os.getenv("ROBOT_DEVICE_TOKEN", "test-token-12345")
BASE_URL = f"http://{HOST}:{PORT}"
WS_URL = f"ws://{HOST}:{PORT}/ws/robot"


def make_test_audio(duration_ms: int = 500) -> bytes:
    """Generate fake speech-like audio (PCM S16LE 16kHz mono)."""
    num_samples = int(16000 * duration_ms / 1000)
    rng = np.random.default_rng(42)
    # Mix of tones to simulate speech
    t = np.linspace(0, duration_ms / 1000, num_samples)
    signal = (
        np.sin(2 * np.pi * 300 * t) * 0.3
        + np.sin(2 * np.pi * 800 * t) * 0.2
        + rng.random(num_samples) * 0.05
    )
    return (signal * 32767).astype(np.int16).tobytes()


async def check_health(session) -> bool:
    """Check /health endpoint."""
    try:
        import httpx
        async with httpx.AsyncClient() as client:
            resp = await client.get(f"{BASE_URL}/health", timeout=5.0)
            data = resp.json()
            print(f"  Health: {data.get('status')} | DEV_MODE: {data.get('dev_mode')}")
            components = data.get("components", {})
            for name, ok in components.items():
                symbol = "✓" if ok else "✗"
                print(f"    {symbol} {name}")
            return data.get("status") in ("ok", "degraded")
    except Exception as exc:
        print(f"  ✗ Health check failed: {exc}")
        return False


async def run_websocket_test() -> bool:
    """Run the full WebSocket protocol smoke test."""
    try:
        import websockets

        robot_id = "smoke-test-robot"
        request_id = str(uuid.uuid4())
        session_id = str(uuid.uuid4())

        print(f"\n  Connecting to {WS_URL}...")

        async with websockets.connect(
            WS_URL,
            additional_headers={"Authorization": f"Bearer {TOKEN}"},
        ) as ws:
            print("  ✓ Connected")

            # ── Hello ──────────────────────────────────────────────────────────
            hello = {
                "type": "hello",
                "protocol": "1.0",
                "robot_id": robot_id,
                "session_id": session_id,
                "capabilities": {"audio": True, "face": True, "reports": True},
            }
            await ws.send(json.dumps(hello))
            print("  → Sent hello")

            ack_raw = await asyncio.wait_for(ws.recv(), timeout=10.0)
            ack = json.loads(ack_raw)
            assert ack["type"] == "acknowledge", f"Expected acknowledge, got: {ack}"
            real_session = ack["session_id"]
            print(f"  ← Received acknowledge (session_id={real_session[:8]}...)")

            # ── Audio Start ────────────────────────────────────────────────────
            await ws.send(json.dumps({
                "type": "audio_start",
                "request_id": request_id,
                "session_id": real_session,
                "encoding": "pcm_s16le",
                "sample_rate": 16000,
                "channels": 1,
            }))
            print("  → Sent audio_start")

            # ── Binary Audio ───────────────────────────────────────────────────
            audio_data = make_test_audio(500)
            await ws.send(audio_data)
            print(f"  → Sent {len(audio_data)} bytes of audio")

            # ── Audio End ──────────────────────────────────────────────────────
            await ws.send(json.dumps({
                "type": "audio_end",
                "request_id": request_id,
                "session_id": real_session,
            }))
            print("  → Sent audio_end")

            # ── Collect Responses ──────────────────────────────────────────────
            received_types = []
            audio_bytes_received = 0
            t0 = time.monotonic()

            while True:
                try:
                    msg = await asyncio.wait_for(ws.recv(), timeout=30.0)
                except asyncio.TimeoutError:
                    print("  ✗ Timeout waiting for response")
                    return False

                if isinstance(msg, bytes):
                    audio_bytes_received += len(msg)
                    received_types.append("_binary_audio")
                    print(f"  ← Received {len(msg)} bytes of TTS audio")
                else:
                    parsed = json.loads(msg)
                    msg_type = parsed.get("type", "unknown")
                    received_types.append(msg_type)

                    if msg_type == "transcript_final":
                        text = parsed.get("text", "")
                        engine = parsed.get("engine", "?")
                        print(f"  ← transcript_final: '{text[:60]}...' (engine={engine})")

                    elif msg_type == "response_start":
                        emotion = parsed.get("emotion", "?")
                        intent = parsed.get("intent", "?")
                        text = parsed.get("text", "")
                        print(f"  ← response_start: emotion={emotion} intent={intent}")
                        print(f"       ELO says: '{text[:80]}'")

                    elif msg_type == "response_end":
                        elapsed = (time.monotonic() - t0) * 1000
                        print(f"  ← response_end (total latency: {elapsed:.0f}ms)")
                        break

                    elif msg_type == "error":
                        print(f"  ✗ Error from server: {parsed.get('message', '?')}")
                        return False

            # ── Robot Event ────────────────────────────────────────────────────
            await ws.send(json.dumps({
                "type": "robot_event",
                "event": "obstacle_detected",
                "timestamp": "2026-01-01T00:00:00Z",
                "data": {"distance_cm": 20},
            }))
            print("  → Sent robot_event (obstacle_detected)")

            # ── Unknown Event (must not crash) ─────────────────────────────────
            await ws.send(json.dumps({
                "type": "robot_event",
                "event": "unknown_event_xyz",
                "timestamp": "2026-01-01T00:00:00Z",
                "data": {},
            }))
            print("  → Sent unknown robot_event (expected to be ignored)")

        # Verify we got all required messages
        required = {"transcript_final", "response_start", "_binary_audio", "response_end"}
        missing = required - set(received_types)
        if missing:
            print(f"  ✗ Missing message types: {missing}")
            return False

        print(f"\n  ✓ All required messages received: {sorted(required)}")
        return True

    except Exception as exc:
        print(f"  ✗ WebSocket test failed: {exc}")
        import traceback
        traceback.print_exc()
        return False


async def check_reports() -> bool:
    """Check the reports API."""
    try:
        import httpx
        async with httpx.AsyncClient() as client:
            resp = await client.get(f"{BASE_URL}/api/reports", timeout=5.0)
            assert resp.status_code == 200
            reports = resp.json()
            print(f"  Reports endpoint: OK ({len(reports)} reports)")

            resp2 = await client.get(f"{BASE_URL}/api/session/current", timeout=5.0)
            assert resp2.status_code == 200
            print(f"  Session endpoint: OK")
            return True
    except Exception as exc:
        print(f"  ✗ Reports API failed: {exc}")
        return False


async def main(auto_start: bool = False) -> None:
    print("\n" + "=" * 60)
    print("  ELO AI Backend — End-to-End Smoke Test")
    print("=" * 60)

    server_proc: Optional[subprocess.Popen] = None

    if auto_start:
        print("\nStarting backend in DEV_MODE...")
        env = {
            **os.environ,
            "DEV_MODE": "true",
            "APP_HOST": "127.0.0.1",
            "APP_PORT": str(PORT),
            "ROBOT_DEVICE_TOKEN": TOKEN,
        }
        server_proc = subprocess.Popen(
            [sys.executable, "run.py"],
            env=env,
        )
        # Wait for startup with active polling
        import httpx
        started = False
        for _ in range(60):
            await asyncio.sleep(0.5)
            try:
                async with httpx.AsyncClient() as client:
                    resp = await client.get(f"{BASE_URL}/health", timeout=2.0)
                    if resp.status_code == 200:
                        started = True
                        break
            except Exception:
                pass
        if started:
            print("Backend started and healthy.")
        else:
            print("Backend failed to start within timeout.")

    try:
        print("\n[1/3] Health Check")
        health_ok = await check_health(None)

        print("\n[2/3] WebSocket Protocol")
        ws_ok = await run_websocket_test()

        print("\n[3/3] Reports API")
        reports_ok = await check_reports()

        print("\n" + "=" * 60)
        print("  Smoke Test Results")
        print("=" * 60)
        results = {
            "Health Check": health_ok,
            "WebSocket Protocol": ws_ok,
            "Reports API": reports_ok,
        }
        all_ok = True
        for name, ok in results.items():
            symbol = "✓" if ok else "✗"
            print(f"  {symbol}  {name}")
            if not ok:
                all_ok = False

        if all_ok:
            print("\n✅ All smoke tests passed!")
        else:
            print("\n❌ Some tests failed.")
            sys.exit(1)

    finally:
        if server_proc:
            server_proc.terminate()
            print("Backend stopped.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="ELO AI Backend smoke test")
    parser.add_argument("--auto-start", action="store_true", help="Auto-start the backend")
    args = parser.parse_args()
    asyncio.run(main(auto_start=args.auto_start))
