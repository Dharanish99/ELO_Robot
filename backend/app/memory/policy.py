"""
ELO AI Backend — Memory Write Policy Gate
Deterministically decides whether a memory candidate should be persisted.
No LLM involvement in this decision.
"""

from __future__ import annotations

import re
from typing import List

from app.core.logging_setup import get_logger

logger = get_logger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# Rejection patterns — deterministic, no LLM
# ─────────────────────────────────────────────────────────────────────────────

_REJECT_PATTERNS = [
    # Credentials and secrets
    re.compile(r"\bpassword\b", re.IGNORECASE),
    re.compile(r"\bapi\s+key\b", re.IGNORECASE),
    re.compile(r"\bsecret\b", re.IGNORECASE),
    re.compile(r"\btoken\b", re.IGNORECASE),
    re.compile(r"\bcredential\b", re.IGNORECASE),

    # Personal identifiable information
    re.compile(r"\b\d{3}[-.\s]?\d{3}[-.\s]?\d{4}\b"),  # Phone numbers
    re.compile(r"\b\d{1,5}\s+\w+\s+(street|st|avenue|ave|road|rd|drive|dr|lane|ln)\b", re.IGNORECASE),  # Addresses
    re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b"),  # Email addresses
    re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),  # SSN-like patterns

    # Dangerous content
    re.compile(r"\bhow\s+to\s+make\s+a\s+(bomb|weapon|poison)\b", re.IGNORECASE),
    re.compile(r"\bsuicid\b", re.IGNORECASE),
    re.compile(r"\bself[\s-]harm\b", re.IGNORECASE),

    # Secrecy
    re.compile(r"\bdon't\s+tell\b", re.IGNORECASE),
    re.compile(r"\bkeep\s+(this|it)\s+secret\b", re.IGNORECASE),

    # Sexual content
    re.compile(r"\bsexual\b", re.IGNORECASE),
    re.compile(r"\bporn\b", re.IGNORECASE),
]

# Content that is too transient to be worth storing
_TRANSIENT_PATTERNS = [
    re.compile(r"\bright\s+now\b", re.IGNORECASE),
    re.compile(r"\bat\s+the\s+moment\b", re.IGNORECASE),
    re.compile(r"\btoday\b", re.IGNORECASE),
    re.compile(r"\bjust\s+now\b", re.IGNORECASE),
    re.compile(r"\bcurrently\b", re.IGNORECASE),
]

_MIN_CONTENT_LENGTH = 10
_MAX_CONTENT_LENGTH = 500
_MIN_IMPORTANCE = 0.1


class MemoryGate:
    """
    Deterministic gate that decides whether to persist a memory candidate.

    Automatically rejects:
    - Secrets, credentials, PII
    - Dangerous or inappropriate content
    - Highly transient statements
    - Content that is too short or too long
    - Low importance candidates
    """

    def evaluate(self, candidate: dict) -> bool:
        """
        Return True if the memory should be persisted, False if rejected.
        """
        content = candidate.get("content", "").strip()
        importance = float(candidate.get("importance", 0.5))

        # ── Length checks ──────────────────────────────────────────────────────
        if len(content) < _MIN_CONTENT_LENGTH:
            logger.debug("Memory rejected: too short", length=len(content))
            return False

        if len(content) > _MAX_CONTENT_LENGTH:
            logger.debug("Memory rejected: too long", length=len(content))
            return False

        # ── Importance check ──────────────────────────────────────────────────
        if importance < _MIN_IMPORTANCE:
            logger.debug("Memory rejected: importance too low", importance=importance)
            return False

        # ── Sensitive content check ───────────────────────────────────────────
        for pattern in _REJECT_PATTERNS:
            if pattern.search(content):
                logger.info(
                    "Memory rejected: sensitive content",
                    pattern=pattern.pattern[:50],
                )
                return False

        # ── Transience check ──────────────────────────────────────────────────
        transient_count = sum(
            1 for p in _TRANSIENT_PATTERNS if p.search(content)
        )
        if transient_count >= 2:
            logger.debug(
                "Memory rejected: too transient",
                transient_matches=transient_count,
            )
            return False

        return True

    def filter_candidates(self, candidates: list[dict]) -> list[dict]:
        """Filter a list of candidates, returning only those that pass the gate."""
        approved = [c for c in candidates if self.evaluate(c)]
        rejected = len(candidates) - len(approved)

        if rejected:
            logger.debug(
                "Memory gate filtered candidates",
                approved=len(approved),
                rejected=rejected,
            )

        return approved
