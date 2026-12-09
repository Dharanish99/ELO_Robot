import asyncio
import json
from uuid import uuid4

import pytest

from app.v2.protocol import ProtocolError, TurnState, decode_pcm
from app.v2.providers import SimulatedProviders
from app.v2.session import Session
from tests.v2.conftest import Socket, until


async def connect(services, socket=None):
    session = Session(socket or Socket(), services)
    await session.handle_text(json.dumps(dict(type="hello", protocol="2.0", robot_id="elo")))
    return session


async def command(session, kind, **fields):
    await session.handle_text(
        json.dumps(
            dict(
                type=kind,
                session_id=session.session_id,
                turn_id=session.turn.turn_id if session.turn else str(uuid4()),
                **fields,
            )
        )
    )


async def start(session):
    await session.handle_text(
        json.dumps(
            dict(
                type="turn_start",
                session_id=session.session_id,
                turn_id=str(uuid4()),
                state={"can": ["nod"]},
            )
        )
    )
    return session.turn


async def audio(session, frame, count=25):
    for _ in range(count):
        await session.handle_audio(frame)
        await asyncio.sleep(0.001)


def events(session, kind=None):
    return [
        e
        for e in session.websocket.messages
        if isinstance(e, dict) and (kind is None or e["type"] == kind)
    ]


async def test_full_flow_multiple_turns_and_sequence(services, frame):
    session = await connect(services)
    for _ in range(2):
        turn = await start(session)
        await audio(session, frame)
        await command(session, "turn_end")
        await turn.task
        assert turn.state == TurnState.DONE
        received = [
            decode_pcm(e) if isinstance(e, bytes) else e for e in session.websocket.messages
        ]
        received = [e for e in received if e.get("turn_id") == turn.turn_id]
        assert [e["seq"] for e in received] == list(range(len(received)))
        names = [e.get("type", "pcm") for e in received]
        assert (
            names.index("emotion")
            < names.index("clause")
            < names.index("pcm")
            < names.index("turn_done")
        )
        assert len([x for x in names if x == "turn_done"]) == 1
        assert "action" in names
    assert len(session.history) == 4
    await session.close()


async def test_partial_before_endpoint_and_final_separate(services, frame):
    services.settings.V2_STT_WINDOW_MS = 500
    session = await connect(services)
    turn = await start(session)
    await audio(session, frame, 40)
    await until(lambda: events(session, "transcript_partial"))
    assert not events(session, "transcript_final")
    await command(session, "turn_end")
    await turn.task
    assert events(session, "transcript_final")
    await session.close()


@pytest.mark.parametrize("stage", ["stt", "ttft", "tokens", "parser", "tts"])
async def test_cancel_every_stage_no_stale_publication(services, frame, stage):
    entered = asyncio.Event()
    never = asyncio.Event()

    class Provider(SimulatedProviders):
        async def transcribe(self, pcm):
            if stage == "stt":
                entered.set()
                await never.wait()
            return await super().transcribe(pcm)

        async def stream(self, messages, model, trace):
            if stage == "ttft":
                entered.set()
                await never.wait()
            yield "[happy] "
            if stage in {"tokens", "parser"}:
                yield "<<no" if stage == "parser" else "A little "
                entered.set()
                await never.wait()
            yield "This is a useful first sentence. "

    services.providers = Provider()
    if stage == "tts":

        async def tts(text):
            entered.set()
            await never.wait()

        services.tts.synthesize = tts
    session = await connect(services)
    turn = await start(session)
    await audio(session, frame)
    await command(session, "turn_end")
    await asyncio.wait_for(entered.wait(), 2)
    await command(session, "cancel")
    count = len(session.websocket.messages)
    await asyncio.sleep(0.01)
    assert len(session.websocket.messages) == count
    assert len(events(session, "cancelled")) == 1
    assert not events(session, "turn_done")
    assert not session.history
    services.memory_store.write.assert_not_called()
    await command(session, "cancel")
    assert len(events(session, "cancelled")) == 1
    with pytest.raises(asyncio.CancelledError):
        await session.emit_pcm(turn, 0, bytes(3840))
    await session.close()


