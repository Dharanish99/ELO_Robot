from __future__ import annotations

import json
import threading
from datetime import date
from pathlib import Path


class SettingsStore:
    def __init__(self, root: Path, daily_default: int, visibility_default: bool, muted_default: bool):
        self.path = root / "settings.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.data = {
            "dailyLimitMinutes": daily_default,
            "visibilityEnabled": visibility_default,
            "microphoneMuted": muted_default,
            "usageDate": date.today().isoformat(),
            "usedMinutes": 0.0,
        }
        self._load()

    def _load(self):
        with self.lock:
            try:
                obj = json.loads(self.path.read_text())
                self.data.update(obj)
            except Exception:
                self._save_locked()
            self._rollover_locked()

    def _save_locked(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2))
        tmp.replace(self.path)

    def _rollover_locked(self):
        today = date.today().isoformat()
        if self.data.get("usageDate") != today:
            self.data["usageDate"] = today
            self.data["usedMinutes"] = 0.0
            self._save_locked()

    def snapshot(self):
        with self.lock:
            self._rollover_locked()
            return dict(self.data)

    def set_limit(self, minutes: int):
        minutes = max(0, min(720, int(minutes)))
        with self.lock:
            self._rollover_locked()
            self.data["dailyLimitMinutes"] = minutes
            self._save_locked()
            return minutes

    def set_visibility(self, enabled: bool):
        with self.lock:
            self.data["visibilityEnabled"] = bool(enabled)
            self._save_locked()
            return bool(enabled)

    def set_microphone_muted(self, enabled: bool):
        with self.lock:
            self.data["microphoneMuted"] = bool(enabled)
            self._save_locked()
            return bool(enabled)

    def can_start(self, additional_minutes: float = 0.0) -> bool:
        with self.lock:
            self._rollover_locked()
            limit = float(self.data["dailyLimitMinutes"])
            if limit <= 0:
                return False
            return float(self.data["usedMinutes"]) + max(0.0, additional_minutes) < limit

    def add_usage(self, minutes: float):
        with self.lock:
            self._rollover_locked()
            self.data["usedMinutes"] = round(float(self.data.get("usedMinutes", 0.0)) + max(0.0, minutes), 3)
            self._save_locked()

    def remaining_minutes(self):
        with self.lock:
            self._rollover_locked()
            return max(0.0, float(self.data["dailyLimitMinutes"]) - float(self.data["usedMinutes"]))
