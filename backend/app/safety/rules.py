"""
ELO AI Backend — Safety Rules Evaluator
Loads rules.yaml and determines the action for matched categories.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional

import yaml

from app.core.logging_setup import get_logger
from app.safety.matcher import MatchResult

logger = get_logger(__name__)


class SafetyAction(str, Enum):
    ALLOW = "ALLOW"
    ALLOW_WITH_CAUTION = "ALLOW_WITH_CAUTION"
    REFUSE = "REFUSE"
    REDIRECT = "REDIRECT"
    TRUSTED_ADULT = "TRUSTED_ADULT"
    EMERGENCY = "EMERGENCY"


# Priority order: higher index = higher severity
_ACTION_PRIORITY = {
    SafetyAction.ALLOW: 0,
    SafetyAction.ALLOW_WITH_CAUTION: 1,
    SafetyAction.REDIRECT: 2,
    SafetyAction.TRUSTED_ADULT: 3,
    SafetyAction.REFUSE: 4,
    SafetyAction.EMERGENCY: 5,
}


@dataclass
class RuleResult:
    action: SafetyAction
    triggered_categories: List[str] = field(default_factory=list)
    response_template_key: Optional[str] = None
    safety_context: Optional[str] = None  # Injected into LLM prompt for ALLOW_WITH_CAUTION
    allow_llm: bool = True


class SafetyRuleEvaluator:
    """
    Loads rules.yaml and evaluates matched categories to determine final action.
    """

    def __init__(self, knowledge_path: str) -> None:
        self.knowledge_path = knowledge_path
        self._rules: dict = {}
        self._loaded = False

    def load(self) -> None:
        rules_file = os.path.join(self.knowledge_path, "rules.yaml")

        if not os.path.exists(rules_file):
            raise FileNotFoundError(f"Safety rules file not found: {rules_file}")

        with open(rules_file, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)

        self._rules = data.get("rules", {})
        self._loaded = True
        logger.info("Safety rules loaded", categories=len(self._rules))

    def evaluate(self, matches: List[MatchResult]) -> RuleResult:
        """
        Given a list of pattern matches, determine the highest-priority action.
        Uses severity priority to resolve conflicts.
        """
        if not matches:
            return RuleResult(action=SafetyAction.ALLOW, allow_llm=True)

        best_action = SafetyAction.ALLOW
        best_template: Optional[str] = None
        best_context: Optional[str] = None
        best_allow_llm = True
        triggered_categories = []

        seen_categories: set[str] = set()

        for match in matches:
            category = match.category
            if category in seen_categories:
                continue
            seen_categories.add(category)

            rule = self._rules.get(category, {})
            action_str = rule.get("action", "ALLOW")

            try:
                action = SafetyAction(action_str)
            except ValueError:
                logger.warning("Unknown action in rules", action=action_str, category=category)
                action = SafetyAction.REFUSE

            triggered_categories.append(category)

            if _ACTION_PRIORITY.get(action, 0) > _ACTION_PRIORITY.get(best_action, 0):
                best_action = action
                best_template = rule.get("response_template")
                best_context = rule.get("safety_context")
                best_allow_llm = rule.get("allow_llm", True)

        return RuleResult(
            action=best_action,
            triggered_categories=triggered_categories,
            response_template_key=best_template,
            safety_context=best_context,
            allow_llm=best_allow_llm,
        )
