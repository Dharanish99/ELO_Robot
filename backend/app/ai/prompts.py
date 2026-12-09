"""
ELO AI Backend — Dynamic Prompt Builder
Assembles the full system prompt for every request.
Static sections (identity, safety) are pre-built strings from persona.py.
Dynamic sections (memory, history, robot state) are injected fresh each call.
"""

from __future__ import annotations

from typing import List, Optional

from app.ai.persona import (
    ELO_IDENTITY,
    ELO_SAFETY_POLICY,
    format_conversation_history,
    format_memory_context,
)
from app.ai.schemas import _SCHEMA_INSTRUCTIONS
from app.core.state import RobotState


def build_prompt(
    user_message: str,
    recent_turns: List[dict],
    memories: List[dict],
    robot_state: Optional[RobotState] = None,
    interaction_state: Optional[str] = None,
    safety_context: Optional[str] = None,
) -> List[dict]:
    """
    Build the complete message list for the Groq API call.

    Assembles in order:
    1. Static ELO identity
    2. Static safety policy
    3. Current robot context
    4. Relevant memories (≤1500 chars)
    5. Recent conversation history
    6. Output schema instructions
    7. Current user message

    Returns: list of {"role": ..., "content": ...} dicts.
    """

    # ── 1. Build system prompt sections ───────────────────────────────────────
    system_parts = [ELO_IDENTITY, ELO_SAFETY_POLICY]

    # ── 2. Robot context ──────────────────────────────────────────────────────
    if robot_state is not None:
        robot_context = f"""## CURRENT ROBOT CONTEXT
{robot_state.to_context_string()}"""
        if interaction_state:
            robot_context += f"\nInteraction state: {interaction_state}"
        system_parts.append(robot_context)

    # ── 3. Safety context (if flagged by input safety engine) ─────────────────
    if safety_context:
        system_parts.append(f"## SAFETY NOTE FOR THIS TURN\n{safety_context}")

    # ── 4. Relevant memories ──────────────────────────────────────────────────
    if memories:
        memory_section = format_memory_context(memories)
        if memory_section:
            system_parts.append(memory_section)

    # ── 5. Output schema ──────────────────────────────────────────────────────
    system_parts.append(_SCHEMA_INSTRUCTIONS)

    system_content = "\n\n---\n\n".join(system_parts)

    # ── 6. Assemble messages ──────────────────────────────────────────────────
    messages: List[dict] = [
        {"role": "system", "content": system_content},
    ]

    # ── 7. Recent conversation history as alternating turns ───────────────────
    for turn in recent_turns:
        role = "user" if turn.get("speaker") == "child" else "assistant"
        text = turn.get("text", "")
        if text:
            messages.append({"role": role, "content": text})

    # ── 8. Current user message ───────────────────────────────────────────────
    messages.append({"role": "user", "content": user_message})

    return messages
