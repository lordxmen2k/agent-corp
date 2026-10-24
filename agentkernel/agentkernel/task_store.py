"""Task store: load/save the company's tasks.json + subtasks.json."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .task import Subtask, SubtaskState, Task, TaskState


class TaskStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._cache: dict[str, Task] = {}
        self._subtasks: dict[str, Subtask] = {}
        self._subtasks_path = self.path.parent / "subtasks.json"
        self._load()
        self._load_subtasks()
        self._reconcile_leaked_subtasks()

    def _reconcile_leaked_subtasks(self) -> None:
        """Close subtasks that were left open by an OLDER kernel.

        The kernel that closes open subtasks when a task ends (see
        ``_close_open_subtasks``) did not exist when this store was
        written, so the store can arrive with subtasks still ``running``
        on a task that finished hours ago. The invariant is enforced on
        every save; this makes it true for the state that is ALREADY on
        disk, so the first boot after the upgrade cleans up the backlog.
        """
        closed = 0
        for t in self._cache.values():
            if t.state not in TaskState.terminal():
                continue
            for s in self._subtasks.values():
                if s.parent_id != t.id:
                    continue
                if s.state in SubtaskState.terminal():
                    continue
                s.transition(
                    SubtaskState.SUPERSEDED, by="kernel",
                    note=(f"the task reached {t.state.value}; this subtask will "
                          f"not be reviewed"),
                )
                closed += 1
        if closed:
            self._save_subtasks()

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
                    deadline_at=d.get("deadline_at", 0.0),
                    # v2.2.130: the job's paid-render count. A task
                    # written before this field existed carries none,
                    # and 0 is the honest answer for a job that has
                    # bought nothing.
                    render_count=d.get("render_count", 0),
                )
                self._cache[t.id] = t
        except Exception:
            self._cache = {}

    def _load_subtasks(self) -> None:
        if not self._subtasks_path.exists():
            return
        try:
            data = json.loads(self._subtasks_path.read_text(encoding="utf-8"))
            for d in data.get("subtasks", []):
                self._subtasks[d["id"]] = Subtask.from_dict(d)
        except Exception:
            self._subtasks = {}

    def _save(self) -> None:
        out = {"tasks": [self._serialize(t) for t in self._cache.values()]}
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    def _save_subtasks(self) -> None:
        out = {"subtasks": [s.to_dict() for s in self._subtasks.values()]}
        tmp = self._subtasks_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self._subtasks_path)

    def _serialize(self, t: Task) -> dict[str, Any]:
        return {
            "id": t.id, "title": t.title, "spec": t.spec, "state": t.state.value,
            "created_at": t.created_at, "updated_at": t.updated_at,
            "created_by": t.created_by, "assigned_to": t.assigned_to,
            "parent_id": t.parent_id, "artifacts": t.artifacts,
            "cost_virtual": t.cost_virtual, "cost_real": t.cost_real,
            "revisions": t.revisions, "notes": t.notes, "history": t.history,
            "deadline_at": t.deadline_at,
            # v2.2.130: the job's paid-render count. It is written on
            # EVERY save, so the number survives the atomic
            # temp-file + replace round trip and the next boot.
            "render_count": getattr(t, "render_count", 0) or 0,
        }

    def get(self, task_id: str) -> Task | None:
        return self._cache.get(task_id)

    def all(self) -> list[Task]:
        return list(self._cache.values())

    def save(self, t: Task) -> None:
        self._cache[t.id] = t
        self._close_open_subtasks(t)
        self._save()

    # ---- v2.2.130: the JOB's paid-render count ----
    #
    # The agent is recreated every turn. The TASK is not. So a cap on
    # the customer's money has to be counted on the job, not on the
    # agent -- see ``budgets.max_job_renders``.

    def job_render_count(self, task_id: str) -> int:
        """How many PAID RENDERS this JOB has bought so far.

        0 for a task this store does not know. The count is read from
        the TASK, so a new agent, a new turn, or a whole new process
        reads the same number.
        """
        t = self.get(task_id)
        if t is None:
            return 0
        try:
            return max(0, int(getattr(t, "render_count", 0) or 0))
        except (TypeError, ValueError):
            return 0

    def record_job_render(self, task_id: str, count: int = 1) -> int:
        """Count ``count`` more PAID RENDERS against this JOB, and
        persist it.

        Returns the job's new total. The number is written through
        ``save()``, so it survives the atomic write and the next boot:
        a turn that buys a render cannot get a free one by being a
        new turn.

        An unknown task returns 0 -- there is no job to charge.
        """
        t = self.get(task_id)
        if t is None:
            return 0
        total = t.record_render(count)
        self.save(t)
        return total

    def _close_open_subtasks(self, t: Task) -> None:
        """A FINISHED TASK HAS NO OPEN SUBTASKS.

        v2.2.39. A subtask that was still ``running`` (or ``in_qc``) when
        its task reached a terminal state used to stay that way FOREVER.
        The live company had accumulated 31 of them: work that will never
        be reviewed, still claiming a worker's attention, and a task
        record that contradicts itself -- one delivered task reported a
        final subtask that had been ``running`` for hours.

        The subtask is closed as ``superseded``: it was not rejected (that
        is ``failed``), it was replaced by the end of the task.

        This runs in ``save()`` because that is the one place every
        terminal transition passes through -- the CEO's ``delivered``,
        the operator's ``retire``, the deadline watchdog's ``declined``,
        and the kernel's own auto-deliver. Patching each call site
        separately is how a call site gets missed.
        """
        if t.state not in TaskState.terminal():
            return
        closed = False
        for s in self._subtasks.values():
            if s.parent_id != t.id:
                continue
            if s.state in SubtaskState.terminal():
                continue
            s.transition(
                SubtaskState.SUPERSEDED, by="kernel",
                note=(f"the task reached {t.state.value}; this subtask will "
                      f"not be reviewed"),
            )
            closed = True
        if closed:
            self._save_subtasks()

    def retire(self, task_id: str) -> bool:
        t = self.get(task_id)
        if not t:
            return False
        # force=True: retiring is an explicit operator action and must
        # work even on a task that already reached a terminal state.
        t.transition(TaskState.RETIRED, by="OWNER", note="retired by user",
                     force=True)
        self.save(t)
        return True

    # ---- v3: subtasks ----

    def all_subtasks(self, parent_id: str | None = None) -> list[Subtask]:
        subs = list(self._subtasks.values())
        if parent_id is not None:
            subs = [s for s in subs if s.parent_id == parent_id]
        return subs

    def get_subtask(self, subtask_id: str) -> Subtask | None:
        return self._subtasks.get(subtask_id)

    def save_subtask(self, s: Subtask) -> None:
        self._subtasks[s.id] = s
        self._save_subtasks()

    def all_finals_passed(self, parent_id: str) -> bool:
        """True iff every subtask with final=true (and not superseded) is passed."""
        finals = [s for s in self._subtasks.values()
                  if s.parent_id == parent_id and s.final and s.state != SubtaskState.SUPERSEDED]
        if not finals:
            return False
        return all(s.state == SubtaskState.PASSED for s in finals)
