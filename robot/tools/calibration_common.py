from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path


def validate_metadata(measured_at: str, hardware_identity: str, procedure: str,
                      operator: str, confidence: float, notes: str) -> dict:
    try:
        stamp = datetime.fromisoformat(str(measured_at).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("--measured-at must be an ISO-8601 timestamp") from exc
    if stamp.tzinfo is None:
        raise ValueError("--measured-at must include a timezone")
    if not hardware_identity.strip() or not procedure.strip() or not operator.strip() or not notes.strip():
        raise ValueError("hardware identity, procedure, operator and notes are required")
    confidence = float(confidence)
    if not 0.0 < confidence <= 1.0:
        raise ValueError("confidence must be in (0, 1]")
    return {"measured_at": stamp.isoformat(), "hardware_identity": hardware_identity.strip(),
            "procedure": procedure.strip(), "operator": operator.strip(),
            "confidence": confidence, "notes": notes.strip()}


def write_calibration(path: str | Path, values: dict, metadata: dict) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    lines = ["schema_version = 1", 'evidence = "measured"']
    for key, value in {**values, **metadata}.items():
        if isinstance(value, bool):
            rendered = "true" if value else "false"
        elif isinstance(value, (int, float)):
            rendered = repr(value)
        elif isinstance(value, (list, tuple)):
            parts = []
            for item in value:
                if isinstance(item, bool):
                    parts.append("true" if item else "false")
                elif isinstance(item, (int, float)):
                    parts.append(repr(item))
                else:
                    parts.append(json.dumps(str(item), ensure_ascii=False))
            rendered = "[" + ", ".join(parts) + "]"
        else:
            rendered = json.dumps(str(value), ensure_ascii=False)
        lines.append(f"{key} = {rendered}")
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
    temporary.replace(target)
    return target
