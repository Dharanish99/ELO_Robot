"""The persistent ALSA adapter must configure and close one owned PCM handle."""
from __future__ import annotations

import ctypes as C
import unittest
from unittest.mock import patch

from elo_hal.pcm import PCMDevice


class _Function:
    def __init__(self, implementation):
        self.implementation = implementation

    def __call__(self, *args):
        return self.implementation(*args)


class _ALSA:
    def __init__(self):
        self.opens = 0
        self.closes = 0
        self.drops = 0

        def open_pcm(pointer, _name, _direction, _nonblocking):
            C.cast(pointer, C.POINTER(C.c_void_p))[0] = C.c_void_p(123)
            self.opens += 1
            return 0

        def close_pcm(_handle):
            self.closes += 1
            return 0

        def drop_pcm(_handle):
            self.drops += 1
            return 0

        self.snd_pcm_open = _Function(open_pcm)
        self.snd_pcm_set_params = _Function(lambda *_: 0)
        self.snd_pcm_format_value = _Function(lambda *_: 2)
        self.snd_pcm_readi = _Function(lambda *_: 0)
        self.snd_pcm_writei = _Function(lambda _handle, _buffer, frames: frames)
        self.snd_pcm_recover = _Function(lambda *_: 0)
        self.snd_pcm_drop = _Function(drop_pcm)
        self.snd_pcm_prepare = _Function(lambda *_: 0)
        self.snd_pcm_close = _Function(close_pcm)
        self.snd_strerror = _Function(lambda *_: b"mock ALSA failure")


class PCMDeviceTests(unittest.TestCase):
    def test_acquire_write_drop_and_close_one_persistent_handle(self):
        library = _ALSA()
        with patch("elo_hal.pcm.ctypes_util.find_library", return_value="libasound.so.2"), patch(
            "elo_hal.pcm.C.CDLL", return_value=library
        ):
            device = PCMDevice("plughw:ELOAUDIO,1", 48000, 2)
            device.acquire()
            device.acquire()
            self.assertEqual(library.opens, 1)
            self.assertTrue(device.health().available)
            self.assertEqual(device.write(b"\x01\x00\x01\x00"), 4)
            device.drop()
            device.close()
            self.assertFalse(device.health().available)
            self.assertEqual(library.closes, 1)
            self.assertGreaterEqual(library.drops, 2)


if __name__ == "__main__":
    unittest.main()
