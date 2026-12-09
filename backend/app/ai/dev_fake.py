"""
ELO AI Backend — DEV_MODE Fake Groq Client
Returns deterministic ELOResponse for testing without a real Groq API key.
NEVER used in production.
"""

from __future__ import annotations

from app.ai.schemas import ELOResponse, EmotionEnum, IntentEnum


class FakeGroqClient:
    """DEV_MODE only. Returns a deterministic ELOResponse."""

    def __init__(self) -> None:
        self._validated = True
        self.model = "fake-model"
        # Expose _client stub for report generator compatibility
        self._client = None

    async def validate_model(self) -> None:
        """No-op in DEV_MODE."""
        pass

    async def complete(
        self,
        messages: list[dict],
        request_id: str = "",
    ) -> ELOResponse:
        # Extract the last user message to give slightly dynamic response
        last_user = ""
        for m in reversed(messages):
            if m.get("role") == "user":
                last_user = m.get("content", "")
                break

        text = (
            f"Oh, that is a great question! My robot brain is actually buzzing with ideas about this one. "
            f"Tell me more — what made you curious about it?"
        )

        return ELOResponse(
            text=text,
            emotion=EmotionEnum.CURIOUS,
            intent=IntentEnum.QUESTION,
            topics=["general"],
            vocabulary=[],
            memory_candidates=[],
            should_end_session=False,
        )

    @property
    def is_available(self) -> bool:
        return True
