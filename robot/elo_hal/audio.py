from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import threading
from typing import Any, Callable

from .config import AudioHardware, HardwareConfig, load_hardware_config
from .interfaces import HardwareHealth


class AudioCaptureHandle:
    """Owns one ALSA capture process and its shutdown semantics."""

    def __init__(self, process: subprocess.Popen[bytes]) -> None:
        self._process = process
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return self._process.poll() is None

    def stop(self, timeout_s: float = 1.5) -> int | None:
        with self._lock:
            if self._process.poll() is None:
                self._process.terminate()
                try:
                    self._process.wait(timeout=timeout_s)
                except subprocess.TimeoutExpired:
                    self._process.kill()
                    self._process.wait(timeout=timeout_s)
            return self._process.returncode


class AudioPlaybackHandle:
    """Cancellable owner for one ALSA playback process."""

    def __init__(self, process: subprocess.Popen[bytes]) -> None:
        self._process = process
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return self._process.poll() is None

    def wait(self, timeout_s: float | None = None) -> int:
        try:
            return int(self._process.wait(timeout=timeout_s))
        except subprocess.TimeoutExpired:
            self.stop()
            raise

    def stop(self, timeout_s: float = 1.0) -> int | None:
        with self._lock:
            if self._process.poll() is None:
                self._process.terminate()
                try:
                    self._process.wait(timeout=timeout_s)
                except subprocess.TimeoutExpired:
                    self._process.kill()
                    self._process.wait(timeout=timeout_s)
            return self._process.returncode


class AudioStreamHandle:
    """Persistent raw-PCM capture process with a dedicated bounded-work reader."""

    def __init__(self, process: subprocess.Popen[bytes], callback: Callable[[bytes], None],
                 chunk_bytes: int = 4096) -> None:
        self._process = process
        self._callback = callback
        self._chunk_bytes = max(256, int(chunk_bytes))
        self._stop = threading.Event()
        self.last_error = ""
        self._reader = threading.Thread(target=self._read, name="elo-audio-capture-stream", daemon=True)
        self._reader.start()

    @property
    def running(self) -> bool:
        return not self._stop.is_set() and self._process.poll() is None

    def _read(self):
        if self._process.stdout is None:
            self.last_error = "capture stream stdout is unavailable"
            return
        try:
            while not self._stop.is_set():
                data = self._process.stdout.read(self._chunk_bytes)
                if not data:
                    if not self._stop.is_set() and self._process.poll() is not None:
                        self.last_error = f"arecord exited with status {self._process.returncode}"
                    break
                self._callback(data)
        except Exception as exc:
            if not self._stop.is_set():
                self.last_error = str(exc)

    def stop(self, timeout_s: float = 1.5) -> int | None:
        self._stop.set()
        if self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait(timeout=timeout_s)
        if self._reader.is_alive():
            self._reader.join(timeout=timeout_s)
        if self._process.stdout is not None:
            self._process.stdout.close()
        return self._process.returncode


class AudioPlaybackStreamHandle:
    """Persistent ALSA playback process accepting raw PCM chunks."""

    def __init__(self, process: subprocess.Popen[bytes]) -> None:
        self._process = process
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return self._process.poll() is None

    def write(self, pcm: bytes) -> None:
        if not pcm:
            return
        with self._lock:
            if self._process.poll() is not None or self._process.stdin is None:
                raise RuntimeError("playback stream is closed")
            self._process.stdin.write(pcm)
            self._process.stdin.flush()

    def stop(self, timeout_s: float = 1.0) -> int | None:
        with self._lock:
            if self._process.stdin is not None:
                try:
                    self._process.stdin.close()
                except Exception:
                    pass
            if self._process.poll() is None:
                try:
                    self._process.wait(timeout=timeout_s)
                except subprocess.TimeoutExpired:
                    self._process.terminate()
                    try:
                        self._process.wait(timeout=timeout_s)
                    except subprocess.TimeoutExpired:
                        self._process.kill()
                        self._process.wait(timeout=timeout_s)
            return self._process.returncode


