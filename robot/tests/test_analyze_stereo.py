from __future__ import annotations

import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

from tools.analyze_stereo import analyze


class AnalyzeStereoTests(unittest.TestCase):
    def test_pcm16_stereo_reports_channels_without_asserting_physical_order(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "synthetic.wav"
            left = np.zeros(128, dtype="<i2")
            right = np.full(128, 1200, dtype="<i2")
            interleaved = np.column_stack((left, right)).astype("<i2").tobytes()
            with wave.open(str(path), "wb") as output:
                output.setnchannels(2)
                output.setsampwidth(2)
                output.setframerate(16000)
                output.writeframes(interleaved)
            report = analyze(path)
        self.assertGreater(report["channel_rms"]["channel_1"], report["channel_rms"]["channel_0"])
        self.assertIsNone(report["bearing_rad"])
        self.assertFalse(report["channel_order_verified"])


if __name__ == "__main__":
    unittest.main()