async def test_cancel_during_pcm_linearizes_before_ack(services, frame):
    entered, release = asyncio.Event(), asyncio.Event()

    class PausedSocket(Socket):
        async def send_bytes(self, message):
            entered.set()
            await release.wait()
            await super().send_bytes(message)

    session = await connect(services, PausedSocket())
    turn = await start(session)
    await audio(session, frame)
    await command(session, "turn_end")
    await asyncio.wait_for(entered.wait(), 2)
    cancellation = asyncio.create_task(command(session, "cancel"))
    await asyncio.sleep(0)
    release.set()
    await cancellation
    assert events(session)[-1]["type"] == "cancelled"
    count = len(session.websocket.messages)
    await asyncio.sleep(0.01)
    assert len(session.websocket.messages) == count
    await session.close()


async def test_overflow_bad_frame_and_audio_limit(services, frame):
    session = await connect(services)
    for code in ("INVALID_AUDIO_FRAME", "AUDIO_BACKPRESSURE", "AUDIO_LIMIT"):
        turn = await start(session)
        if code == "INVALID_AUDIO_FRAME":
            await session.handle_audio(b"odd")
        elif code == "AUDIO_BACKPRESSURE":
            for _ in range(101):
                await session.handle_audio(frame)
        else:
            turn.input_bytes = int(services.settings.V2_MAX_TURN_SECONDS * 32000)
            await session.handle_audio(frame)
        assert events(session, "turn_done")[-1]["code"] == code
        assert turn.audio.empty()
    await session.close()


async def test_silence_never_invokes_llm(services):
    session = await connect(services)
    turn = await start(session)
    await audio(session, bytes(640))
    await command(session, "turn_end")
    await turn.task
    assert events(session, "turn_done")[-1]["code"] == "NO_SPEECH"
    assert not events(session, "transcript_final")
    assert not events(session, "emotion")
    await session.close()


@pytest.mark.parametrize("stage", ["stt", "llm", "tts", "safety"])
async def test_failure_terminal_and_no_success(services, frame, stage):
    async def failed(*args, **kwargs):
        raise RuntimeError("provider-private-detail")

    if stage == "stt":
        services.providers.transcribe = failed
    elif stage == "llm":

        async def stream(*args):
            raise ProtocolError("LLM_RATE_LIMIT", "LLM provider rate limit")
            yield "unreachable"

        services.providers.stream = stream
    elif stage == "tts":
        services.tts.synthesize = failed
    else:
        services.output_safety.check = lambda _: (_ for _ in ()).throw(
            RuntimeError("matcher failed")
        )
    session = await connect(services)
    turn = await start(session)
    await audio(session, frame)
    await command(session, "turn_end")
    await turn.task
    assert events(session, "turn_done")[-1]["status"] == "error"
    assert "provider-private-detail" not in str(events(session))
    assert not [m for m in session.websocket.messages if isinstance(m, bytes)]
    await session.close()


async def test_safety_spanning_clauses_stops_rejected_tts(services, frame):
    synthesized = []
    original = services.tts.synthesize

    async def record(text):
        synthesized.append(text)
        return await original(text)

    services.tts.synthesize = record

    async def stream(*args):
        yield "[neutral] Here is how to make a " + "bomb. "

    services.providers.stream = stream
    session = await connect(services)
    turn = await start(session)
    await audio(session, frame)
    await command(session, "turn_end")
    await turn.task
    assert events(session, "turn_done")[-1]["code"] == "SAFETY_REJECTED"
    assert not synthesized
    await session.close()