class AudioProcessBackend:
    """HAL process adapter for the V1 documented ALSA devices/formats.

    This adapter preserves V1's 16 kHz mono capture contract and 48 kHz stereo
    playback boundary. These formats are preserved from the historical V1
    reference; this checkout has not revalidated them on a Pi.
    """

    def __init__(self, hardware: HardwareConfig | AudioHardware | None = None) -> None:
        if hardware is None:
            hardware = load_hardware_config()
        self.audio = hardware.audio if isinstance(hardware, HardwareConfig) else hardware
        self._captures: set[AudioCaptureHandle] = set()
        self._streams: set[AudioStreamHandle] = set()
        self._playback_streams: set[AudioPlaybackStreamHandle] = set()
        self._lock = threading.RLock()

    def acquire(self) -> None:
        return None

    def release(self) -> None:
        self.close()

    def health(self) -> HardwareHealth:
        capture = shutil.which("arecord") is not None
        playback = shutil.which("aplay") is not None
        return HardwareHealth("audio", capture and playback,
                              "arecord/aplay available" if capture and playback else "ALSA utility missing")

    def start_capture(self, path: str | Path, max_seconds: int) -> AudioCaptureHandle:
        if not shutil.which("arecord"):
            raise RuntimeError("arecord not found")
        command = [
            "arecord", "-q", "-D", self.audio.capture_device,
            "-f", self.audio.capture_format,
            "-c", str(self.audio.capture_channels),
            "-r", str(self.audio.capture_rate_hz),
            "-t", "wav", "-d", str(max(1, int(max_seconds))), str(Path(path)),
        ]
        try:
            process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except FileNotFoundError as exc:
            raise RuntimeError("arecord not found") from exc
        handle = AudioCaptureHandle(process)
        with self._lock:
            self._captures.add(handle)
        return handle

    def stop_capture(self, handle: AudioCaptureHandle) -> int | None:
        result = handle.stop()
        with self._lock:
            self._captures.discard(handle)
        return result

    def start_stream(self, callback: Callable[[bytes], None], chunk_bytes: int = 4096) -> AudioStreamHandle:
        if not shutil.which("arecord"):
            raise RuntimeError("arecord not found")
        command = [
            "arecord", "-q", "-D", self.audio.capture_device,
            "-f", self.audio.capture_format,
            "-c", str(self.audio.capture_channels),
            "-r", str(self.audio.capture_rate_hz),
            "-t", "raw", "-",
        ]
        try:
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        except FileNotFoundError as exc:
            raise RuntimeError("arecord not found") from exc
        handle = AudioStreamHandle(process, callback, chunk_bytes)
        with self._lock:
            self._streams.add(handle)
        return handle

    def stop_stream(self, handle: AudioStreamHandle) -> int | None:
        result = handle.stop()
        with self._lock:
            self._streams.discard(handle)
        return result

    def play_wav(self, path: str | Path, timeout_s: float) -> subprocess.CompletedProcess[str]:
        handle = self.start_playback(path)
        returncode = handle.wait(timeout=max(0.1, float(timeout_s)))
        result = subprocess.CompletedProcess("aplay", returncode, "", "")
        if returncode != 0:
            raise subprocess.CalledProcessError(returncode, "aplay")
        return result

    def start_playback(self, path: str | Path) -> AudioPlaybackHandle:
        if not shutil.which("aplay"):
            raise RuntimeError("aplay not found")
        try:
            process = subprocess.Popen(
                ["aplay", "-D", self.audio.playback_device, str(Path(path))],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except FileNotFoundError as exc:
            raise RuntimeError("aplay not found") from exc
        return AudioPlaybackHandle(process)

    def start_playback_stream(self) -> AudioPlaybackStreamHandle:
        if not shutil.which("aplay"):
            raise RuntimeError("aplay not found")
        command = [
            "aplay", "-q", "-D", self.audio.playback_device,
            "-f", self.audio.playback_format,
            "-c", str(self.audio.playback_channels),
            "-r", str(self.audio.playback_rate_hz),
            "-t", "raw", "-",
        ]
        try:
            process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, bufsize=0)
        except FileNotFoundError as exc:
            raise RuntimeError("aplay not found") from exc
        handle = AudioPlaybackStreamHandle(process)
        with self._lock:
            self._playback_streams.add(handle)
        return handle

    def close(self) -> None:
        with self._lock:
            captures = tuple(self._captures)
            streams = tuple(self._streams)
            playback_streams = tuple(self._playback_streams)
            self._captures.clear()
            self._streams.clear()
            self._playback_streams.clear()
        for capture in captures:
            try:
                capture.stop()
            except Exception:
                pass
        for stream in streams:
            try:
                stream.stop()
            except Exception:
                pass
        for playback in playback_streams:
            try:
                playback.stop()
            except Exception:
                pass
