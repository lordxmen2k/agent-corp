"""Task store: load/save the company's tasks.json."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .task import Task, TaskState


class TaskStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._cache: dict[str, Task] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            for d in data.get("tasks", []):
                t = Task(
                    id=d["id"],
                    title=d["title"],
                    spec=d["spec"],
                    state=TaskState(d["state"]),
                    created_at=d["created_at"],
                    updated_at=d["updated_at"],
                    created_by=d["created_by"],
                    assigned_to=d.get("assigned_to"),
                    parent_id=d.get("parent_id"),
                    artifacts=d.get("artifacts", []),
                    cost_virtual=d.get("cost_virtual", 0.0),
                    cost_real=d.get("cost_real", 0.0),
                    revisions=d.get("revisions", 0),
                    notes=d.get("notes", []),
                    history=d.get("history", []),
                )
                self._cache[t.id] = t
        except Exception:
            self._cache = {}

    def _save(self) -> None:
        out = {"tasks": [self._serialize(t) for t in self._cache.values()]}
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    def _serialize(self, t: Task) -> dict[str, Any]:
        return {
            "id": t.id, "title": t.title, "spec": t.spec, "state": t.state.value,
            "created_at": t.created_at, "updated_at": t.updated_at,
            "created_by": t.created_by, "assigned_to": t.assigned_to,
            "parent_id": t.parent_id, "artifacts": t.artifacts,
            "cost_virtual": t.cost_virtual, "cost_real": t.cost_real,
            "revisions": t.revisions, "notes": t.notes, "history": t.history,
        }

    def get(self, task_id: str) -> Task | None:
        return self._cache.get(task_id)

    def all(self) -> list[Task]:
        return list(self._cache.values())

    def save(self, t: Task) -> None:
        self._cache[t.id] = t
        self._save()

    def retire(self, task_id: str) -> bool:
        t = self.get(task_id)
        if not t:
            return False
        t.transition(TaskState.RETIRED, by="OWNER", note="retired by user")
        self.save(t)
        return True