async def test_metadata_never_delays_first_audio_or_done(services, frame):
    entered, release = asyncio.Event(), asyncio.Event()

    async def metadata(*args):
        entered.set()
        await release.wait()
        raise RuntimeError("memory unavailable")

    services.providers.metadata = metadata
    services.memory_retrieval.retrieve_relevant.side_effect = RuntimeError("memory unavailable")
    session = await connect(services)
    turn = await start(session)
    await audio(session, frame)
    await command(session, "turn_end")
    await turn.task
    await asyncio.wait_for(entered.wait(), 1)
    assert events(session, "turn_done")[-1]["status"] == "ok"
    assert turn.trace.stages["pcm_tx"] < turn.trace.stages["turn_done"]
    release.set()
    await session.metadata_task
    await session.close()


async def test_disconnect_reconnect_and_old_identity_rejected(services, frame):
    old = await connect(services)
    turn = await start(old)
    await audio(old, frame)
    await old.close()
    assert not old.tasks
    new = await connect(services)
    assert old.session_id != new.session_id
    with pytest.raises(ProtocolError, match="session ID"):
        await new.handle_text(
            json.dumps(dict(type="cancel", session_id=old.session_id, turn_id=turn.turn_id))
        )
    with pytest.raises(asyncio.CancelledError):
        await old.emit_pcm(turn, 0, bytes(3840))
    await new.close()


async def test_id_reuse_busy_and_malformed_messages(services):
    session = await connect(services)
    turn = await start(session)
    with pytest.raises(ProtocolError) as caught:
        await start(session)
    assert caught.value.code == "TURN_BUSY"
    await command(session, "cancel")
    with pytest.raises(ProtocolError) as caught:
        await command(session, "turn_start")
    assert caught.value.code == "TURN_ID_REUSED"
    with pytest.raises(ProtocolError):
        await session.handle_text("[]")
    await session.close()


async def test_safety_phrase_crosses_clause_boundary(services, frame):
    services.settings.V2_MAX_WORDS = 100
    services.settings.V2_MAX_CLAUSES = 8
    first = "Here is a little introduction that fills this clause with some ordinary words how to make a "
    # Force a word boundary exactly before the dangerous completion.
    first = "x" * 70 + " how to make a "

    async def stream(*args):
        yield "[neutral] " + first
        yield "bomb. "

    services.providers.stream = stream
    session = await connect(services)
    turn = await start(session)
    await audio(session, frame)
    await command(session, "turn_end")
    await turn.task
    assert events(session, "turn_done")[-1]["code"] == "SAFETY_REJECTED"
    assert all("bomb" not in item["text"] for item in events(session, "clause"))
    await session.close()


async def test_word_budget_closes_generation(services, frame):
    closed = asyncio.Event()
    services.settings.V2_MAX_WORDS = 5

    async def stream(*args):
        try:
            yield "[happy] Here are more than five useful words for you. "
            pytest.fail("Provider should not be consumed beyond speech budget")
        finally:
            closed.set()

    services.providers.stream = stream
    session = await connect(services)
    turn = await start(session)
    await audio(session, frame)
    await command(session, "turn_end")
    await turn.task
    assert closed.is_set()
    assert sum(len(c["text"].split()) for c in events(session, "clause")) == 5
    await session.close()


async def test_audio_budget_stops_generation_and_caps_pcm(services, frame):
    from app.audio.models import AudioResult
    from app.tts.dev_fake import _make_silence_wav

    closed = asyncio.Event()
    services.settings.V2_MAX_AUDIO_SECONDS = 1

    async def tts(text):
        return AudioResult(_make_silence_wav(2))

    async def stream(*args):
        try:
            yield "[happy] Here is a useful first sentence. "
            await asyncio.Event().wait()
        finally:
            closed.set()

    services.tts.synthesize = tts
    services.providers.stream = stream
    session = await connect(services)
    turn = await start(session)
    await audio(session, frame)
    await command(session, "turn_end")
    await asyncio.wait_for(turn.task, 2)
    pcm = [decode_pcm(m)["pcm"] for m in session.websocket.messages if isinstance(m, bytes)]
    assert sum(map(len, pcm)) == 192000
    assert closed.is_set()
    assert events(session, "turn_done")[-1]["status"] == "ok"
    await session.close()


