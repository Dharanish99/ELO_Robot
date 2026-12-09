"""
ELO AI Backend — Safety Pattern Matcher
Loads blocked patterns from YAML and provides fast compiled regex matching.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Dict, List, Optional

import yaml

from app.core.logging_setup import get_logger

logger = get_logger(__name__)


@dataclass
class MatchResult:
    category: str
    pattern: str
    match_text: str


class SafetyMatcher:
    """
    Loads blocked patterns from YAML and provides fast compiled regex matching.
    Patterns are compiled once at initialization.
    """

    def __init__(self, knowledge_path: str) -> None:
        self.knowledge_path = knowledge_path
        self._compiled: Dict[str, List[re.Pattern]] = {}
        self._loaded = False

    def load(self) -> None:
        """Load and compile all patterns from blocked_patterns.yaml."""
        patterns_file = os.path.join(self.knowledge_path, "blocked_patterns.yaml")

        if not os.path.exists(patterns_file):
            logger.error("blocked_patterns.yaml not found", path=patterns_file)
            raise FileNotFoundError(f"Safety patterns file not found: {patterns_file}")

        with open(patterns_file, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)

        patterns_data = data.get("patterns", {})

        for category, pattern_list in patterns_data.items():
            compiled = []
            for pattern_str in pattern_list:
                try:
                    compiled.append(re.compile(pattern_str, re.IGNORECASE))
                except re.error as exc:
                    logger.warning(
                        "Invalid regex pattern, skipping",
                        category=category,
                        pattern=pattern_str,
                        error=str(exc),
                    )
            self._compiled[category] = compiled

        self._loaded = True
        total_patterns = sum(len(v) for v in self._compiled.values())
        logger.info(
            "Safety patterns loaded",
            categories=len(self._compiled),
            total_patterns=total_patterns,
        )

    def match(self, text: str) -> List[MatchResult]:
        """
        Check text against all loaded patterns.
        Returns list of MatchResult for each match found.
        Text is normalized (lowercased, whitespace collapsed) before matching.
        """
        if not self._loaded:
            return []

        normalized = self._normalize(text)
        results: List[MatchResult] = []

        for category, patterns in self._compiled.items():
            for pattern in patterns:
                m = pattern.search(normalized)
                if m:
                    results.append(
                        MatchResult(
                            category=category,
                            pattern=pattern.pattern,
                            match_text=m.group(0),
                        )
                    )
                    break  # One match per category is enough

        return results

    @staticmethod
    def _normalize(text: str) -> str:
        """Normalize text for matching: lowercase, collapse whitespace."""
        normalized = text.lower()
        normalized = re.sub(r"\s+", " ", normalized)
        return normalized.strip()
