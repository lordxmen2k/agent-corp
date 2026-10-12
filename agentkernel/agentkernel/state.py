"""JSON-on-disk state store.

Every agent writes state.json after every significant event. The bus
writes messages.jsonl continuously. Tasks writes tasks.json on mutation.
On container restart, agents load from disk and resume.
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any


class StateStore:
    def __init__(self, base: Path):
        self.base = Path(base)
        self.base.mkdir(parents=True, exist_ok=True)

    def path_for(self, key: str) -> Path:
        return self.base / f"{key}.json"

    def write(self, key: str, data: dict[str, Any]) -> None:
        tmp = self.path_for(key).with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path_for(key))

    def read(self, key: str, default: dict[str, Any] | None = None) -> dict[str, Any]:
        p = self.path_for(key)
        if not p.exists():
            return default or {}
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return default or {}

    def exists(self, key: str) -> bool:
        return self.path_for(key).exists()

    def list(self, prefix: str = "") -> list[str]:
        out: list[str] = []
        for p in self.base.glob(f"{prefix}*.json"):
            out.append(p.stem)
        return out
