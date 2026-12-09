from __future__ import annotations

import io
import struct
import wave
from array import array
import os
import tempfile
import threading
import time
import uuid
from pathlib import Path

from elo_hal.audio import AudioCaptureHandle, AudioPlaybackHandle, AudioProcessBackend


class AudioInteraction:
    """Push-to-talk audio capture -> laptop AI backend -> Pi speaker."""

    def __init__(self, cfg, state, display, backend, settings, audio_io=None, event_submitter=None):
        self.cfg = cfg
        self.state = state
        self.display = display
        self.backend = backend
        self.settings = settings
        self.audio_io = audio_io or AudioProcessBackend(cfg.hardware)
        self.event_submitter = event_submitter or backend.send_event
        self.record_proc: AudioCaptureHandle | None = None
        self.playback_proc: AudioPlaybackHandle | None = None
        self.record_path: Path | None = None
        self.lock = threading.RLock()
        self.session_id = None
        self.request_id = None
        self.last_error = ""
        self.last_user_text = ""
        self.last_reply = ""
        self.last_emotion = "neutral"
        self.last_stt_engine = None
        self.last_fallback_used = False
        self.processing = False
        self._generation = 0
        self.started_at = None

    def start_session(self):
        with self.lock:
            if not self.session_id:
                self.session_id = str(uuid.uuid4())
                self.started_at = time.time()
                self.event_submitter("session_started", self.session_id, {"mode": "INTERACT"})
            self.last_error = ""
            self.last_user_text = ""
            self.last_reply = ""
            self.last_emotion = "neutral"
            self.state.audio_status = "IDLE"
            self.display.set_emotion("curious")
            print("[AUDIO] Interaction session ready; recording is OFF")
            return self.session_id

    def end_session(self):
        playback = None
        with self.lock:
            session_id = self.session_id
            started_at = self.started_at
            self.session_id = None
            self.request_id = None
            self._generation += 1
            playback = self.playback_proc
            self.playback_proc = None
            if self.record_proc:
                self._stop_record_locked()
            self.state.audio_status = "OFF"
            self.processing = False
            self.started_at = None
        if playback is not None:
            try:
                playback.stop()
            except Exception:
                pass
        if session_id:
            duration = max(0.0, time.time() - (started_at or time.time()))
            self.event_submitter("session_ended", session_id, {"duration_seconds": round(duration, 2)})
            self.settings.add_usage(duration / 60.0)

    def _start_record_locked(self):
        if self.processing:
            raise RuntimeError("previous_turn_processing")
        if self.record_proc:
            return
        if self.settings.snapshot().get("microphoneMuted"):
            raise RuntimeError("microphone_muted")
        fd, path = tempfile.mkstemp(prefix="elo_input_", suffix=".wav")
        os.close(fd)
        self.record_path = Path(path)
        try:
            self.record_proc = self.audio_io.start_capture(self.record_path, self.cfg.max_record_seconds)
        except Exception as exc:
            self.record_path.unlink(missing_ok=True)
            self.record_path = None
            raise RuntimeError(str(exc)) from exc
        self.state.audio_status = "RECORDING"
        self.display.set_emotion("curious")
        print("[AUDIO] Recording started; face=curious/listening")

    def start_recording(self):
        print("[AUDIO] start_recording() requested")
        with self.lock:
            if not self.session_id:
                self.start_session()
            self._start_record_locked()
            return True

    def _stop_record_locked(self):
        proc = self.record_proc
        self.record_proc = None
        if not proc:
            return
        try:
            self.audio_io.stop_capture(proc)
        except Exception:
            pass
        self.state.audio_status = "PROCESSING"
        self.display.set_segment("thinking")
        print("[AUDIO] Recording stopped; audio_end will be sent; state=PROCESSING")

    def stop_recording(self):
        print("[AUDIO] stop_recording() requested")
        with self.lock:
            if not self.record_proc:
                return {"success": False, "error": {"code": "NOT_RECORDING", "message": "No active recording"}}
            self._stop_record_locked()
            path = self.record_path
            self.record_path = None
            if not path or not path.exists() or path.stat().st_size < 100:
                self.last_error = "recording_empty"
                self.state.audio_status = "IDLE"
                self.display.set_emotion("curious")
                return {"success": False, "error": {"code": "EMPTY_AUDIO", "message": "No usable audio was captured"}}
            self.processing = True
            self.request_id = str(uuid.uuid4())
            request_id = self.request_id
            generation = self._generation
        threading.Thread(target=self._process_file, args=(path, request_id, generation), name="elo-audio-request", daemon=True).start()
        return {"success": True, "status": "processing", "requestId": request_id}

    def _process_file(self, path: Path, request_id: str, generation: int):
        try:
            with self.lock:
                session_id = self.session_id or str(uuid.uuid4())
            result = self.backend.send_audio(path, session_id, request_id)
            with self.lock:
                if generation != self._generation or request_id != self.request_id:
                    return
                self.last_user_text = result.get("user_text", "")
                self.last_reply = result.get("text", "")
                self.last_emotion = result.get("emotion", "neutral")
                self.last_stt_engine = result.get("stt_engine")
                self.last_fallback_used = bool(result.get("fallback_used", False))
                self.last_error = ""
                audio = result.get("audio")
                if self.last_emotion:
                    self.display.set_emotion(self.last_emotion)
                self.state.audio_status = "SPEAKING" if audio else "IDLE"
                print(f"[AI] Response received; emotion={self.last_emotion}; audio={bool(audio)}")
            if audio:
                self._play(audio, generation)
                with self.lock:
                    if generation == self._generation:
                        self.state.audio_status = "IDLE"
                        self.display.set_emotion("curious")
                        print("[AUDIO] Playback complete; ready for next utterance")
        except Exception as exc:
            with self.lock:
                if generation == self._generation:
                    self.last_error = f"audio: {exc}"
                    self.state.audio_status = "IDLE"
                    self.display.set_emotion("curious")
                    self.state.ai_last_error = str(exc)[:300]
                    print(f"[AUDIO] Processing error: {exc}")
        finally:
            path.unlink(missing_ok=True)
            with self.lock:
                if generation == self._generation:
                    self.processing = False

    @staticmethod
    def _pcm16_stats(frames: bytes) -> tuple[float, float]:
        if not frames:
            return 0.0, 0.0
        samples = array("h")
        samples.frombytes(frames)
        if struct.pack("=h", 1) != struct.pack("<h", 1):
            samples.byteswap()
        if not samples:
            return 0.0, 0.0
        peak = max(abs(v) for v in samples) / 32768.0
        rms = (sum((v / 32768.0) ** 2 for v in samples) / len(samples)) ** 0.5
        return rms, peak

    @staticmethod
    def _resample_pcm16(frames: bytes, channels: int, src_rate: int, dst_rate: int) -> bytes:
        """Linear PCM16 resampler used only at the speaker hardware boundary."""
        if src_rate == dst_rate:
            return frames
        if channels not in (1, 2):
            raise RuntimeError(f"unsupported channel count for resampling: {channels}")

        samples = array("h")
        samples.frombytes(frames)
        if struct.pack("=h", 1) != struct.pack("<h", 1):
            samples.byteswap()

        frame_count = len(samples) // channels
        if frame_count < 2:
            return frames

        out_frames = max(1, int(round(frame_count * dst_rate / src_rate)))
        out = array("h")
        out.extend([0] * (out_frames * channels))

        ratio = src_rate / dst_rate
        for i in range(out_frames):
            pos = i * ratio
            left = int(pos)
            frac = pos - left
            if left >= frame_count - 1:
                left = frame_count - 1
                right = left
                frac = 0.0
            else:
                right = left + 1

            base_out = i * channels
            base_l = left * channels
            base_r = right * channels
            for ch in range(channels):
                a = samples[base_l + ch]
                b = samples[base_r + ch]
                value = int(round(a + (b - a) * frac))
                out[base_out + ch] = max(-32768, min(32767, value))

        if struct.pack("=h", 1) != struct.pack("<h", 1):
            out.byteswap()
        return out.tobytes()

    def _prepare_playback_wav(self, audio: bytes) -> Path:
        """Convert backend WAV to the V1-documented MAX98357A format."""
        try:
            src = wave.open(io.BytesIO(audio), "rb")
        except Exception as exc:
            raise RuntimeError(f"backend returned invalid WAV: {exc}") from exc

        with src:
            channels = src.getnchannels()
            sample_width = src.getsampwidth()
            rate = src.getframerate()
            frames = src.readframes(src.getnframes())

        if sample_width != 2:
            raise RuntimeError(f"backend WAV must be PCM16; got sample_width={sample_width}")
        if channels not in (1, 2):
            raise RuntimeError(f"unsupported backend WAV channels={channels}")
        if not frames:
            raise RuntimeError("backend returned empty WAV audio")

        rms, peak = self._pcm16_stats(frames)
        print(
            f"[AUDIO] WAV: rate={rate}Hz channels={channels} bits=16 "
            f"rms={rms:.4f} peak={peak:.4f} bytes={len(audio)}"
        )

        # The historical V1 standalone speaker test was stereo. The MAX98357A
        # playback link is a 2-slot I2S link. Kokoro produces mono WAV, so
        # explicitly duplicate mono into L/R instead of relying on the ALSA
        # plug layer to choose the codec's active slot.
        if channels == 1:
            mono = array("h")
            mono.frombytes(frames)
            if struct.pack("=h", 1) != struct.pack("<h", 1):
                mono.byteswap()
            stereo = array("h", [0]) * (len(mono) * 2)
            for i, sample in enumerate(mono):
                stereo[2*i] = sample
                stereo[2*i + 1] = sample
            frames = stereo.tobytes()
            channels = 2
            rms2, peak2 = self._pcm16_stats(frames)
            print(
                f"[AUDIO] WAV channel fix: mono -> stereo "
                f"rms={rms2:.4f} peak={peak2:.4f}"
            )

        # IMPORTANT: MAX98357A LRCLK supports a discrete set of sample rates.
        # 24 kHz is NOT one of them. Kokoro commonly returns 24 kHz audio, so
        # normalize every response to the V1-documented 48 kHz hardware rate.
        # This avoids relying on the custom ELOAUDIO plug path to negotiate a
        # sample rate the codec/I2S link does not use.
        if rate != 48000:
            old_rate = rate
            frames = self._resample_pcm16(frames, channels, rate, 48000)
            rate = 48000
            rms3, peak3 = self._pcm16_stats(frames)
            print(
                f"[AUDIO] WAV sample-rate fix: {old_rate}Hz -> 48000Hz "
                f"rms={rms3:.4f} peak={peak3:.4f}"
            )

        fd, name = tempfile.mkstemp(prefix="elo_playback_", suffix=".wav")
        os.close(fd)
        out = Path(name)
        with wave.open(str(out), "wb") as wf:
            wf.setnchannels(channels)
            wf.setsampwidth(2)
            wf.setframerate(rate)
            wf.writeframes(frames)
        return out

    def _play(self, audio: bytes, generation: int | None = None):
        playback_path = None
        try:
            playback_path = self._prepare_playback_wav(audio)
            with self.lock:
                if generation is not None and generation != self._generation:
                    return
            print(
                f"[AUDIO] Starting speaker playback: "
                f"device={self.audio_io.audio.playback_device} file={playback_path}"
            )
            if hasattr(self.audio_io, "start_playback"):
                with self.lock:
                    if generation is not None and generation != self._generation:
                        return
                    handle = self.audio_io.start_playback(playback_path)
                    self.playback_proc = handle
                returncode = handle.wait(timeout=max(0.1, self.cfg.backend_timeout_s))
                with self.lock:
                    if self.playback_proc is handle:
                        self.playback_proc = None
                if returncode != 0:
                    raise RuntimeError(f"aplay exited with status {returncode}")
            else:
                self.audio_io.play_wav(playback_path, self.cfg.backend_timeout_s)
        except Exception as exc:
            details = (getattr(exc, "stderr", None) or getattr(exc, "stdout", None) or "")
            if isinstance(details, bytes):
                details = details.decode("utf-8", errors="replace")
            details = str(details).strip()
            raise RuntimeError(
                f"ALSA playback failed: {details or exc}"
            ) from exc
        finally:
            if playback_path:
                playback_path.unlink(missing_ok=True)

    def snapshot(self):
        with self.lock:
            return {
                "status": self.state.audio_status,
                "processing": self.processing,
                "session_id": self.session_id,
                "request_id": self.request_id,
                "last_user_text": self.last_user_text,
                "last_reply": self.last_reply,
                "last_emotion": self.last_emotion,
                "last_stt_engine": self.last_stt_engine,
                "last_fallback_used": self.last_fallback_used,
                "last_error": self.last_error,
                "muted": bool(self.settings.snapshot().get("microphoneMuted", False)),
            }

    def shutdown(self):
        playback = None
        with self.lock:
            proc = self.record_proc
            self.record_proc = None
            playback = self.playback_proc
            self.playback_proc = None
            self._generation += 1
            path = self.record_path
            self.record_path = None
            self.processing = False
            self.state.audio_status = "OFF"
        if proc is not None:
            try:
                self.audio_io.stop_capture(proc)
            except Exception:
                pass
        if playback is not None:
            try:
                playback.stop()
            except Exception:
                pass
        if path is not None:
            path.unlink(missing_ok=True)
        self.audio_io.close()
