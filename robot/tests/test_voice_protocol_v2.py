from __future__ import annotations

import time
import unittest

from elo_voice.mock_backend import MockBackend
from elo_voice.protocol_v2 import (
    INPUT_FRAME_BYTES,
    BackendV2Session,
    ProtocolError,
    backend_state,
)


class BackendProtocolV2Tests(unittest.TestCase):
    @staticmethod
    def _wait_for(session, kind, timeout_s=2.0):
        deadline = time.monotonic() + timeout_s
        received = []
        while time.monotonic() < deadline:
            event = session.receive(timeout_s=0.05)
            if event is None:
                continue
            received.append(event)
            if event.get("type") == kind:
                return event, received
        raise AssertionError(f"did not receive {kind}; got {[item.get('type') for item in received]}")

    @classmethod
    def _complete_input(cls, session):
        started, received = cls._wait_for(session, "turn_started")
        session.send_audio(b"\x01\x00" * 320)
        session.end_input()
        return started, received

    def test_negotiation_streaming_events_output_and_completion(self):
        with MockBackend() as peer:
            session = BackendV2Session(peer.uri, device_token="test-token")
            try:
                hello = session.connect()
                self.assertEqual(hello["type"], "ready")
                self.assertEqual(hello["protocol"], "2.0")
                self.assertEqual(session.session_id, hello["session_id"])
                self.assertEqual(peer.authorization_headers, ["Bearer test-token"])

                turn_id = session.begin_turn(
                    state={"affect": {"valence": 0.2, "arousal": 0.6}, "autonomy": "supervised"}
                )
                started, events = self._complete_input(session)
                self.assertEqual(started["seq"], 0)
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline and not session.turns.completed:
                    event = session.receive(timeout_s=0.05)
                    if event is not None:
                        events.append(event)

                event_types = [event["type"] for event in events]
                self.assertEqual(
                    event_types,
                    [
                        "turn_started",
                        "transcript_partial",
                        "transcript_final",
                        "emotion",
                        "action",
                        "clause",
                        "pcm_output",
                        "pcm_output",
                        "turn_done",
                    ],
                )
                self.assertEqual({event["turn_id"] for event in events}, {turn_id})
                self.assertEqual([event["seq"] for event in events], list(range(len(events))))
                self.assertTrue(all(event["accepted"] for event in events))
                self.assertTrue(
                    all(event["speech_delivered"] for event in events if event["type"] == "pcm_output")
                )
                self.assertEqual(peer.received_audio_bytes, INPUT_FRAME_BYTES)
                self.assertEqual(peer.errors, [])
                self.assertEqual(
                    set(peer.turn_starts[0]["state"]),
                    {"mood", "doing", "can"},
                )
                with self.assertRaises(ProtocolError):
                    session.send_audio(b"\x00" * INPUT_FRAME_BYTES)
            finally:
                session.close()

    def test_turn_start_ack_and_exact_input_frame_are_required(self):
        with MockBackend() as peer:
            session = BackendV2Session(peer.uri, device_token="test-token")
            try:
                session.connect()
                session.begin_turn()
                with self.assertRaises(ProtocolError):
                    session.send_audio(b"\x00" * INPUT_FRAME_BYTES)
                self._wait_for(session, "turn_started")
                with self.assertRaises(ProtocolError):
                    session.send_audio(b"\x00" * (INPUT_FRAME_BYTES - 1))
                with self.assertRaises(ProtocolError):
                    session.send_audio(b"\x00" * (INPUT_FRAME_BYTES + 1))
                session.send_audio(b"\x00" * INPUT_FRAME_BYTES)
                session.end_input()
            finally:
                session.close()

    def _cancel_at_checkpoint(self, checkpoint, delays_s=None):
        with MockBackend(delay_s=0.002, delays_s=delays_s) as peer:
            session = BackendV2Session(peer.uri, device_token="test-token")
            try:
                session.connect()
                turn_id = session.begin_turn()
                self._wait_for(session, "turn_started")
                if checkpoint == "during_input":
                    session.send_audio(b"\x01\x00" * 320)
                else:
                    session.send_audio(b"\x01\x00" * 320)
                    session.end_input()

                if checkpoint in {"after_transcript_partial", "during_llm_delay"}:
                    self._wait_for(session, "transcript_partial")
                    if checkpoint == "during_llm_delay":
                        self.assertIsNone(session.receive(timeout_s=0.02))
                elif checkpoint in {
                    "after_emotion",
                    "after_action",
                    "after_clause",
                    "before_first_pcm",
                    "during_pcm",
                }:
                    target = {
                        "after_emotion": "emotion",
                        "after_action": "action",
                        "after_clause": "clause",
                        "before_first_pcm": "clause",
                        "during_pcm": "clause",
                    }[checkpoint]
                    self._wait_for(session, target)
                    if checkpoint == "during_pcm":
                        self.assertIsNone(session.receive(timeout_s=0.02))
                elif checkpoint == "after_pcm":
                    self._wait_for(session, "pcm_output")

                self.assertTrue(session.cancel_turn(turn_id, reason=f"test_{checkpoint}"))
                delivered_after_cancel = []
                deadline = time.monotonic() + 0.18
                while time.monotonic() < deadline:
                    event = session.receive(timeout_s=0.02)
                    if event is not None and event.get("speech_delivered"):
                        delivered_after_cancel.append(event)
                stale = session.accept_output({
                    "type": "pcm_output",
                    "session_id": session.session_id,
                    "turn_id": turn_id,
                    "epoch": session.epoch or 1,
                    "seq": 1000,
                    "pcm_s16le": b"\x00\x00\x00\x00",
                })
                self.assertEqual(delivered_after_cancel, [], checkpoint)
                self.assertIsNone(stale, checkpoint)
                self.assertTrue(session.turns.cancelled, checkpoint)
                self.assertGreaterEqual(peer.received_cancels, 1, checkpoint)
            finally:
                session.close()

    def test_cancel_checkpoints_never_deliver_stale_speech(self):
        checkpoints = (
            ("during_input", {}),
            ("after_transcript_partial", {}),
            ("during_llm_delay", {"transcript_final": 0.25}),
            ("after_emotion", {"action": 0.25}),
            ("after_action", {"clause": 0.25}),
            ("after_clause", {"pcm_output": 0.25}),
            ("before_first_pcm", {"pcm_output": 0.25}),
            ("during_pcm", {"pcm_output": 0.25}),
            ("after_pcm", {"turn_done": 0.25}),
        )
        for checkpoint, delays in checkpoints:
            with self.subTest(checkpoint=checkpoint):
                self._cancel_at_checkpoint(checkpoint, delays)

    def test_peer_disconnect_and_session_reconnect(self):
        with MockBackend(delay_s=0.002, disconnect_after="emotion") as peer:
            session = BackendV2Session(peer.uri, device_token="test-token")
            try:
                first = session.connect()
                session.begin_turn()
                self._complete_input(session)
                self._wait_for(session, "emotion")
                deadline = time.monotonic() + 1.0
                while session.connected and time.monotonic() < deadline:
                    session.receive(timeout_s=0.05)
                self.assertFalse(session.connected)
                hello = session.reconnect()
                self.assertEqual(hello["type"], "ready")
                self.assertNotEqual(first["session_id"], hello["session_id"])
                self.assertTrue(session.connected)
                self.assertGreaterEqual(peer.connections, 2)
                session.begin_turn()
                self._complete_input(session)
                self._wait_for(session, "transcript_partial")
            finally:
                session.close()

    def test_state_translation_is_strict_and_safe(self):
        state = backend_state({
            "affect": {"valence": 0.4, "arousal": 0.7},
            "autonomy": "supervised",
            "following": False,
            "can": ["look:left", "approach", "nod"],
            "unexpected": "not sent",
        })
        self.assertEqual(state["mood"], "valence +0.40, arousal 0.70")
        self.assertEqual(state["doing"], "autonomy supervised")
        self.assertEqual(state["can"], ["look:left", "nod"])
        self.assertNotIn("unexpected", state)


if __name__ == "__main__":
    unittest.main()
