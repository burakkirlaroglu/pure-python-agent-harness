"""Durable history and JSON Lines audit log."""
import json
import os
from pathlib import Path
from datetime import datetime, timezone
from .text_safety import safe_data


def save_history(path: Path, messages: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(safe_data(messages), ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


def load_history(path: Path) -> list[dict]:
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("Geçersiz konuşma geçmişi.")
    return safe_data(data)


def audit(path: Path, event: str, **fields: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {"at": datetime.now(timezone.utc).isoformat(), "event": event, **fields}
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(safe_data(record), ensure_ascii=False) + "\n")
