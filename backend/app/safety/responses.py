"""
ELO AI Backend — Safety Response Templates Loader
"""

from __future__ import annotations

import os
from typing import Optional

import yaml

from app.core.logging_setup import get_logger

logger = get_logger(__name__)

_DEFAULT_REFUSE = "I can't help with that one. What else is on your mind?"
_DEFAULT_EMERGENCY = (
    "Hey — please go talk to a trusted adult right now. You matter, and they can help."
)


class SafetyResponses:
    """Loads and serves static response templates from response_templates.yaml."""

    def __init__(self, knowledge_path: str) -> None:
        self.knowledge_path = knowledge_path
        self._templates: dict = {}

    def load(self) -> None:
        templates_file = os.path.join(self.knowledge_path, "response_templates.yaml")

        if not os.path.exists(templates_file):
            raise FileNotFoundError(f"Response templates file not found: {templates_file}")

        with open(templates_file, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)

        self._templates = data.get("templates", {})
        logger.info("Safety response templates loaded", count=len(self._templates))

    def get(self, template_key: Optional[str], is_emergency: bool = False) -> dict:
        """
        Return the template dict for the given key.
        Falls back to a safe default if the key is not found.
        """
        if template_key and template_key in self._templates:
            return self._templates[template_key]

        if is_emergency:
            return {"text": _DEFAULT_EMERGENCY, "emotion": "sad"}

        return {"text": _DEFAULT_REFUSE, "emotion": "neutral"}
