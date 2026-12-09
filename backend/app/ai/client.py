"""
ELO AI Backend — Groq LLM Client
Handles all Groq API communication with structured JSON output.
Validates model availability at startup.
"""

from __future__ import annotations

import json
import time
from typing import Optional

from groq import AsyncGroq
from pydantic import ValidationError

from app.ai.schemas import ELOResponse, EmotionEnum, IntentEnum
from app.core.logging_setup import get_logger
from app.core.metrics import metrics

logger = get_logger(__name__)

# Deterministic fallback responses (infrastructure failures only)
_FALLBACK_RESPONSES = [
    "I'm having a tiny brain hiccup. Give me one second.",
    "Oops — my robot brain lost the thread there. Try that again.",
    "Hmm, I didn't quite catch that. Could you say it once more?",
]
_fallback_idx = 0


def _get_fallback_response() -> ELOResponse:
    """Return a cycling deterministic fallback response."""
    global _fallback_idx
    text = _FALLBACK_RESPONSES[_fallback_idx % len(_FALLBACK_RESPONSES)]
    _fallback_idx += 1
    return ELOResponse(
        text=text,
        emotion=EmotionEnum.CONFUSED,
        intent=IntentEnum.FALLBACK,
    )


class GroqClient:
    """
    Async Groq LLM client.

    Startup validation: checks that settings.GROQ_MODEL is available in the account.
    If the model is not found → raises RuntimeError with actionable message.
    """

    def __init__(self, api_key: str, model: str) -> None:
        self.model = model
        self._client = AsyncGroq(api_key=api_key, timeout=15.0)
        self._validated = False

    async def validate_model(self) -> None:
        """
        Check that the configured model is available in the Groq account.
        Raises RuntimeError if not found (actionable error, not silent).
        """
        logger.info("Validating Groq model availability", model=self.model)
        try:
            models_page = await self._client.models.list()
            available = {m.id for m in models_page.data}

            if self.model not in available:
                available_sorted = sorted(available)
                raise RuntimeError(
                    f"Groq model '{self.model}' is NOT available in your account.\n"
                    f"Available models: {available_sorted}\n"
                    f"To fix: update GROQ_MODEL in your .env file to one of the above models."
                )

            self._validated = True
            logger.info("Groq model validated", model=self.model)

        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(
                f"Failed to validate Groq model (API error): {exc}\n"
                f"Check GROQ_API_KEY and network connectivity."
            ) from exc

    async def complete(
        self,
        messages: list[dict],
        request_id: str = "",
    ) -> ELOResponse:
        """
        Send messages to Groq and parse the structured ELOResponse.
        Returns deterministic fallback if Groq fails.
        """
        t0 = time.monotonic()

        try:
            response = await self._client.chat.completions.create(
                model=self.model,
                messages=messages,
                response_format={"type": "json_object"},
                max_tokens=512,
                temperature=0.7,
            )

            latency_ms = (time.monotonic() - t0) * 1000
            metrics().record_latency("llm_latency_ms", latency_ms)
            metrics().increment("llm_calls")

            # Track token usage
            if response.usage:
                metrics().increment("llm_input_tokens", response.usage.prompt_tokens or 0)
                metrics().increment("llm_output_tokens", response.usage.completion_tokens or 0)

            raw_content = response.choices[0].message.content or ""

            # Parse and validate
            try:
                parsed_dict = json.loads(raw_content)
                if isinstance(parsed_dict, dict):
                    # Sanitize emotion
                    raw_emo = str(parsed_dict.get("emotion", "neutral")).strip().lower()
                    valid_emotions = {e.value for e in EmotionEnum}
                    parsed_dict["emotion"] = raw_emo if raw_emo in valid_emotions else "neutral"

                    # Sanitize intent
                    raw_intent = str(parsed_dict.get("intent", "answer")).strip().lower()
                    intent_map = {
                        "greeting": "acknowledge",
                        "greet": "acknowledge",
                        "chat": "answer",
                        "statement": "answer",
                        "inform": "answer",
                        "encourage": "celebrate",
                        "comforting": "comfort",
                        "questioning": "question",
                    }
                    valid_intents = {i.value for i in IntentEnum}
                    if raw_intent in intent_map:
                        parsed_dict["intent"] = intent_map[raw_intent]
                    elif raw_intent not in valid_intents:
                        parsed_dict["intent"] = "answer"
                    else:
                        parsed_dict["intent"] = raw_intent

                    # Sanitize memory_candidates
                    candidates = parsed_dict.get("memory_candidates")
                    if isinstance(candidates, list):
                        valid_types = {
                            "preference",
                            "interest",
                            "learning_fact",
                            "conversation_fact",
                            "vocabulary",
                            "goal",
                            "personality_note",
                            "parent_instruction",
                        }
                        sanitized_candidates = []
                        for c in candidates[:3]:
                            if isinstance(c, dict) and c.get("content"):
                                t = str(c.get("type", "conversation_fact")).strip().lower()
                                if t not in valid_types:
                                    t = "conversation_fact"
                                c["type"] = t
                                try:
                                    c["importance"] = max(0.0, min(1.0, float(c.get("importance", 0.5))))
                                except (ValueError, TypeError):
                                    c["importance"] = 0.5
                                sanitized_candidates.append(c)
                        parsed_dict["memory_candidates"] = sanitized_candidates

                elo_response = ELOResponse.model_validate(parsed_dict)

                logger.debug(
                    "Groq response parsed",
                    emotion=elo_response.emotion,
                    intent=elo_response.intent,
                    latency_ms=round(latency_ms, 1),
                    request_id=request_id,
                )
                return elo_response

            except (json.JSONDecodeError, ValidationError) as exc:
                logger.error(
                    "Groq response validation failed",
                    error=str(exc),
                    raw_content=raw_content[:200],
                    request_id=request_id,
                )
                metrics().increment("llm_parse_errors")
                return _get_fallback_response()

        except Exception as exc:
            latency_ms = (time.monotonic() - t0) * 1000
            logger.error(
                "Groq API call failed",
                error=str(exc),
                latency_ms=round(latency_ms, 1),
                request_id=request_id,
            )
            metrics().increment("llm_api_errors")
            return _get_fallback_response()

    @property
    def is_available(self) -> bool:
        return self._validated
