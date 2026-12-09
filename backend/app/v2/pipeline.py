"""Overlapped LLM/clause TTS with fail-closed safety and post-speech metadata."""

from __future__ import annotations

import asyncio
from contextlib import aclosing

from app.ai.schemas import ELOResponse
from app.v2.audio import wav_to_pcm
from app.v2.parser import SpeechBudget, SpeechParser
from app.v2.prompt import build_prompt, route_model
from app.v2.protocol import PCM_CHUNK_BYTES, ProtocolError, TurnState, transition
from app.v2.recognition import recognize


class AudioBudgetReached(Exception):
    """Internal control signal: stop the producer and discard queued clauses."""


def check_output(services, text):
    response = ELOResponse(text=text)
    checked = services.output_safety.check(response)
    if checked.text != response.text:
        raise ProtocolError("SAFETY_REJECTED", "Generated speech was rejected")


async def speech(session, turn, transcript):
    services, settings = session.services, session.services.settings
    safety = services.input_safety.check(transcript)
    # Preserve approved emergency/refusal templates: a conversational six-second
    # cutoff could remove the actual trusted-adult recommendation.
    max_audio_seconds = 30.0 if not safety.allow_llm else settings.V2_MAX_AUDIO_SECONDS
    queue = asyncio.Queue(maxsize=2)
    budget = SpeechBudget(settings.V2_MAX_WORDS, settings.V2_MAX_CLAUSES, settings.V2_MAX_SENTENCES)
    spoken = []
    pending_action = None
    emotion = "neutral"
    safe_text = ""
    audio_seconds = 0.0

    async def produce():
        nonlocal pending_action, emotion, safe_text
        if not safety.allow_llm:
            if safety.safe_response is None:
                raise ProtocolError("SAFETY_REJECTED", "Input requires local safety response")
            emotion = safety.safe_response.emotion.value
            await session.emit(turn, "emotion", emotion=emotion)
            turn.trace.mark("emotion")
            # Safety templates retain their entire text, within the audio ceiling.
            text = safety.safe_response.text
            check_output(services, text)
            safe_text = text
            await queue.put(text)
        else:
            memories = []
            if settings.MEMORY_MAX_ITEMS and settings.MEMORY_MAX_CHARS:
                try:
                    async with asyncio.timeout(settings.V2_MEMORY_TIMEOUT):
                        memories = await services.memory_retrieval.retrieve_relevant(
                            transcript,
                            session.robot_id,
                            settings.MEMORY_MAX_ITEMS,
                            settings.MEMORY_MAX_CHARS,
                        )
                except Exception as exc:
                    turn.trace.mark("memory_retrieval_failed", exception=type(exc).__name__)
            messages = build_prompt(
                transcript,
                turn.pi_state,
                memories,
                list(session.history),
                settings,
                safety.safety_context,
            )
            model, reason = route_model(transcript, settings)
            turn.trace.mark("llm_request", model=model, reason=reason)
            turn.state = transition(turn.state, TurnState.LLM)
            parser = SpeechParser()

            async def consume(items):
                nonlocal pending_action, emotion, safe_text
                for item in items:
                    if item.kind == "emotion":
                        emotion = item.value
                        await session.emit(turn, "emotion", emotion=emotion)
                        turn.trace.mark("emotion")
                    elif item.kind == "action":
                        if item.value in turn.pi_state.can:
                            pending_action = item.value
                    elif item.kind == "clause":
                        # Check the full candidate BEFORE truncating at a budget.
                        check_output(services, (safe_text + " " + item.value).strip())
                        text = budget.take(item.value)
                        if text:
                            safe_text = (safe_text + " " + text).strip()
                            await queue.put(text)

            async with aclosing(services.providers.stream(messages, model, turn.trace)) as stream:
                async for chunk in stream:
                    turn.trace.mark("llm_ttft")
                    await consume(parser.feed(chunk))
                    if budget.exhausted:
                        turn.trace.mark("speech_budget")
                        break
                if not budget.exhausted:
                    await consume(parser.feed("", final=True))
            if not safe_text:
                raise ProtocolError("LLM_EMPTY", "Model produced no speech")
            check_output(services, safe_text)
            turn.trace.mark("llm_complete")
        await queue.put(None)

    async def synthesize():
        nonlocal audio_seconds
        index = 0
        while True:
            text = await queue.get()
            if text is None:
                break
            # If producer discovered a violation, TaskGroup cancels us before publication.
            check_output(services, safe_text)
            if audio_seconds >= max_audio_seconds:
                continue
            if turn.state != TurnState.SPEECH:
                turn.state = transition(turn.state, TurnState.SPEECH)
            turn.trace.mark("clause1")
            turn.trace.mark("tts_request")
            try:
                async with asyncio.timeout(settings.V2_PROVIDER_TIMEOUT):
                    result = await services.tts.synthesize(text)
            except TimeoutError as exc:
                raise ProtocolError("TTS_TIMEOUT", "Speech synthesis timed out") from exc
            if result.error or not result.audio_bytes:
                raise ProtocolError("TTS_FAILED", "Speech synthesis failed")
            pcm = wav_to_pcm(result.audio_bytes, max_audio_seconds - audio_seconds)
            check_output(services, safe_text)
            turn.trace.mark("tts1")
            await session.emit(turn, "clause", text=text, clause_index=index)
            for offset in range(0, len(pcm), PCM_CHUNK_BYTES):
                await session.emit_pcm(turn, index, pcm[offset : offset + PCM_CHUNK_BYTES])
                turn.trace.mark("pcm_tx")
                await asyncio.sleep(
                    0
                )  # allow receiver/cancel to run even on an immediately-ready socket
            audio_seconds += len(pcm) / 192000
            spoken.append(text)
            index += 1
            if audio_seconds >= max_audio_seconds:
                turn.trace.mark("audio_budget")
                raise AudioBudgetReached

    try:
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(produce())
            tasks.create_task(synthesize())
    except* AudioBudgetReached:
        # TaskGroup first closes generation and stops queued work.
        pass
    if not spoken:
        raise ProtocolError("TTS_EMPTY", "No speech audio was produced")
    check_output(services, safe_text)
    if pending_action:
        await session.emit(turn, "action", action=pending_action, request_only=True)
    turn.trace.mark("speech_complete", audio_seconds=round(audio_seconds, 3), clauses=len(spoken))
    return " ".join(spoken), emotion, safety.is_blocked


def first_error(exc):
    while isinstance(exc, BaseExceptionGroup):
        exc = exc.exceptions[0]
    return exc


async def run_turn(session, turn):
    try:
        async with asyncio.timeout(session.services.settings.V2_TURN_TIMEOUT):
            transcript = await recognize(session, turn)
            turn.state = transition(turn.state, TurnState.STT_FINAL)
            response, emotion, blocked = await speech(session, turn, transcript)
            await session.finish(turn, "turn_done", status="safety_response" if blocked else "ok")
            # Only completed, published turns acquire history or persistent side effects.
            if turn.state == TurnState.DONE and not session.closed:
                session.history.extend(
                    [
                        {"role": "user", "content": transcript},
                        {"role": "assistant", "content": response},
                    ]
                )
                session.schedule_metadata(turn, transcript, response, emotion, blocked)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        error = first_error(exc)
        code = (
            error.code
            if isinstance(error, ProtocolError)
            else "TURN_TIMEOUT"
            if isinstance(error, TimeoutError)
            else "TURN_FAILED"
        )
        turn.trace.mark("failure", exception=type(error).__name__, code=code)
        await session.finish(turn, "turn_done", status="error", code=code)
