"""Persistent, nonblocking ALSA PCM handles. No per-response child processes.

ALSA reference: https://www.alsa-project.org/alsa-doc/alsa-lib/group___p_c_m.html
"""
from __future__ import annotations

import ctypes as C
import ctypes.util as ctypes_util
import threading
from .interfaces import HardwareHealth


class PCMDevice:
    def __init__(self, device, rate, channels, format_name="S16_LE", capture=False, latency_us=40000):
        self.device, self.rate, self.channels = device, int(rate), int(channels)
        self.format_name, self.capture = format_name, capture
        self.frame_bytes = self.channels * {"S16_LE": 2, "S32_LE": 4}[format_name]
        self.latency_us = int(latency_us)
        self._pcm = C.c_void_p()
        self._lib = None
        self._lock = threading.RLock()

    def acquire(self):
        with self._lock:
            if self._pcm.value:
                return
            lib = C.CDLL(ctypes_util.find_library("asound") or "libasound.so.2")
            signatures = {
                "snd_pcm_open": ([C.POINTER(C.c_void_p), C.c_char_p, C.c_int, C.c_int], C.c_int),
                "snd_pcm_set_params": ([C.c_void_p, C.c_int, C.c_int, C.c_uint, C.c_uint, C.c_int, C.c_uint], C.c_int),
                "snd_pcm_format_value": ([C.c_char_p], C.c_int),
                "snd_pcm_readi": ([C.c_void_p, C.c_void_p, C.c_ulong], C.c_long),
                "snd_pcm_writei": ([C.c_void_p, C.c_void_p, C.c_ulong], C.c_long),
                "snd_pcm_recover": ([C.c_void_p, C.c_int, C.c_int], C.c_int),
                "snd_pcm_drop": ([C.c_void_p], C.c_int),
                "snd_pcm_prepare": ([C.c_void_p], C.c_int),
                "snd_pcm_close": ([C.c_void_p], C.c_int),
                "snd_strerror": ([C.c_int], C.c_char_p),
            }
            for name, (args, result) in signatures.items():
                fn = getattr(lib, name); fn.argtypes = args; fn.restype = result
            self._lib = lib
            self._check(lib.snd_pcm_open(C.byref(self._pcm), self.device.encode(), int(self.capture), 1))
            try:
                fmt = lib.snd_pcm_format_value(self.format_name.encode())
                self._check(lib.snd_pcm_set_params(self._pcm, fmt, 3, self.channels, self.rate, 1, self.latency_us))
            except Exception:
                self.close()
                raise

    def _check(self, result):
        if result < 0:
            raise RuntimeError(self._lib.snd_strerror(result).decode(errors="replace"))
        return result

    def _recover(self, result):
        if result == -11:  # EAGAIN: let the caller service STOP and other work.
            return 0
        if result < 0:
            self._check(self._lib.snd_pcm_recover(self._pcm, int(result), 1))
            return 0
        return result

    def read(self, frames=960):
        with self._lock:
            if not self._pcm.value:
                raise RuntimeError("capture device is closed")
            buffer = C.create_string_buffer(int(frames) * self.frame_bytes)
            count = self._recover(self._lib.snd_pcm_readi(self._pcm, buffer, int(frames)))
            return buffer.raw[:count * self.frame_bytes]

    def write(self, pcm):
        if len(pcm) % self.frame_bytes:
            raise ValueError("PCM must contain complete interleaved frames")
        with self._lock:
            if not self._pcm.value:
                raise RuntimeError("playback device is closed")
            buffer = C.create_string_buffer(pcm)
            count = self._recover(self._lib.snd_pcm_writei(self._pcm, buffer, len(pcm) // self.frame_bytes))
            return count * self.frame_bytes

    def drop(self):
        # Drop kernel/device queued audio, not just the application queue.
        with self._lock:
            if self._pcm.value:
                self._check(self._lib.snd_pcm_drop(self._pcm))
                self._check(self._lib.snd_pcm_prepare(self._pcm))

    def health(self):
        return HardwareHealth("capture" if self.capture else "playback", bool(self._pcm.value), self.device)

    def close(self):
        with self._lock:
            if self._pcm.value:
                self._lib.snd_pcm_drop(self._pcm)
                self._lib.snd_pcm_close(self._pcm)
                self._pcm = C.c_void_p()

    release = close
