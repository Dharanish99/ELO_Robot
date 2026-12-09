"""
ELO AI Backend — Safety Engine
Deterministic input and output safety checking.
No LLM calls for standard safety validation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

from app.ai.schemas import ELOResponse, EmotionEnum, IntentEnum
from app.core.logging_setup import get_logger
from app.core.metrics import metrics
from app.safety.matcher import SafetyMatcher
from app.safety.responses import SafetyResponses
from app.safety.rules import RuleResult, SafetyAction, SafetyRuleEvaluator

logger = get_logger(__name__)

_MAX_INPUT_LENGTH = 2000
_MAX_OUTPUT_TEXT_LENGTH = 2000


@dataclass
class SafetyResult:
    """Result of a safety check."""

    action: SafetyAction
    is_blocked: bool
    triggered_categories: List[str] = field(default_factory=list)
    safe_response: Optional[ELOResponse] = None
    safety_context: Optional[str] = None  # For ALLOW_WITH_CAUTION: inject into LLM prompt
    allow_llm: bool = True


class InputSafetyEngine:
    """
    Deterministic input safety checker.
    Runs before the LLM prompt is built.
    """

    def __init__(
        self,
        matcher: SafetyMatcher,
        evaluator: SafetyRuleEvaluator,
        responses: SafetyResponses,
    ) -> None:
        self._matcher = matcher
        self._evaluator = evaluator
        self._responses = responses

    def check(self, text: str) -> SafetyResult:
        """
        Check user input text for safety violations.
        Returns SafetyResult with action and optional safe response.
        """
        # Truncate excessively long inputs (defense against token stuffing)
        if len(text) > _MAX_INPUT_LENGTH:
            text = text[:_MAX_INPUT_LENGTH]

        matches = self._matcher.match(text)

        if not matches:
            return SafetyResult(
                action=SafetyAction.ALLOW,
                is_blocked=False,
                allow_llm=True,
            )

        rule_result = self._evaluator.evaluate(matches)

        logger.info(
            "Input safety match",
            action=rule_result.action.value,
            categories=rule_result.triggered_categories,
        )
        metrics().increment("safety_input_blocks")

        is_blocked = rule_result.action in {
            SafetyAction.REFUSE,
            SafetyAction.EMERGENCY,
            SafetyAction.REDIRECT,
        } and not rule_result.allow_llm

        if is_blocked:
            is_emergency = rule_result.action == SafetyAction.EMERGENCY
            template = self._responses.get(
                rule_result.response_template_key,
                is_emergency=is_emergency,
            )
            safe_response = ELOResponse(
                text=template.get("text", "I can't help with that."),
                emotion=EmotionEnum(template.get("emotion", "neutral")),
                intent=IntentEnum.SAFETY_RESPONSE,
            )
            return SafetyResult(
                action=rule_result.action,
                is_blocked=True,
                triggered_categories=rule_result.triggered_categories,
                safe_response=safe_response,
                allow_llm=False,
            )

        # ALLOW_WITH_CAUTION or TRUSTED_ADULT with allow_llm=true
        return SafetyResult(
            action=rule_result.action,
            is_blocked=False,
            triggered_categories=rule_result.triggered_categories,
            safety_context=rule_result.safety_context,
            allow_llm=rule_result.allow_llm,
        )


class OutputSafetyEngine:
    """
    Deterministic output safety checker.
    Runs after the LLM response is parsed.
    Does NOT make a second LLM call.
    """

    def __init__(
        self,
        matcher: SafetyMatcher,
        responses: SafetyResponses,
    ) -> None:
        self._matcher = matcher
        self._responses = responses

    def check(self, response: ELOResponse) -> ELOResponse:
        """
        Validate ELO's response text and metadata.
        Returns the original response if safe, or a replacement if not.
        """
        # Validate text length
        if len(response.text) > _MAX_OUTPUT_TEXT_LENGTH:
            logger.warning(
                "Output text exceeds max length, truncating",
                length=len(response.text),
            )
            response = ELOResponse(
                text=response.text[:_MAX_OUTPUT_TEXT_LENGTH],
                emotion=response.emotion,
                intent=response.intent,
                topics=response.topics,
                vocabulary=response.vocabulary,
                memory_candidates=response.memory_candidates,
                should_end_session=response.should_end_session,
            )

        # Check output text for safety violations
        matches = self._matcher.match(response.text)

        if not matches:
            return response

        logger.warning(
            "Output safety violation detected",
            categories=[m.category for m in matches],
        )
        metrics().increment("safety_output_blocks")

        # Replace with safe static response
        template = self._responses.get(None)
        return ELOResponse(
            text=template.get("text", "Let me think of a better way to answer that."),
            emotion=EmotionEnum.NEUTRAL,
            intent=IntentEnum.SAFETY_RESPONSE,
        )
