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
        self._stamp = self._file_stamp()
        self._load()
        self._load_subtasks()
        self._reconcile_leaked_subtasks()

    # ---- another writer ----
    #
    # The control plane's REWIND writes the restored job straight to
    # disk -- that is what makes the restore atomic.  A runtime that
    # still holds the OLD state in memory would overwrite it on its
    # next save (it writes the WHOLE file), and the rewind would be
    # silently undone.  So the store checks the file before it writes,
    # and adopts the other writer's work.
    #
    # What it does NOT do is let the disk overwrite the memory: this
    # store is the single writer, and the disk is routinely STALE
    # (the watchdog reads a snapshot, the agent moves on).  Only a
    # record that is NEWER (by updated_at) wins, and only for a record
    # this store already knows about.

    def _file_stamp(self) -> tuple[int, int]:
        """(mtime, size) of tasks.json. Cheap "did somebody else write it?"."""
        try:
            st = self.path.stat()
        except OSError:
            return (0, 0)
        return (st.st_mtime_ns, st.st_size)

    def _disk_records(self) -> list[dict[str, Any]]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return []
        records = data.get("tasks") if isinstance(data, dict) else None
        return [r for r in (records or []) if isinstance(r, dict)]

    def _disk_subtask_records(self) -> list[dict[str, Any]]:
        try:
            data = json.loads(self._subtasks_path.read_text(encoding="utf-8"))
        except Exception:
            return []
        records = data.get("subtasks") if isinstance(data, dict) else None
        return [r for r in (records or []) if isinstance(r, dict)]

    def _merge_other_writers(self) -> None:
        """Adopt a write another process made to a job we know."""
        stamp = self._file_stamp()
        if stamp == self._stamp:
            return
        for rec in self._disk_records():
            known = self._cache.get(rec.get("id", ""))
            if known is None:
                continue
            if float(rec.get("updated_at") or 0.0) > float(known.updated_at or 0.0):
                self._cache[known.id] = self.deserialize(rec)
        for rec in self._disk_subtask_records():
            known = self._subtasks.get(rec.get("id", ""))
            if known is None:
                continue
            if float(rec.get("updated_at") or 0.0) > float(known.updated_at or 0.0):
                self._subtasks[known.id] = Subtask.from_dict(rec)
        self._stamp = stamp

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
                t = self.deserialize(d)
                self._cache[t.id] = t
        except Exception:
            self._cache = {}

    def reload(self) -> None:
        """Re-read tasks.json + subtasks.json from disk.

        The rewind writes the restored state straight to disk -- that is
        what makes the restore atomic -- so the store's in-memory cache
        has to be dropped and rebuilt from the file that is NOW on disk.
        The leaked-subtask reconcile is deliberately NOT run here: the
        restore put back exactly the subtasks the checkpoint held, and
        the next save() enforces the invariant again.
        """
        self._cache = {}
        self._subtasks = {}
        self._load()
        self._load_subtasks()
        self._stamp = self._file_stamp()

    def serialize(self, t: Task) -> dict[str, Any]:
        """The on-disk shape of a task.

        Public so the rewind can snapshot a job with the SAME shape the
        store writes -- one definition, so a checkpoint and a save can
        never drift apart.
        """
        return self._serialize(t)

    @staticmethod
    def deserialize(d: dict[str, Any]) -> Task:
        """Rebuild a task from its on-disk shape."""
        data = dict(d)
        return Task(
            id=data["id"],
            title=data["title"],
            spec=data.get("spec", {}),
            state=TaskState(data["state"]),
            created_at=data.get("created_at", 0.0),
            updated_at=data.get("updated_at", 0.0),
            created_by=data.get("created_by", "OWNER"),
            assigned_to=data.get("assigned_to"),
            parent_id=data.get("parent_id"),
            artifacts=data.get("artifacts", []),
            cost_virtual=data.get("cost_virtual", 0.0),
            cost_real=data.get("cost_real", 0.0),
            revisions=data.get("revisions", 0),
            notes=data.get("notes", []),
            history=data.get("history", []),
            deadline_at=data.get("deadline_at", 0.0),
            # v2.2.130: the job's paid-render count. A task written
            # before this field existed carries none, and 0 is the
            # honest answer for a job that has bought nothing.
            render_count=data.get("render_count", 0),
            # The job's kernel-takeover count. A task written before
            # this field existed carries none, and 0 is the honest
            # answer for a job the kernel has never taken over.
            takeover_count=data.get("takeover_count", 0),
            # v2.2.145: why this job is parked, and on whose account. A
            # task written before this field existed carries none, and
            # empty strings are the honest answer for a job that was
            # never parked.
            parked_provider=data.get("parked_provider", ""),
            parked_reason=data.get("parked_reason", ""),
            parked_at=data.get("parked_at", 0.0),
        )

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
            # The job's kernel-takeover count. It is written on EVERY
            # save, so the number survives the atomic temp-file +
            # replace round trip and the next boot.
            "takeover_count": getattr(t, "takeover_count", 0) or 0,
            # v2.2.145: the park marker. It is written on EVERY save, so
            # the reason and the provider survive the atomic
            # temp-file + replace round trip and the next boot -- which
            # is what lets a job that was parked during an outage
            # resume when the provider comes back.
            "parked_provider": getattr(t, "parked_provider", "") or "",
            "parked_reason": getattr(t, "parked_reason", "") or "",
            "parked_at": getattr(t, "parked_at", 0.0) or 0.0,
        }

    def get(self, task_id: str) -> Task | None:
        return self._cache.get(task_id)

    def all(self) -> list[Task]:
        return list(self._cache.values())

    def save(self, t: Task) -> None:
        self._merge_other_writers()
        known = self._cache.get(t.id)
        # A record another process wrote AFTER we read it (the control
        # plane's rewind) is newer, so it stands. Ours is based on a
        # state that no longer exists.
        if known is None or float(t.updated_at or 0.0) >= float(known.updated_at or 0.0):
            self._cache[t.id] = t
        effective = self._cache.get(t.id) or t
        self._close_open_subtasks(effective)
        self._save()
        self._stamp = self._file_stamp()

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

    # ---- the JOB's kernel-takeover count ----
    #
    # The agent is recreated every turn. The TASK is not. So a cap on
    # the takeovers a job may suffer has to be counted on the job, not
    # on the agent -- see ``budgets.max_job_takeovers``.

    def job_takeover_count(self, task_id: str) -> int:
        """How many KERNEL TAKEOVERS this JOB has suffered so far.

        0 for a task this store does not know. The count is read from
        the TASK, so a new agent, a new turn, or a whole new process
        reads the same number.
        """
        t = self.get(task_id)
        if t is None:
            return 0
        try:
            return max(0, int(getattr(t, "takeover_count", 0) or 0))
        except (TypeError, ValueError):
            return 0

    def reset_job_takeover(self, task_id: str) -> int:
        """Give the JOB a fresh rescue budget.

        v2.2.227. The budget exists so the kernel does not spend the
        customer's money redoing the SAME work for ever. A rescue that
        picks up work NOBODY was doing -- a declared file that no piece
        owns -- is not that, so the budget is refreshed and the job is
        allowed to try again.

        The count lives on the JOB, so the reset survives a new agent, a
        new turn and a whole new process.
        """
        t = self.get(task_id)
        if t is None:
            return 0
        try:
            t.takeover_count = 0
            self.save(t)
        except Exception:  # noqa: BLE001
            return 0
        return 0

    def record_job_takeover(self, task_id: str, count: int = 1) -> int:
        """Count ``count`` more KERNEL TAKEOVERS against this JOB, and
        persist it.

        Returns the job's new total. The number is written through
        ``save()``, so it survives the atomic write and the next boot:
        a turn that triggers a takeover cannot get a free one by being
        a new turn.

        An unknown task returns 0 -- there is no job to charge.
        """
        t = self.get(task_id)
        if t is None:
            return 0
        total = t.record_takeover(count)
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
        self._merge_other_writers()
        known = self._subtasks.get(s.id)
        if known is None or float(s.updated_at or 0.0) >= float(known.updated_at or 0.0):
            self._subtasks[s.id] = s
        self._save_subtasks()

    def all_finals_passed(self, parent_id: str) -> bool:
        """True iff every subtask with final=true (and not superseded) is passed."""
        finals = [s for s in self._subtasks.values()
                  if s.parent_id == parent_id and s.final and s.state != SubtaskState.SUPERSEDED]
        if not finals:
            return False
        return all(s.state == SubtaskState.PASSED for s in finals)