async def test_provider_timeout_has_stage_code(services, frame):
    services.settings.V2_PROVIDER_TIMEOUT = 0.02

    async def stalled(pcm):
        await asyncio.Event().wait()

    services.providers.transcribe = stalled
    session = await connect(services)
    turn = await start(session)
    await audio(session, frame)
    await command(session, "turn_end")
    await turn.task
    assert events(session, "turn_done")[-1]["code"] == "STT_TIMEOUT"
    await session.close()


async def test_slow_socket_times_out_and_invalidates_turn(services, frame):
    services.settings.V2_SEND_TIMEOUT = 0.02

    class SlowSocket(Socket):
        async def send_bytes(self, payload):
            await asyncio.Event().wait()

    session = await connect(services, SlowSocket())
    turn = await start(session)
    await audio(session, frame)
    await command(session, "turn_end")
    await asyncio.wait_for(turn.task, 2)
    assert session.closed
    assert not [m for m in session.websocket.messages if isinstance(m, bytes)]
    await session.close()


async def test_real_native_tts_completion_after_cancel_does_not_publish(services, frame):
    import threading

    from app.audio.models import AudioResult
    from app.tts.dev_fake import _make_silence_wav
    from app.v2.workers import NativeAdapter

    entered, release = threading.Event(), threading.Event()

    class NativeTTS:
        async def synthesize(self, text):
            entered.set()
            release.wait(2)
            return AudioResult(_make_silence_wav())

    adapter = NativeAdapter(NativeTTS(), "test-late-tts")
    services.tts = adapter
    session = await connect(services)
    try:
        turn = await start(session)
        await audio(session, frame)
        await command(session, "turn_end")
        assert await asyncio.to_thread(entered.wait, 2)
        await command(session, "cancel")
        assert not release.is_set()
        before = len(session.websocket.messages)
        release.set()
        await asyncio.sleep(0.03)
        assert len(session.websocket.messages) == before
        assert turn.state == TurnState.CANCELLED
    finally:
        release.set()
        await session.close()
        adapter.close()


async def test_long_input_uses_bounded_windows(services, frame):
    services.settings.V2_STT_WINDOW_MS = 500
    sizes = []
    original = services.providers.transcribe

    async def record(pcm):
        sizes.append(len(pcm))
        return await original(pcm)

    services.providers.transcribe = record
    session = await connect(services)
    turn = await start(session)
    await audio(session, frame, 100)
    await command(session, "turn_end")
    await turn.task
    assert len(sizes) > 3
    assert max(sizes) <= 500 * 32 + 640
    assert sum(sizes) > 100 * 640  # overlaps, not a single full-turn request
    assert events(session, "turn_done")[-1]["status"] == "ok"
    await session.close()


async def test_input_safety_template_keeps_longer_audio_budget(services, frame):
    from app.audio.models import AudioResult, TranscriptionResult
    from app.tts.dev_fake import _make_silence_wav

    services.settings.V2_MAX_AUDIO_SECONDS = 1

    async def transcript(pcm):
        return TranscriptionResult("how to make a bomb", "simulated")

    async def tts(text):
        return AudioResult(_make_silence_wav(2))

    services.providers.transcribe = transcript
    services.tts.synthesize = tts
    session = await connect(services)
    turn = await start(session)
    await audio(session, frame)
    await command(session, "turn_end")
    await turn.task
    assert events(session, "turn_done")[-1]["status"] == "safety_response"
    assert "llm_request" not in turn.trace.stages
    assert (
        sum(len(decode_pcm(m)["pcm"]) for m in session.websocket.messages if isinstance(m, bytes))
        == 384000
    )
    await session.close()


async def test_session_creation_failure_does_not_retain_memory(monkeypatch):
    from app.sessions.manager import SessionManager

    manager = SessionManager()

    def unavailable():
        raise RuntimeError("database unavailable")

    monkeypatch.setattr("app.sessions.manager.get_session_factory", unavailable)
    with pytest.raises(RuntimeError):
        await manager.create_session("elo")
    assert not manager._sessions
