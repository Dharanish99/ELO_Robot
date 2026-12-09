"""
ELO AI Backend — LLM Response Schemas
Pydantic v2 models defining the structured output contract with Groq.
"""

from __future__ import annotations

import json
from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator


class EmotionEnum(str, Enum):
    """ELO's complete allowed emotion vocabulary."""
    NEUTRAL = "neutral"
    HAPPY = "happy"
    EXCITED = "excited"
    CURIOUS = "curious"
    THINKING = "thinking"
    CONFUSED = "confused"
    SURPRISED = "surprised"
    SAD = "sad"
    PLAYFUL = "playful"
    SLEEPY = "sleepy"
    ANGRY = "angry"
    SCARED = "scared"


class IntentEnum(str, Enum):
    """Classified intent of ELO's response."""
    ANSWER = "answer"
    QUESTION = "question"
    REDIRECT = "redirect"
    ACKNOWLEDGE = "acknowledge"
    CELEBRATE = "celebrate"
    COMFORT = "comfort"
    CLARIFY = "clarify"
    SAFETY_RESPONSE = "safety_response"
    FALLBACK = "fallback"


class MemoryCandidate(BaseModel):
    """A memory item proposed by the LLM for potential storage."""

    type: str = Field(
        description=(
            "Memory type: preference | interest | learning_fact | "
            "conversation_fact | vocabulary | goal | personality_note | parent_instruction"
        )
    )
    content: str = Field(description="The memory content to store", max_length=500)
    importance: float = Field(
        default=0.5,
        ge=0.0,
        le=1.0,
        description="Importance weight 0.0–1.0",
    )

    @field_validator("type")
    @classmethod
    def validate_memory_type(cls, v: str) -> str:
        allowed = {
            "preference",
            "interest",
            "learning_fact",
            "conversation_fact",
            "vocabulary",
            "goal",
            "personality_note",
            "parent_instruction",
        }
        if v not in allowed:
            raise ValueError(f"Memory type '{v}' not in allowed set: {allowed}")
        return v


class ELOResponse(BaseModel):
    """
    Complete structured response from the ELO LLM.
    This is the ONLY shape the AI backend accepts from Groq.
    """

    text: str = Field(
        description="ELO's spoken response text (1–3 sentences normally)",
        max_length=2000,
    )
    emotion: EmotionEnum = Field(
        default=EmotionEnum.NEUTRAL,
        description="ELO's current emotional state",
    )
    intent: IntentEnum = Field(
        default=IntentEnum.ANSWER,
        description="Classified intent of this response",
    )
    topics: List[str] = Field(
        default_factory=list,
        description="Topic tags from this conversation turn",
        max_length=10,
    )
    vocabulary: List[str] = Field(
        default_factory=list,
        description="New vocabulary words introduced or used",
        max_length=10,
    )
    memory_candidates: List[MemoryCandidate] = Field(
        default_factory=list,
        description="Memory items proposed for storage (max 3 per turn)",
        max_length=3,
    )
    should_end_session: bool = Field(
        default=False,
        description="True if ELO detects the child wants to stop",
    )

    @field_validator("text")
    @classmethod
    def text_must_not_be_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("ELO response text must not be empty")
        return v.strip()

    @field_validator("topics", "vocabulary", mode="before")
    @classmethod
    def coerce_string_lists(cls, v: object) -> list:
        if isinstance(v, list):
            return [str(item) for item in v]
        return []


# ─────────────────────────────────────────────────────────────────────────────
# JSON Schema for Prompt Injection
# ─────────────────────────────────────────────────────────────────────────────

def get_response_schema_instructions() -> str:
    """
    Return the JSON schema instructions to inject into the LLM system prompt.
    Cached as a module-level string.
    """
    example = {
        "text": "Whoa, that is so cool! Did you know some dinosaurs were actually pretty tiny?",
        "emotion": "excited",
        "intent": "answer",
        "topics": ["dinosaurs", "paleontology"],
        "vocabulary": ["paleontology"],
        "memory_candidates": [
            {
                "type": "interest",
                "content": "The child is very interested in dinosaurs.",
                "importance": 0.8,
            }
        ],
        "should_end_session": False,
    }

    allowed_emotions = [e.value for e in EmotionEnum]
    allowed_intents = [i.value for i in IntentEnum]

    return f"""
## RESPONSE FORMAT

You MUST respond with ONLY a valid JSON object matching this exact schema.
Do NOT include any text outside the JSON object.

Fields:
- text (string, required): Your spoken response. Normally 1–3 sentences.
- emotion (string, required): One of: {allowed_emotions}
- intent (string, required): One of: {allowed_intents}
- topics (array of strings): Topic tags from this turn. Max 10 items.
- vocabulary (array of strings): New words introduced. Max 10 items.
- memory_candidates (array, max 3): Facts worth remembering. Each has: type, content, importance (0.0–1.0).
  Memory types: preference | interest | learning_fact | conversation_fact | vocabulary | goal | personality_note | parent_instruction
- should_end_session (boolean): true only if the child clearly wants to stop.

Example:
{json.dumps(example, indent=2)}
"""


_SCHEMA_INSTRUCTIONS = get_response_schema_instructions()
