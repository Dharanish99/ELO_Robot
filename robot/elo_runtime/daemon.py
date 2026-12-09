from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import signal
import socket
import sys
import time
import uuid

from .contracts import MAX_MESSAGE_BYTES, make_envelope, validate_envelope
from .workers import WorkerState


def serve(role: str, socket_path: str, stop_event=None) -> int:
    if not hasattr(socket, "AF_UNIX"):
        raise RuntimeError("Unix-domain sockets are required for the Pi process daemon")
    path = Path(socket_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if not path.is_socket():
            raise RuntimeError(f"refusing to replace non-socket path: {path}")
        path.unlink()
    stopped = stop_event
    if stopped is None:
        import threading
        stopped = threading.Event()
        signal.signal(signal.SIGTERM, lambda *_: stopped.set())
        signal.signal(signal.SIGINT, lambda *_: stopped.set())
    state = WorkerState(role)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    os.chmod(path, 0o660)
    server.listen(8)
    server.settimeout(0.25)
    try:
        while not stopped.is_set():
            try:
                connection, _ = server.accept()
            except TimeoutError:
                continue
            with connection:
                connection.settimeout(1.0)
                reader = connection.makefile("rb")
                try:
                    raw = reader.readline(MAX_MESSAGE_BYTES + 1)
                    if not raw:
                        continue
                    if len(raw) > MAX_MESSAGE_BYTES or not raw.endswith(b"\n"):
                        response = make_envelope("error", {"error": "IPC frame exceeds limit or is truncated"},
                                                 timestamp=time.time())
                    else:
                        try:
                            request = validate_envelope(json.loads(raw.decode("utf-8")))
                            message_type = request["type"]
                            if message_type == "health":
                                operation, payload = "health", {}
                            elif message_type == "command":
                                operation = str(request["payload"].get("operation", ""))
                                payload = {key: value for key, value in request["payload"].items()
                                           if key != "operation"}
                            else:
                                raise ValueError("unsupported IPC message type")
                            result = state.handle(operation, payload, request["timestamp"])
                            response = make_envelope("health" if operation == "health" else "result",
                                                     result, timestamp=time.time(),
                                                     message_id=request["message_id"])
                        except Exception as exc:
                            response = make_envelope("error", {"error": str(exc)[:512]},
                                                     timestamp=time.time())
                    connection.sendall(json.dumps(response, separators=(",", ":"), allow_nan=False).encode("utf-8") + b"\n")
                finally:
                    reader.close()
    finally:
        server.close()
        try:
            path.unlink()
        except FileNotFoundError:
            pass
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Run one offline-safe ELO process role over a Unix socket")
    parser.add_argument("--role", required=True, choices=("vision", "brain", "voice"))
    parser.add_argument("--socket", required=True)
    args = parser.parse_args()
    return serve(args.role, args.socket)


if __name__ == "__main__":
    raise SystemExit(main())

