"""Network-owned Protocol 2 session.

Audio capture and local cancellation never block on this thread. Input stays
bounded until the backend has acknowledged turn_start, then is sent as exact
20 ms frames.
"""
from __future__ import annotations

import queue
import threading
import time

from .protocol_v2 import BackendV2Session


class NetworkLink:
    def __init__(self, uri, token="", session_factory=BackendV2Session):
        self.session = session_factory(uri, timeout_s=1.0, device_token=token)
        self.commands = queue.Queue(32)
        self.input = queue.Queue(100)
        self.events = queue.Queue(8)
        self.stop = threading.Event()
        self.connected = False
        self.error = ""
        self.generation = 0
        self._end_generation = None
        self.thread = threading.Thread(target=self._run, name="elo-voice-network", daemon=True)

    def command(self, kind, generation, **fields):
        try:
            self.commands.put_nowait({"type": kind, "generation": generation, **fields})
            return True
        except queue.Full:
            return False

    def send_audio(self, generation, pcm):
        try:
            self.input.put_nowait((generation, bytes(pcm)))
            return True
        except queue.Full:
            return False

    def _emit(self, event):
        try:
            self.events.put_nowait({"generation": self.generation, **event})
        except queue.Full:
            # Partial delivery cannot be treated as a healthy speech stream.
            self.session.close()
            self.connected = False
            self.error = "backend_event_overflow"

    def _discard_input(self):
        while True:
            try:
                self.input.get_nowait()
            except queue.Empty:
                return

    def _flush_input(self):
        if not self.session.input_ready:
            return
        while True:
            try:
                generation, pcm = self.input.get_nowait()
            except queue.Empty:
                break
            if generation != self.generation:
                continue
            self.session.send_audio(pcm)
        if self._end_generation == self.generation and self.session.input_ready:
            self.session.end_input()
            self._end_generation = None

    def _handle_commands(self):
        for _ in range(32):
            try:
                command = self.commands.get_nowait()
            except queue.Empty:
                return
            kind = command["type"]
            generation = command["generation"]
            if kind == "cancel":
                self.generation = generation
                self._end_generation = None
                self._discard_input()
                if self.session.connected:
                    self.session.cancel_turn(reason="local_interrupt")
            elif kind == "start":
                self.generation = generation
                self._end_generation = None
                if self.session.connected:
                    self.session.begin_turn(16000, 1, state=command.get("state", {}))
                else:
                    self.error = "backend_offline_at_turn_start"
                    self._emit({"type": "disconnected"})
            elif kind == "end" and generation == self.generation:
                # Wait for turn_started and drain every locally queued capture
                # frame before ending input.
                self._end_generation = generation

    def _receive_one(self, timeout_s):
        if not self.session.connected or self.events.qsize() >= 6:
            return
        event = self.session.receive(timeout_s=timeout_s)
        if event is not None:
            self._emit(event)

    def _run(self):
        retry_at = 0.0
        backoff = 0.5
        while not self.stop.is_set():
            now = time.monotonic()
            if not self.session.connected and now >= retry_at:
                try:
                    self.session.connect()
                    self.connected = True
                    self.error = ""
                    backoff = 0.5
                except Exception as exc:
                    self.connected = False
                    self.error = str(exc)
                    retry_at = now + backoff
                    backoff = min(15, backoff * 2)
            try:
                self._handle_commands()
                if self.session.connected:
                    # Receive turn_started before forwarding capture frames.
                    self._receive_one(0.005)
                    self._flush_input()
                    self._receive_one(0.0)
                    if time.monotonic() - self.session.last_activity >= 30.0:
                        self.session.ping()
                else:
                    # Never replay microphone samples recorded during an outage.
                    self._discard_input()
                    self._end_generation = None
                if not self.session.connected:
                    if self.connected:
                        self._emit({"type": "disconnected"})
                    self.connected = False
                    retry_at = time.monotonic() + 0.5
            except Exception as exc:
                self.error = str(exc)
                self.connected = False
                self._end_generation = None
                self._discard_input()
                self._emit({"type": "disconnected"})
                self.session.close()
                retry_at = time.monotonic() + 0.5
            self.stop.wait(0.005)
        self.session.close()

    def start(self):
        self.thread.start()

    def close(self):
        self.stop.set()
        self.session.close()
        if self.thread.is_alive():
            self.thread.join(1.5)
