"""
ELO AI Backend — Robot / Physical State Models
The AI Backend receives state from the Pi; it never controls hardware.
"""

from __future__ import annotations

from enum import Enum


class PhysicalMode(str, Enum):
    STOPPED = "STOPPED"
    FOLLOWING = "FOLLOWING"
    SEARCHING = "SEARCHING"
    AVOIDING = "AVOIDING"
    INTERACTING = "INTERACTING"


class InteractionState(str, Enum):
    IDLE = "IDLE"
    LISTENING = "LISTENING"
    THINKING = "THINKING"
    SPEAKING = "SPEAKING"


class RobotState:
    """Live snapshot of the robot's physical and interaction state."""

    def __init__(self) -> None:
        self.physical_mode: PhysicalMode = PhysicalMode.STOPPED
        self.interaction_state: InteractionState = InteractionState.IDLE
        self.person_detected: bool = False
        self.target_acquired: bool = False
        self.obstacle_detected: bool = False

    def to_context_string(self) -> str:
        """Return a human-readable context string for prompt injection."""
        parts = [
            f"Physical mode: {self.physical_mode.value}",
            f"Interaction: {self.interaction_state.value}",
        ]
        if self.person_detected:
            parts.append("A person is detected nearby.")
        if self.obstacle_detected:
            parts.append("An obstacle is currently detected.")
        return " | ".join(parts)
