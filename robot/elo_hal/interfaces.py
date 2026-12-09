from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class HardwareHealth:
    capability: str
    available: bool
    detail: str = ""


@runtime_checkable
class Capability(Protocol):
    def acquire(self) -> None: ...
    def release(self) -> None: ...
    def health(self) -> HardwareHealth: ...
    def close(self) -> None: ...
