#!/usr/bin/env python3
"""Send one bounded health/input request to an ELO Unix-socket process daemon."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import socket
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from elo_runtime.contracts import make_envelope, validate_envelope


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", required=True, choices=("vision", "brain", "voice"))
    parser.add_argument("--socket", help="default: /run/elo-<role>/<role>.sock")
    parser.add_argument("--operation", default="health")
    parser.add_argument("--payload", default="{}")
    args = parser.parse_args()
    path = args.socket or f"/run/elo-{args.role}/{args.role}.sock"
    payload = json.loads(args.payload)
    kind = "health" if args.operation == "health" else "command"
    body = {} if kind == "health" else {"operation": args.operation, **payload}
    envelope = make_envelope(kind, body, timestamp=time.time())
    raw = json.dumps(envelope, separators=(",", ":"), allow_nan=False).encode("utf-8") + b"\n"
    if len(raw) > 64 * 1024:
        parser.error("IPC request exceeds 64 KiB")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(2.0)
        client.connect(path)
        client.sendall(raw)
        response = client.makefile("rb").readline(64 * 1024 + 1)
    result = validate_envelope(json.loads(response.decode("utf-8")))
    print(json.dumps(result, indent=2, allow_nan=False))
    return 1 if result["type"] == "error" else 0


if __name__ == "__main__":
    raise SystemExit(main())

