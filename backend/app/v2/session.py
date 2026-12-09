"""Single writer guard shared by JSON, PCM, cancellation and terminal events."""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass
from uuid import uuid4

from app.v2.pipeline import run_turn
from app.v2.protocol import (
    ACTIONS,
    EMOTIONS,
    INPUT_FRAME_BYTES,
    TERMINAL,
    Cancel,
    Hello,
    Ping,
    ProtocolError,
    TurnEnd,
    TurnStart,
    TurnState,
    encode_pcm,
    parse_message,
    transition,
)
from app.v2.telemetry import Trace


@dataclass
class Turn:
    turn_id: str
    epoch: int
    pi_state: object
    audio: asyncio.Queue
    trace: Trace
    state: TurnState = TurnState.RECEIVING
    seq: int = 0
    input_bytes: int = 0
    input_ended: bool = False
    task: asyncio.Task | None = None


class Session:
    def __init__(self, websocket, services):
        self.websocket, self.services = websocket, services
        self.session_id = str(uuid4())
        self.robot_id = None
        self.storage_session_id = None
        self.epoch = 0
        self.turn = None
        self.used_ids = set()
        self.lock = asyncio.Lock()
        self.closed = False
        self.tasks = set()
        self.metadata_task = None
        self.history = deque(maxlen=services.settings.SESSION_CONTEXT_TURNS * 2)

    def current(self, turn):
        return (
            not self.closed
            and self.turn is turn
            and turn.epoch == self.epoch
            and turn.state not in TERMINAL | {TurnState.CANCELLING}
        )

    async def _send(self, data, binary=False):
        try:
            async with asyncio.timeout(self.services.settings.V2_SEND_TIMEOUT):
                if binary:
                    await self.websocket.send_bytes(data)
                else:
                    await self.websocket.send_json(data)
        except BaseException:
            # A failed/cancelled socket send cannot safely be retried on this connection.
            self.closed = True
            if hasattr(self.websocket, "close"):
                try:
                    async with asyncio.timeout(0.2):
                        await self.websocket.close(code=1011, reason="Send interrupted")
                except (Exception, asyncio.CancelledError):
                    self.services.logger.debug("v2_close_after_send_failure")
            raise

    async def control(self, kind, **fields):
        async with self.lock:
            if not self.closed:
                await self._send(dict(type=kind, session_id=self.session_id, **fields))

    async def emit(self, turn, kind, **fields):
        async with self.lock:
            if not self.current(turn):
                raise asyncio.CancelledError
            await self._send(
                dict(
                    type=kind,
                    session_id=self.session_id,
                    turn_id=turn.turn_id,
                    epoch=turn.epoch,
                    seq=turn.seq,
                    **fields,
                )
            )
            turn.seq += 1

    async def emit_pcm(self, turn, clause, pcm):
        async with self.lock:
            if not self.current(turn):
                raise asyncio.CancelledError
            packet = encode_pcm(self.session_id, turn.turn_id, turn.epoch, turn.seq, clause, pcm)
            await self._send(packet, binary=True)
            turn.seq += 1

    async def finish(self, turn, kind, **fields):
        async with self.lock:
            if turn.state in TERMINAL or self.turn is not turn:
                return
            if turn.state == TurnState.CANCELLING and kind != "cancelled":
                return
            target = (
                TurnState.CANCELLED
                if kind == "cancelled"
                else TurnState.FAILED
                if fields.get("status") == "error"
                else TurnState.DONE
            )
            turn.state = transition(turn.state, target)
            while not turn.audio.empty():
                turn.audio.get_nowait()
            if not self.closed:
                try:
                    await self._send(
                        dict(
                            type=kind,
                            session_id=self.session_id,
                            turn_id=turn.turn_id,
                            epoch=turn.epoch,
                            seq=turn.seq,
                            **fields,
                        )
                    )
                except BaseException:
                    turn.trace.finish("disconnected", "TRANSPORT_FAILED")
                    raise
                turn.seq += 1
            turn.trace.mark("cancel_complete" if kind == "cancelled" else "turn_done")
            turn.trace.finish(
                "disconnected"
                if self.closed
                else "cancelled"
                if kind == "cancelled"
                else fields.get("status", "ok"),
                fields.get("code"),
            )

    def track(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)

        def done(task):
            self.tasks.discard(task)
            if not task.cancelled():
                error = task.exception()
                if error is not None:
                    self.services.logger.warning(
                        "v2_background_failed", exception=type(error).__name__
                    )

        task.add_done_callback(done)
        return task

    async def cancel(self, turn, reason="barge_in"):
        if turn.state in TERMINAL:
            return
        turn.trace.mark("cancel_requested")
        turn.state = transition(turn.state, TurnState.CANCELLING)
        # Do not cancel an in-flight socket write: serialize terminal publication
        # behind it, then stop computation. No further ordinary output can pass.
        await self.finish(turn, "cancelled", reason=reason)
        if turn.task and not turn.task.done():
            turn.task.cancel()
            await asyncio.gather(turn.task, return_exceptions=True)

    async def fail(self, turn, code):
        if turn.state in TERMINAL:
            return
        # Invalidate prior to yielding to a writer. Cancel uses its own terminal path.
        turn.state = transition(turn.state, TurnState.CANCELLING)
        async with self.lock:
            turn.state = TurnState.FAILED
            turn.trace.mark("turn_done")
            turn.trace.finish("error", code)
            if not self.closed:
                await self._send(
                    dict(
                        type="turn_done",
                        session_id=self.session_id,
                        turn_id=turn.turn_id,
                        epoch=turn.epoch,
                        seq=turn.seq,
                        status="error",
                        code=code,
                    )
                )
                turn.seq += 1
        if turn.task and not turn.task.done():
            turn.task.cancel()
            await asyncio.gather(turn.task, return_exceptions=True)
        while not turn.audio.empty():
            turn.audio.get_nowait()

    async def handle_text(self, raw):
        msg = parse_message(raw)
        if isinstance(msg, Ping):
            await self.control("pong")
            return
        if isinstance(msg, Hello):
            if self.robot_id is not None:
                raise ProtocolError("ALREADY_INITIALIZED", "Reconnect to reset the session")
            self.robot_id = msg.robot_id
            try:
                async with asyncio.timeout(1):
                    self.storage_session_id = await self.services.session_manager.create_session(
                        msg.robot_id, self.services.settings.REPORT_VISIBILITY
                    )
            except Exception as exc:
                self.services.logger.warning(
                    "v2_session_storage_unavailable", exception=type(exc).__name__
                )
            await self.control(
                "ready",
                protocol="2.0",
                simulated=self.services.settings.DEV_MODE,
                input=dict(sample_rate=16000, channels=1, encoding="pcm_s16le", frame_ms=20),
                output=dict(sample_rate=48000, channels=2, encoding="pcm_s16le", header="ELO2"),
                emotions=EMOTIONS,
                actions=ACTIONS,
                stt_mode="windowed",
                max_turn_seconds=self.services.settings.V2_MAX_TURN_SECONDS,
                audio_queue_frames=self.services.settings.V2_AUDIO_QUEUE_FRAMES,
            )
            return
        if self.robot_id is None:
            raise ProtocolError("HELLO_REQUIRED", "Send hello before turn messages")
        if str(msg.session_id) != self.session_id:
            raise ProtocolError("SESSION_MISMATCH", "Use the session ID from ready")
        turn_id = str(msg.turn_id)
        if isinstance(msg, TurnStart):
            if self.turn and self.turn.state not in TERMINAL:
                raise ProtocolError("TURN_BUSY", "Cancel or finish the active turn first")
            if turn_id in self.used_ids:
                raise ProtocolError("TURN_ID_REUSED", "Turn IDs cannot be reused within a session")
            if len(self.used_ids) >= self.services.settings.V2_MAX_SESSION_TURNS:
                raise ProtocolError("SESSION_LIMIT", "Reconnect to start a new session")
            self.used_ids.add(turn_id)
            self.epoch += 1
            trace = Trace(
                self.services.sink, self.session_id, turn_id, self.services.settings.DEV_MODE
            )
            turn = Turn(
                turn_id,
                self.epoch,
                msg.state,
                asyncio.Queue(maxsize=self.services.settings.V2_AUDIO_QUEUE_FRAMES),
                trace,
            )
            self.turn = turn
            await self.emit(turn, "turn_started")
            turn.task = self.track(run_turn(self, turn))
            return
        turn = self.turn
        if not turn or turn.turn_id != turn_id:
            raise ProtocolError("TURN_NOT_ACTIVE", "Turn ID does not match the active turn")
        if isinstance(msg, Cancel):
            await self.cancel(turn, msg.reason)
        elif isinstance(msg, TurnEnd):
            if turn.state != TurnState.RECEIVING or turn.input_ended:
                raise ProtocolError("INVALID_TURN_STATE", "Turn no longer accepts audio")
            turn.input_ended = True
            turn.trace.mark("endpoint")
            try:
                turn.audio.put_nowait(None)
            except asyncio.QueueFull:
                await self.fail(turn, "AUDIO_BACKPRESSURE")

    async def handle_audio(self, data):
        turn = self.turn
        if not turn or turn.state != TurnState.RECEIVING or turn.input_ended:
            raise ProtocolError("AUDIO_NOT_EXPECTED", "Start a turn before sending audio")
        if len(data) != INPUT_FRAME_BYTES:
            await self.fail(turn, "INVALID_AUDIO_FRAME")
            return
        turn.input_bytes += len(data)
        if turn.input_bytes > self.services.settings.V2_MAX_TURN_SECONDS * 32000:
            await self.fail(turn, "AUDIO_LIMIT")
            return
        try:
            turn.audio.put_nowait(data)
        except asyncio.QueueFull:
            await self.fail(turn, "AUDIO_BACKPRESSURE")

    def schedule_metadata(self, turn, transcript, response, emotion, blocked):
        if self.metadata_task and not self.metadata_task.done():
            self.services.logger.info("v2_metadata_skipped", reason="worker_busy")
            return

        async def work():
            from app.v2.pipeline import check_output
            from app.v2.providers import Metadata

            metadata = Metadata()
            try:
                async with asyncio.timeout(self.services.settings.V2_PROVIDER_TIMEOUT):
                    if not blocked:
                        metadata = await self.services.providers.metadata(transcript, response)
                    if self.storage_session_id:
                        await self.services.session_manager.add_turn(
                            self.storage_session_id, "child", transcript
                        )
                        await self.services.session_manager.add_turn(
                            self.storage_session_id,
                            "elo",
                            response,
                            emotion=emotion,
                            intent=metadata.intent.value,
                            topics=metadata.topics,
                            vocabulary=metadata.vocabulary,
                        )
                    if self.services.settings.REPORT_VISIBILITY and not blocked:
                        for candidate in self.services.memory_gate.filter_candidates(
                            [m.model_dump() for m in metadata.memory_candidates]
                        ):
                            check_output(self.services, candidate["content"])
                            await self.services.memory_store.write(self.robot_id, candidate)
            except Exception as exc:
                self.services.logger.warning("v2_metadata_failed", exception=type(exc).__name__)

        self.metadata_task = self.track(work())

    async def close(self):
        self.closed = True
        if self.turn and self.turn.state not in TERMINAL:
            self.turn.state = TurnState.CANCELLED
            self.turn.trace.mark("disconnect")
            self.turn.trace.finish("disconnected")
        for task in list(self.tasks):
            task.cancel()
        if self.tasks:
            await asyncio.gather(*list(self.tasks), return_exceptions=True)
        if self.turn:
            while not self.turn.audio.empty():
                self.turn.audio.get_nowait()
        self.history.clear()
        if self.storage_session_id:
            try:
                async with asyncio.timeout(1):
                    await self.services.session_manager.end_session(self.storage_session_id)
                    await self.services.report_generator.generate(self.storage_session_id)
            except Exception as exc:
                self.services.logger.warning(
                    "v2_session_finalize_failed", exception=type(exc).__name__
                )
            finally:
                self.services.session_manager._sessions.pop(self.storage_session_id, None)
