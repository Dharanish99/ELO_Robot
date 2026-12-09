"""V2 wire contract. Keep in sync with docs/PI_BACKEND_PROTOCOL_V2.md."""

from __future__ import annotations

import json
import struct
from enum import Enum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from app.ai.schemas import EmotionEnum

EMOTIONS = tuple(e.value for e in EmotionEnum)
ACTIONS = ("look:left", "look:right", "look:center", "nod", "spin_happy", "approach", "back_off")
INPUT_FRAME_BYTES = 640
PCM_CHUNK_BYTES = 3840  # 20 ms * 48000 * 2 channels * 2 bytes
PCM_HEADER = struct.Struct("!4s16s16sQII")


class ProtocolError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Hello(Message):
    type: Literal["hello"]
    protocol: Literal["2.0"]
    robot_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")


class State(Message):
    mood: str | None = Field(default=None, max_length=160)
    seeing: str | None = Field(default=None, max_length=160)
    doing: str | None = Field(default=None, max_length=80)
    session: str | None = Field(default=None, max_length=80)
    last_event: str | None = Field(default=None, max_length=160)
    can: list[str] = Field(default_factory=list, max_length=7)


class TurnMessage(Message):
    session_id: UUID
    turn_id: UUID


class TurnStart(TurnMessage):
    type: Literal["turn_start"]
    encoding: Literal["pcm_s16le"] = "pcm_s16le"
    sample_rate: Literal[16000] = 16000
    channels: Literal[1] = 1
    state: State = Field(default_factory=State)


class TurnEnd(TurnMessage):
    type: Literal["turn_end"]


class Cancel(TurnMessage):
    type: Literal["cancel"]
    reason: str = Field(default="barge_in", max_length=80)


class Ping(Message):
    type: Literal["ping"]


_ADAPTER = TypeAdapter(
    Annotated[Hello | TurnStart | TurnEnd | Cancel | Ping, Field(discriminator="type")]
)


def parse_message(raw: str):
    if len(raw.encode("utf-8")) > 4096:
        raise ProtocolError("MESSAGE_TOO_LARGE", "JSON messages must be at most 4096 bytes")
    try:
        # JSON-mode strict validation allows UUID strings, but not coerced integers.
        message = _ADAPTER.validate_json(raw)
        if isinstance(message, TurnStart) and any(x not in ACTIONS for x in message.state.can):
            raise ValueError("Unknown capability")
        return message
    except (ValueError, json.JSONDecodeError) as exc:
        raise ProtocolError("INVALID_MESSAGE", "Message does not match protocol 2.0") from exc


def encode_pcm(
    session_id: str, turn_id: str, epoch: int, seq: int, clause: int, pcm: bytes
) -> bytes:
    if not pcm or len(pcm) > PCM_CHUNK_BYTES or len(pcm) % 4:
        raise ValueError("PCM must contain 1..960 complete stereo samples")
    return (
        PCM_HEADER.pack(b"ELO2", UUID(session_id).bytes, UUID(turn_id).bytes, epoch, seq, clause)
        + pcm
    )


def decode_pcm(packet: bytes) -> dict:
    if len(packet) <= PCM_HEADER.size:
        raise ValueError("Truncated PCM packet")
    magic, session, turn, epoch, seq, clause = PCM_HEADER.unpack_from(packet)
    pcm = packet[PCM_HEADER.size :]
    if magic != b"ELO2" or len(pcm) > PCM_CHUNK_BYTES or len(pcm) % 4:
        raise ValueError("Invalid PCM packet")
    return dict(
        session_id=str(UUID(bytes=session)),
        turn_id=str(UUID(bytes=turn)),
        epoch=epoch,
        seq=seq,
        clause_index=clause,
        pcm=pcm,
    )


class TurnState(str, Enum):
    RECEIVING = "receiving"
    STT_FINAL = "stt_final"
    LLM = "llm_streaming"
    SPEECH = "speech_streaming"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"
    DONE = "done"
    FAILED = "failed"


TERMINAL = {TurnState.CANCELLED, TurnState.DONE, TurnState.FAILED}
_NEXT = {
    TurnState.RECEIVING: {TurnState.STT_FINAL},
    TurnState.STT_FINAL: {TurnState.LLM, TurnState.SPEECH},
    TurnState.LLM: {TurnState.SPEECH},
    TurnState.SPEECH: {TurnState.DONE},
    TurnState.CANCELLING: {TurnState.CANCELLED},
}


def transition(current: TurnState, target: TurnState) -> TurnState:
    if current in TERMINAL:
        raise ValueError("Terminal turns cannot transition")
    if target not in _NEXT.get(current, set()) and target not in {
        TurnState.CANCELLING,
        TurnState.FAILED,
    }:
        raise ValueError(f"Invalid transition {current} -> {target}")
    return target
