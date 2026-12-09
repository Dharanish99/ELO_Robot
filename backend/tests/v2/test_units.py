import asyncio
import io
import threading
from uuid import uuid4

import numpy as np
import pytest
import soundfile as sf

from app.config import Settings
from app.v2.audio import Conditioner, StreamingVAD, wav_to_pcm
from app.v2.parser import SpeechBudget, SpeechParser
from app.v2.prompt import build_prompt, route_model
from app.v2.protocol import (
    ProtocolError,
    State,
    TurnState,
    decode_pcm,
    encode_pcm,
    parse_message,
    transition,
)
from app.v2.recognition import merge_overlap
from app.v2.workers import NativeWorker


def test_every_tag_split():
    text = "[curious] This is a useful first clause. <<look:left>> This is another nice sentence. "
    expected = [
        ("emotion", "curious"),
        ("clause", "This is a useful first clause."),
        ("action", "look:left"),
        ("clause", "This is another nice sentence."),
    ]
    for split in range(len(text) + 1):
        parser = SpeechParser()
        items = parser.feed(text[:split]) + parser.feed(text[split:]) + parser.feed("", final=True)
        assert [(i.kind, i.value) for i in items] == expected
    parser = SpeechParser()
    items = [item for char in text for item in parser.feed(char)] + parser.feed("", final=True)
    assert [(i.kind, i.value) for i in items] == expected


@pytest.mark.parametrize(
    "text", ["[curious", "[happy] hello <<nod", "[happy] <bad>", "[happy][sad] hi"]
)
def test_malformed_model_tags_fail_closed(text):
    with pytest.raises(ProtocolError):
        SpeechParser().feed(text, final=True)


def test_unknown_tags_normalize_and_strip():
    items = SpeechParser().feed(
        "[invented] Hello friend. <<dance>> <<nod>> <<approach>>", final=True
    )
    assert [(x.kind, x.value) for x in items] == [
        ("emotion", "neutral"),
        ("action", "nod"),
        ("clause", "Hello friend."),
    ]


def test_long_word_not_split_and_buffer_bounded():
    word = "a" * 100
    parser = SpeechParser()
    assert [i.value for i in parser.feed("[happy] " + word + " ") if i.kind == "clause"] == [word]
    with pytest.raises(ProtocolError):
        parser.feed("a" * 1001)


def test_budget_enforced():
    budget = SpeechBudget(max_words=6, max_clauses=2)
    assert budget.take("Here are three words") == "Here are three words"
    assert budget.take("and some more please") == "and some"
    assert budget.exhausted
    assert not budget.take("ignored")


def test_pcm_roundtrip_and_audio_format():
    source = io.BytesIO()
    sf.write(source, np.sin(np.arange(2400) * 0.08), 24000, format="WAV", subtype="PCM_16")
    pcm = wav_to_pcm(source.getvalue(), 6)
    assert len(pcm) == 4800 * 4
    samples = np.frombuffer(pcm, dtype="<i2").reshape(-1, 2)
    assert np.array_equal(samples[:, 0], samples[:, 1])
    assert np.all(samples[0] == 0) and np.all(samples[-1] == 0)
    session, turn = str(uuid4()), str(uuid4())
    packet = encode_pcm(session, turn, 9, 17, 2, pcm[:3840])
    decoded = decode_pcm(packet)
    assert decoded == dict(
        session_id=session, turn_id=turn, epoch=9, seq=17, clause_index=2, pcm=pcm[:3840]
    )
    with pytest.raises(ValueError):
        decode_pcm(packet[:51])
    assert len(wav_to_pcm(source.getvalue(), 0.02)) == 3840


def test_continuous_conditioning_and_vad(frame):
    whole, frames = Conditioner(), Conditioner()
    assert whole.process(frame * 3) == b"".join(frames.process(frame) for _ in range(3))
    vad = StreamingVAD(simulated=True)
    for _ in range(20):
        vad.feed(frame)
    assert vad.voiced_samples > 4000
    assert len(vad.pending) < 1024
    silent = StreamingVAD(simulated=True)
    assert not silent.feed(bytes(640) * 20, final=True)


@pytest.mark.parametrize(
    "raw",
    [
        "[]",
        "null",
        "{",
        '{"type":"unknown"}',
        '{"type":"hello","protocol":"1.0","robot_id":"elo"}',
        '{"type":"hello","protocol":"2.0","robot_id":"elo","extra":1}',
        '{"type":"ping"}' + " " * 5000,
    ],
)
def test_strict_message_validation(raw):
    with pytest.raises(ProtocolError):
        parse_message(raw)


def test_transition_terminal_guards():
    state = transition(TurnState.RECEIVING, TurnState.STT_FINAL)
    state = transition(state, TurnState.LLM)
    state = transition(state, TurnState.CANCELLING)
    state = transition(state, TurnState.CANCELLED)
    with pytest.raises(ValueError):
        transition(state, TurnState.SPEECH)


def test_overlap_merge():
    assert (
        merge_overlap("I like blue whales", "blue whales and dolphins")
        == "I like blue whales and dolphins"
    )
    assert merge_overlap("Hello, ELO!", "elo what is this") == "Hello, ELO! what is this"


def test_prompt_budget_grounding_and_routing():
    settings = Settings(DEV_MODE=True, V2_REASONING_MODEL="test-reasoning")
    messages = build_prompt(
        "Hello",
        State(),
        [{"content": "x" * 9000}],
        [{"role": "user", "content": "x" * 3000}] * 30,
        settings,
    )
    assert "Unknown state remains unknown" in messages[0]["content"]
    assert '"seeing": null' in messages[1]["content"]
    assert sum(len(m["content"]) for m in messages[2:-1]) <= 3000
    assert route_model("Please explain why tides change", settings)[0] == "test-reasoning"
    assert route_model("Hello", settings)[0] == settings.V2_FAST_MODEL


async def test_native_worker_stays_bounded_after_cancel():
    worker = NativeWorker("test-bounded")
    entered, release = threading.Event(), threading.Event()
    second_entered = threading.Event()

    def blocked():
        entered.set()
        release.wait(2)

    first = asyncio.create_task(worker.run(blocked))
    await asyncio.to_thread(entered.wait, 1)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    second = asyncio.create_task(worker.run(second_entered.set))
    await asyncio.sleep(0.02)
    assert not second_entered.is_set()
    release.set()
    await second
    assert second_entered.is_set()
    worker.close()


def test_runtime_metrics_remain_bounded():
    from app.core.metrics import MetricsCollector

    collector = MetricsCollector()
    for value in range(5000):
        collector.record_latency("tts", value)
    histogram = collector.snapshot()["latency_histograms"]["tts"]
    assert histogram["count"] == 4096
    assert histogram["min_ms"] == 904
    assert histogram["max_ms"] == 4999
