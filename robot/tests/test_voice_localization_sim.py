from __future__ import annotations

import unittest

import numpy as np

from elo_voice.ego_gate import EgoSpeechGate
from elo_voice.gcc_phat import delay_and_sum, gcc_phat


def _delay(signal: np.ndarray, samples: int) -> np.ndarray:
    result = np.zeros_like(signal)
    if samples > 0:
        result[samples:] = signal[:-samples]
    elif samples < 0:
        result[:samples] = signal[-samples:]
    else:
        result[:] = signal
    return result


class VoiceLocalizationSimulationTests(unittest.TestCase):
    def test_synthetic_left_right_center_sign_and_known_delay(self):
        rng = np.random.default_rng(23)
        source = rng.normal(size=2048)
        sample_rate, spacing = 16000, 0.08
        delay = 3
        cases = (
            ("left", _delay(source, delay), source, 1),
            ("right", source, _delay(source, delay), -1),
            ("center", source, source.copy(), 0),
        )
        for name, left, right, sign in cases:
            with self.subTest(source=name):
                estimate = gcc_phat(left, right, sample_rate, spacing,
                                    channel_order_verified=True)
                if sign:
                    self.assertEqual(np.sign(estimate.delay_samples), sign)
                    self.assertAlmostEqual(abs(estimate.delay_samples), delay, delta=0.25)
                    self.assertEqual(np.sign(estimate.bearing_rad), sign)
                else:
                    self.assertAlmostEqual(estimate.delay_samples, 0.0, delta=0.1)
                    self.assertAlmostEqual(estimate.bearing_rad, 0.0, delta=0.01)
                self.assertGreater(estimate.confidence, 0.5)

    def test_delay_and_sum_aligns_channels_using_gcc_sign_convention(self):
        rng = np.random.default_rng(91)
        source = rng.normal(size=1024)
        left, right = _delay(source, 4), source
        estimate = gcc_phat(left, right, 16000, 0.08, channel_order_verified=True)
        combined = delay_and_sum(left, right, estimate.delay_samples)
        correlation = float(np.dot(left, combined) /
                            (np.linalg.norm(left) * np.linalg.norm(combined)))
        self.assertEqual(estimate.delay_samples, 4.0)
        self.assertGreater(correlation, 0.98)

    def test_ego_gate_suppresses_correlated_on_axis_playback_only(self):
        rng = np.random.default_rng(101)
        reference = rng.normal(size=512)
        microphone_echo = 0.8 * reference + 0.02 * rng.normal(size=512)
        gate = EgoSpeechGate(speaker_direction_rad=0.0, beamwidth_rad=0.3,
                             correlation_threshold=0.72)
        on_axis = gate.evaluate(microphone_echo, reference, 0.02, 0.95)
        off_axis = gate.evaluate(microphone_echo, reference, 0.8, 0.95)
        unrelated = gate.evaluate(rng.normal(size=512), reference, 0.02, 0.95)
        self.assertTrue(on_axis.suppress)
        self.assertFalse(off_axis.suppress)
        self.assertFalse(unrelated.suppress)
        self.assertFalse(gate.evaluate(microphone_echo, reference, None, 0.0).suppress)


if __name__ == "__main__":
    unittest.main()
