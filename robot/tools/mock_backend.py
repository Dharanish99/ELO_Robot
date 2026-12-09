#!/usr/bin/env python3
"""Run the local deterministic protocol-2 backend peer for development tests."""
from __future__ import annotations

import argparse
import time

from elo_voice.mock_backend import MockBackend


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--delay-ms", type=float, default=5.0)
    parser.add_argument("--disconnect-after", choices=("transcript_partial", "emotion", "action", "clause", "pcm_output"))
    args = parser.parse_args()
    backend = MockBackend(args.host, args.port, args.delay_ms / 1000.0, args.disconnect_after).start()
    print(f"mock protocol-2 backend listening at {backend.uri}")
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        backend.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
