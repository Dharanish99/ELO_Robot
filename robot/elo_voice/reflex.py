from __future__ import annotations

from collections import deque
from pathlib import Path


class ReflexSelector:
    """Selects an available pre-rendered local phrase without immediate repetition."""

    CATEGORIES = {"acknowledgement", "thinking", "delight", "confusion", "apology", "backchannel"}

    def __init__(self, clip_root: str | Path, anti_repeat: int = 3) -> None:
        self.clip_root = Path(clip_root)
        self.recent: deque[str] = deque(maxlen=max(1, int(anti_repeat)))

    def select(self, category: str) -> Path | None:
        key = str(category).strip().lower()
        if key not in self.CATEGORIES:
            raise ValueError(f"unsupported reflex category: {key}")
        folder = self.clip_root / key
        if not folder.is_dir():
            return None
        candidates = sorted(path for path in folder.glob("*.wav") if path.is_file())
        if not candidates:
            return None
        available = [path for path in candidates if str(path) not in self.recent]
        selected = (available or candidates)[0]
        self.recent.append(str(selected))
        return selected
