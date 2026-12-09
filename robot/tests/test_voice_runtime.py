from __future__ import annotations

import tempfile
import unittest
import uuid
from pathlib import Path

from elo_voice.audio import PCM16RingBuffer
from elo_voice.gcc_phat import gcc_phat
from elo_voice.protocol import PCMChunk, VoiceTurnRegistry
from elo_voice.reflex import ReflexSelector


class VoiceRuntimeTests(unittest.TestCase):
    def test_ring_buffer_is_bounded_frame_aligned_and_keeps_newest_audio(self):
        ring = PCM16RingBuffer(8, channels=1)
        ring.write(bytes(range(8)))
        ring.write(bytes(range(8, 12)))
        self.assertEqual(ring.read(8), bytes(range(4, 12)))
        state = ring.snapshot()
        self.assertEqual(state["dropped_bytes"], 4)
        self.assertEqual(state["buffered_bytes"], 0)

    def test_pcm_chunk_round_trip_and_length_validation(self):
        chunk = PCMChunk(str(uuid.uuid4()), 5, 123456789, b"\x01\x00\x02\x00")
        decoded = PCMChunk.decode(chunk.encode())
        self.assertEqual(decoded, chunk)
        with self.assertRaises(ValueError):
            PCMChunk.decode(chunk.encode()[:-1])

    def test_turn_registry_rejects_out_of_order_and_cancelled_data(self):
        registry = VoiceTurnRegistry()
        turn_id = registry.begin("00000000-0000-0000-0000-000000000123")
        self.assertTrue(registry.accept(turn_id, 2))
        self.assertFalse(registry.accept(turn_id, 1))
        self.assertTrue(registry.cancel(turn_id))
        self.assertFalse(registry.accept(turn_id, 3))

    def test_doa_withholds_bearing_until_channel_order_is_verified(self):
        import numpy as np
        signal = np.zeros(512)
        signal[128] = 1.0
        delayed = np.zeros(512)
        delayed[130] = 1.0
        unverified = gcc_phat(signal, delayed, 16000, 0.08, channel_order_verified=False)
        verified = gcc_phat(signal, delayed, 16000, 0.08, channel_order_verified=True)
        self.assertIsNone(unverified.bearing_rad)
        self.assertIsNotNone(verified.bearing_rad)
        self.assertEqual(unverified.delay_samples, verified.delay_samples)

    def test_reflex_selector_does_not_invent_missing_clips(self):
        with tempfile.TemporaryDirectory() as temporary:
            selector = ReflexSelector(Path(temporary))
            self.assertIsNone(selector.select("thinking"))


if __name__ == "__main__":
    unittest.main()
