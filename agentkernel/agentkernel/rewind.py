"""Durable checkpoints of a job, and the rewind that goes back to one.

WHAT THIS IS
------------
``task_store`` already checkpoints a job in the sense that a CRASHED run
RESUMES: ``tasks.json`` and ``subtasks.json`` are rewritten on every
mutation, and the runtime reloads them on boot.  What the store cannot
do is go BACKWARDS.  There is no way to say "put this job back the way
it looked before the QC verdict, and run it again with a different
brief".

This module is the missing half:

* a CHECKPOINT -- a durable, NAMED snapshot of a job: the task record,
  its subtasks, the agents' kernel state and their histories, a
  monotonic sequence number and a timestamp;
* a REWIND -- restore the job to an earlier checkpoint and re-run it
  from there, optionally with DIFFERENT input (a new brief, a changed
  spec).

WHERE THE CHECKPOINTS LIVE
--------------------------
Inside the company's own volume, next to the job they belong to::

    <AGENT_CORP_DATA>/companies/<company_id>/checkpoints/<task_id>/cp-000001.json

The runtime and the control plane read the same volume, so a checkpoint
taken by the kernel is visible to the operator's API, and a checkpoint
can never be mixed up with another company's job.

THE RULES OF A REWIND
---------------------
1. NOTHING IS DESTROYED SILENTLY.  Before anything is restored, the
   PRESENT state of the job is itself checkpointed (label
   ``pre_rewind``).  The operator can always rewind forward again.

2. A REWIND GOES BACKWARDS.  The target checkpoint may not be NEWER
   than the job's current state (:func:`progress_rank`) -- unless it is
   a ``pre_rewind`` checkpoint, which by construction holds a state the
   job WAS in.  That is the way back the rewind promises, so it is not
   a way forward.  Rewinding to a checkpoint of a state the job has
   never reached is refused: that would invent history.

3. A LIVE JOB IS NOT REWOUND.  A job that is still in the live queue is
   refused (``job_is_live``): the runtime is writing to it right now,
   and restoring files under a running job is how a job gets
   corrupted.  The caller takes the job OUT OF THE LIVE QUEUE FIRST
   (the control plane retires the runtime job), and only then rewinds.

4. THE RESTORE IS ATOMIC.  Every file is staged next to its target, a
   journal is written, and only then are the files swapped in.  A crash
   leaves the job either fully at the old state or fully at the new
   one; the pending swap is completed by :meth:`CheckpointStore.recover`
   on the next load.
"""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from . import task_flow
from .task import Task, TaskState
from .task_store import TaskStore

log = logging.getLogger("agentkernel.rewind")

# ---- the layout ----

CHECKPOINTS_DIRNAME = "checkpoints"
JOURNAL_FILENAME = ".rewind-journal.json"
STAGE_SUFFIX = ".rewind-stage"
AGENTS_DIRNAME = "agents"

# The label of the checkpoint a rewind writes of the state it found.
PRE_REWIND_LABEL = "pre_rewind"

# The terminal outcomes are not on the task-flow ladder.  For a rewind
# they are the END of it: every live phase ranks below them.
_OUTCOME_RANK = 95

# The live agents of a company, so a checkpoint can snapshot the
# histories without every call site having to pass them in.
_AGENT_REGISTRY: dict[str, Mapping[str, Any]] = {}


# ---------------------------------------------------------------------------
# the ladder
# ---------------------------------------------------------------------------


def progress_rank(state: Any) -> int:
    """How far along the job ladder a state is.

    The ladder itself comes from :mod:`task_flow`, so there is ONE
    definition of the order.  The terminal outcomes -- declined,
    retired, failed -- are not on the ladder; they are its end, so they
    rank above every live phase.  A state nobody knows ranks -1.
    """
    try:
        s = state if isinstance(state, TaskState) else TaskState(str(state))
    except (ValueError, TypeError):
        return -1
    r = task_flow.rank(s)
    if r >= 0:
        return r
    if s in (TaskState.DECLINED, TaskState.RETIRED, TaskState.FAILED):
        return _OUTCOME_RANK
    return -1


# ---------------------------------------------------------------------------
# the checkpoint
# ---------------------------------------------------------------------------


@dataclass
class Checkpoint:
    """A durable snapshot of one job at one moment."""

    id: str
    task_id: str
    label: str = ""
    seq: int = 0
    created_at: float = 0.0
    reason: str = ""
    task: dict[str, Any] = field(default_factory=dict)
    subtasks: list[dict[str, Any]] = field(default_factory=list)
    agents: dict[str, dict[str, Any]] = field(default_factory=dict)
    job_input: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "task_id": self.task_id,
            "label": self.label,
            "seq": self.seq,
            "created_at": self.created_at,
            "reason": self.reason,
            "task": self.task,
            "subtasks": self.subtasks,
            "agents": self.agents,
            "job_input": self.job_input,
        }

    @staticmethod
    def from_dict(d: Mapping[str, Any]) -> "Checkpoint":
        return Checkpoint(
            id=str(d.get("id") or ""),
            task_id=str(d.get("task_id") or ""),
            label=str(d.get("label") or ""),
            seq=int(d.get("seq") or 0),
            created_at=float(d.get("created_at") or 0.0),
            reason=str(d.get("reason") or ""),
            task=dict(d.get("task") or {}),
            subtasks=list(d.get("subtasks") or []),
            agents=dict(d.get("agents") or {}),
            job_input=dict(d.get("job_input") or {}),
        )

    def summary(self) -> dict[str, Any]:
        """The short form the API returns. The payload (histories) stays
        on disk; a list of checkpoints is not a list of transcripts."""
        task = self.task or {}
        return {
            "id": self.id,
            "task_id": self.task_id,
            "label": self.label,
            "seq": self.seq,
            "created_at": self.created_at,
            "reason": self.reason,
            "state": task.get("state"),
            "title": task.get("title"),
            "subtask_count": len(self.subtasks or []),
            "roles": sorted((self.agents or {}).keys()),
        }


@dataclass
class RewindResult:
    """What a rewind did, or why it refused to."""

    ok: bool
    error: str = ""
    message: str = ""
    task: dict[str, Any] | None = None
    restored_from: str = ""
    pre_rewind_checkpoint: str = ""
    input: Any = None
    rerun: Any = None

    def summary(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "error": self.error,
            "message": self.message,
            "restored_from": self.restored_from,
            "pre_rewind_checkpoint": self.pre_rewind_checkpoint,
            "task": self.task,
            "input": self.input,
            "rerun": self.rerun,
        }


# ---------------------------------------------------------------------------
# the store
# ---------------------------------------------------------------------------


class CheckpointStore:
    """The checkpoints of every job of one company.

    ``base`` is ``<company volume>/checkpoints``.
    """

    def __init__(self, base: Path):
        self.base = Path(base)
        self.base.mkdir(parents=True, exist_ok=True)
        # A restore that was interrupted by a crash is finished here,
        # before anything reads the job.
        self.recover()

    # ---- paths ----

    def dir_for(self, task_id: str) -> Path:
        return self.base / _safe_name(task_id)

    def path_for(self, task_id: str, checkpoint_id: str) -> Path:
        return self.dir_for(task_id) / f"{_safe_name(checkpoint_id)}.json"

    @property
    def journal_path(self) -> Path:
        return self.base / JOURNAL_FILENAME

    # ---- taking a checkpoint ----

    def take(
        self,
        task: Any,
        subtasks: Sequence[Any] = (),
        agents: Mapping[str, dict[str, Any]] | None = None,
        *,
        label: str = "",
        reason: str = "",
        job_input: Mapping[str, Any] | None = None,
    ) -> Checkpoint:
        """Write a checkpoint of ``task`` and return it.

        ``task`` may be a :class:`Task` or its record; ``subtasks`` may
        be :class:`Subtask` objects or their records; ``agents`` is the
        already-snapshotted role -> state mapping (see
        :func:`snapshot_agents`).
        """
        record = _task_record(task)
        task_id = str(record.get("id") or "")
        if not task_id:
            raise ValueError("a checkpoint needs a task with an id")
        d = self.dir_for(task_id)
        d.mkdir(parents=True, exist_ok=True)
        seq = self._next_seq(task_id)
        cp_id = "cp-%06d" % seq
        payload = {
            "id": cp_id,
            "task_id": task_id,
            "label": str(label or ""),
            "seq": seq,
            "created_at": time.time(),
            "reason": str(reason or ""),
            "task": record,
            "subtasks": [_subtask_record(s) for s in (subtasks or ())],
            "agents": dict(agents or {}),
            "job_input": dict(job_input or {}),
        }
        _atomic_write_bytes(
            self.path_for(task_id, cp_id), _json_bytes(payload))
        return Checkpoint.from_dict(payload)

    def _next_seq(self, task_id: str) -> int:
        """The next sequence number for a job. Monotonic per job."""
        highest = 0
        for p in self.dir_for(task_id).glob("cp-*.json"):
            try:
                highest = max(highest, int(p.stem.split("-")[-1]))
            except ValueError:
                continue
        return highest + 1

    # ---- reading ----

    def list(self, task_id: str) -> list[Checkpoint]:
        """Every checkpoint of a job, oldest first."""
        out: list[Checkpoint] = []
        d = self.dir_for(task_id)
        if not d.is_dir():
            return out
        for p in sorted(d.glob("cp-*.json")):
            data = _read_json(p)
            if not isinstance(data, dict):
                continue
            try:
                out.append(Checkpoint.from_dict(data))
            except Exception:
                continue
        out.sort(key=lambda c: (c.seq, c.created_at))
        return out

    def get(self, task_id: str, checkpoint_id: str) -> Checkpoint | None:
        """One checkpoint of a job, or None."""
        if not checkpoint_id:
            return None
        data = _read_json(self.path_for(task_id, checkpoint_id))
        if not isinstance(data, dict):
            return None
        try:
            return Checkpoint.from_dict(data)
        except Exception:
            return None

    def latest(self, task_id: str) -> Checkpoint | None:
        cps = self.list(task_id)
        return cps[-1] if cps else None

    # ---- crash recovery ----

    def recover(self) -> list[str]:
        """Finish a restore that a crash interrupted.

        The journal is written BEFORE the files are swapped in, so a
        journal on disk means the restore was decided and has to be
        completed.  Every swap is a rename, so replaying it is safe.
        """
        return recover_journal(self.journal_path)


# ---------------------------------------------------------------------------
# the live agents
# ---------------------------------------------------------------------------


def register_agents(company_id: str, agents: Mapping[str, Any]) -> None:
    """Tell this module where a company's live agents are.

    The runtime calls this once, when the agents are spawned.  After
    that a checkpoint can snapshot the agents' histories without every
    call site having to pass them in.

    The mapping is kept AS IT IS, not copied: the runtime's agent
    dictionary grows as the roster is staffed, and a copy would freeze
    the registry at the agents that happened to exist at the time.
    """
    if not company_id:
        return
    _AGENT_REGISTRY[company_id] = agents


def registered_agents(company_id: str) -> Mapping[str, Any] | None:
    return _AGENT_REGISTRY.get(company_id)


def snapshot_agents(agents: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Snapshot the live agents: their kernel state and their histories.

    A checkpoint that does not carry the histories is a checkpoint of a
    job, not of the company working on it.  The history is what the
    agents say they have already done, and a rewind has to give it
    back to them.
    """
    out: dict[str, dict[str, Any]] = {}
    for role, agent in (agents or {}).items():
        out[str(role)] = snapshot_agent(agent)
    return out


def snapshot_agent(agent: Any) -> dict[str, Any]:
    """Snapshot ONE live agent."""
    state = getattr(agent, "state", None)
    history = getattr(agent, "history", None)
    task_state = getattr(agent, "_task_state", None)
    return {
        "state": dict(state) if isinstance(state, dict) else {},
        "history": list(history) if isinstance(history, list) else [],
        "task_state": (dict(task_state)
                       if isinstance(task_state, dict) else {}),
        "current_task_id": getattr(agent, "current_task_id", None),
        "current_subtask_id": getattr(agent, "current_subtask_id", None),
        "last_action": getattr(agent, "last_action", ""),
        "last_active_at": getattr(agent, "last_active_at", 0.0),
    }


def apply_to_agents(agents: Mapping[str, Any],
                     checkpoint: Checkpoint) -> list[str]:
    """Push a checkpoint's agent state back into the LIVE agents.

    The restore puts the state on disk (the durable half); this puts it
    back into the running agents (the live half).  The runtime calls it
    right after a rewind, so the agents continue from the checkpoint
    instead of from their own, newer, history.

    Returns the roles that were restored.
    """
    applied: list[str] = []
    for role, snap in (checkpoint.agents or {}).items():
        agent = (agents or {}).get(role)
        if agent is None:
            continue
        history = snap.get("history")
        if isinstance(history, list):
            agent.history = list(history)
        state = snap.get("state")
        if isinstance(state, dict):
            agent.state = dict(state)
        task_state = snap.get("task_state")
        if isinstance(task_state, dict) and hasattr(agent, "_task_state"):
            agent._task_state = {
                k: (dict(v) if isinstance(v, dict) else v)
                for k, v in task_state.items()
            }
        if snap.get("current_task_id") is not None:
            agent.current_task_id = snap["current_task_id"]
        if snap.get("current_subtask_id") is not None:
            agent.current_subtask_id = snap["current_subtask_id"]
        applied.append(role)
    return applied


def read_agent_states(company_root: Path) -> dict[str, dict[str, Any]]:
    """Read the kernel state the runtime persisted for each role.

    This is the fallback when the live agents are not reachable: the
    per-role state files the kernel writes on every checkpoint.
    """
    out: dict[str, dict[str, Any]] = {}
    d = Path(company_root) / AGENTS_DIRNAME
    if not d.is_dir():
        return out
    for p in sorted(d.glob("*.json")):
        data = _read_json(p)
        if isinstance(data, dict):
            out[p.stem] = data
    return out


# ---------------------------------------------------------------------------
# taking a checkpoint
# ---------------------------------------------------------------------------


def take_checkpoint(
    tasks: TaskStore,
    task_id: str,
    *,
    label: str = "",
    reason: str = "",
    company_id: str = "",
    agents: Mapping[str, Any] | None = None,
    store: CheckpointStore | None = None,
) -> Checkpoint | None:
    """Take a checkpoint of a job. THIS is the call the kernel makes.

    ``label`` is the name the operator sees: ``qc_verdict`` for the
    moment QC ruled, ``shipped`` for the moment the job went out.
    ``reason`` is the free text that explains it.

    Returns the checkpoint, or None when there is no such job -- a
    checkpoint of nothing is not a checkpoint.  It also returns None
    when the checkpoint could not be written: a checkpoint that fails
    must never break the job that was being checkpointed.
    """
    try:
        return _take_checkpoint(tasks, task_id, label=label, reason=reason,
                                company_id=company_id, agents=agents,
                                store=store)
    except Exception:  # noqa: BLE001
        log.exception("could not checkpoint the job %s", str(task_id)[:8])
        return None


def _take_checkpoint(tasks: TaskStore, task_id: str, *, label: str,
                     reason: str, company_id: str,
                     agents: Mapping[str, Any] | None,
                     store: CheckpointStore | None) -> Checkpoint | None:
    task = tasks.get(task_id)
    if task is None:
        return None
    company_root = tasks.path.parent
    if not company_id:
        company_id = company_root.name
    if store is None:
        store = CheckpointStore(company_root / CHECKPOINTS_DIRNAME)
    live = agents if agents is not None else registered_agents(company_id)
    if live:
        payload = snapshot_agents(live)
    else:
        payload = read_agent_states(company_root)
    spec = task.spec if isinstance(task.spec, dict) else {
        "brief": str(task.spec or "")}
    return store.take(
        task,
        tasks.all_subtasks(task_id),
        payload,
        label=label,
        reason=reason,
        job_input=spec,
    )


# ---------------------------------------------------------------------------
# the rewind
# ---------------------------------------------------------------------------


def rewind_job(
    store: CheckpointStore,
    tasks: TaskStore,
    task_id: str,
    checkpoint_id: str,
    *,
    new_input: Any = None,
    by: str = "operator",
    live: bool = False,
    agents: Mapping[str, Any] | None = None,
    runner: Callable[[Task, Any], Any] | None = None,
) -> RewindResult:
    """Restore a job to an earlier checkpoint and re-run it from there.

    ``new_input`` is the new brief (a string) or the changed spec (a
    dict).  It is folded into the restored job, so the re-run sees the
    new input.

    ``live`` says the job is still in the live queue.  A live job is
    refused: the runtime is writing to it right now.

    ``runner`` is called with the restored task and the effective input
    once the restore is done -- that is the re-run.  Without a runner
    the job is restored and waits for the runtime to pick it up.
    """
    target = store.get(task_id, checkpoint_id)
    if target is None:
        return RewindResult(
            ok=False, error="unknown_checkpoint",
            message=(f"there is no checkpoint '{checkpoint_id}' for job "
                     f"{task_id}"),
        )

    current = tasks.get(task_id)
    if current is None:
        return RewindResult(
            ok=False, error="unknown_task",
            message=f"there is no job {task_id} in this store",
        )

    # RULE 2: a rewind goes BACKWARDS.
    target_rank = progress_rank((target.task or {}).get("state"))
    now_rank = progress_rank(current.state)
    if target_rank > now_rank and not _is_a_way_back(target):
        return RewindResult(
            ok=False, error="not_a_rewind",
            message=(f"checkpoint {target.id} is NEWER than the job's "
                     f"current state ({(target.task or {}).get('state')} vs "
                     f"{current.state.value}); a rewind goes backwards"),
        )

    # RULE 3: a live job is not rewound.
    if live:
        return RewindResult(
            ok=False, error="job_is_live",
            message=("the job is still in the live queue; take it out of "
                     "the queue first, then rewind it"),
        )

    company_root = tasks.path.parent

    # RULE 1: the present state is kept, as a checkpoint of its own.
    live_agents = agents if agents is not None else registered_agents(
        company_root.name)
    pre_payload = (snapshot_agents(live_agents) if live_agents
                   else read_agent_states(company_root))
    pre = store.take(
        current,
        tasks.all_subtasks(task_id),
        pre_payload,
        label=PRE_REWIND_LABEL,
        reason=(f"the state of the job before it was rewound to "
                f"{target.id}"),
        job_input=(current.spec if isinstance(current.spec, dict) else {}),
    )

    files, restored = _restore_files(
        tasks, target, new_input=new_input, by=by, pre=pre)

    try:
        _apply_files(company_root, files, store.journal_path)
    except Exception as exc:  # noqa: BLE001
        return RewindResult(
            ok=False, error="restore_failed",
            message=f"the restore did not complete: {exc}",
            restored_from=target.id,
            pre_rewind_checkpoint=pre.id,
        )

    # The store's cache is now behind the disk.
    tasks.reload()

    restored_task = tasks.get(task_id)
    rerun: Any = None
    if runner is not None and restored_task is not None:
        rerun = runner(restored_task,
                       restored_task.spec if isinstance(restored_task.spec, dict)
                       else {})

    return RewindResult(
        ok=True,
        task=restored,
        restored_from=target.id,
        pre_rewind_checkpoint=pre.id,
        input=(restored or {}).get("spec"),
        rerun=rerun,
    )


def _is_a_way_back(checkpoint: Checkpoint) -> bool:
    """Is this checkpoint the state the job was in BEFORE a rewind?

    Such a checkpoint holds a state the job really was in, so going
    back to it is the undo the rewind promises -- not a way forward to
    a state the job never reached.
    """
    return str(checkpoint.label or "") == PRE_REWIND_LABEL


def apply_input(spec: Mapping[str, Any] | None, new_input: Any) -> dict[str, Any]:
    """Fold the operator's new input into a job's spec.

    A string is the new BRIEF.  A dict is a set of spec fields to
    replace (a changed spec).  Either way the result is the spec the
    job is re-run with.
    """
    out = dict(spec or {})
    if new_input is None:
        return out
    if isinstance(new_input, str):
        text = new_input.strip()
        if not text:
            return out
        out["brief"] = text
        return out
    if isinstance(new_input, Mapping):
        for k, v in new_input.items():
            out[str(k)] = v
        return out
    out["brief"] = str(new_input)
    return out


# ---------------------------------------------------------------------------
# finding a company
# ---------------------------------------------------------------------------


def find_company_root(base: Path | str, company_id: str) -> Path | None:
    """Find a company's volume inside a data root.

    The runtime writes to ``<AGENT_CORP_DATA>/companies/<company_id>``;
    the control plane has been seen with the company volume one level
    deeper (``<AGENT_CORP_DATA>/companies/companies/<company_id>``), so
    every known layout is tried and the one that already holds the
    company's own files wins.
    """
    root = Path(base)
    candidates = [
        root / company_id,
        root / "companies" / company_id,
        root / "companies" / "companies" / company_id,
    ]
    for c in candidates:
        if (c / "tasks.json").exists() or (c / "company.json").exists():
            return c
    for c in candidates:
        if c.is_dir():
            return c
    return None


# ---------------------------------------------------------------------------
# the restore, on disk
# ---------------------------------------------------------------------------


def _restore_files(
    tasks: TaskStore,
    target: Checkpoint,
    *,
    new_input: Any,
    by: str,
    pre: Checkpoint,
) -> tuple[dict[str, bytes], dict[str, Any]]:
    """Build the files that put the job back where it was.

    Nothing is written here -- the caller applies them atomically.
    """
    company_root = tasks.path.parent
    task_id = target.task_id
    now = time.time()

    raw = _read_json(tasks.path)
    if not isinstance(raw, dict):
        raw = {}
    records = list(raw.get("tasks") or [])
    current_record = next(
        (r for r in records if isinstance(r, dict) and r.get("id") == task_id),
        None,
    )

    restored = dict(target.task or {})
    restored["spec"] = apply_input(restored.get("spec"), new_input)
    restored["updated_at"] = now
    history = list(restored.get("history") or [])
    history.append({
        "at": now,
        "from": str((current_record or {}).get("state") or ""),
        "to": str(restored.get("state") or ""),
        "by": by,
        "note": (f"rewound to checkpoint {target.id}"
                 + (f" ({target.label})" if target.label else "")
                 + f"; the state before this rewind is checkpoint {pre.id}"),
    })
    restored["history"] = history

    if current_record is None:
        records.append(restored)
    else:
        records = [restored if (isinstance(r, dict) and r.get("id") == task_id)
                   else r for r in records]
    tasks_doc = dict(raw)
    tasks_doc["tasks"] = records

    sub_path = company_root / "subtasks.json"
    raw_sub = _read_json(sub_path)
    if not isinstance(raw_sub, dict):
        raw_sub = {}
    subs = list(raw_sub.get("subtasks") or [])
    kept = [s for s in subs
            if not (isinstance(s, dict) and s.get("parent_id") == task_id)]
    restored_subs = kept + [_restored_subtask(s, now) for s in (target.subtasks or [])]
    subs_doc = dict(raw_sub)
    subs_doc["subtasks"] = restored_subs

    files: dict[str, bytes] = {
        "tasks.json": _json_bytes(tasks_doc),
        "subtasks.json": _json_bytes(subs_doc),
    }
    for role, snap in (target.agents or {}).items():
        files[f"{AGENTS_DIRNAME}/{role}.json"] = _json_bytes({
            "role": role,
            "restored_at": now,
            "restored_from": target.id,
            **(snap if isinstance(snap, dict) else {}),
        })
    return files, restored


def _restored_subtask(record: Mapping[str, Any], now: float) -> dict[str, Any]:
    """A checkpointed subtask, stamped as restored NOW.

    The stamp is what tells the runtime's store that this record is
    newer than the one it has in memory, so it adopts the restored
    subtask instead of writing its own (older) copy back over it.
    """
    out = dict(record)
    out["updated_at"] = now
    return out


def _apply_files(company_root: Path,
                 files: Mapping[str, bytes],
                 journal_path: Path) -> None:
    """Swap a set of files in, atomically.

    Every file is written to a staging name NEXT to its target, then a
    journal names the pairs, then the pairs are renamed into place.  A
    crash before the journal is written leaves the old files alone; a
    crash during the renames leaves the journal behind, and the next
    :func:`recover_journal` finishes the job.  Either way the job is
    never half restored.
    """
    staged: list[tuple[Path, Path]] = []
    for rel, content in files.items():
        target = Path(company_root) / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        stage = target.with_name(target.name + STAGE_SUFFIX)
        stage.write_bytes(content)
        staged.append((stage, target))
    payload = {"files": [[str(s), str(t)] for s, t in staged],
               "at": time.time()}
    _atomic_write_bytes(journal_path, _json_bytes(payload))
    for stage, target in staged:
        os.replace(stage, target)
    try:
        journal_path.unlink()
    except OSError:
        pass


def recover_journal(journal_path: Path) -> list[str]:
    """Finish a restore that a crash interrupted.

    The journal is written BEFORE the files are swapped in, so a journal
    on disk means the restore was decided and has to be completed.  Each
    swap is a rename: if the staging file is gone, that swap is already
    done.
    """
    journal_path = Path(journal_path)
    if not journal_path.exists():
        return []
    payload = _read_json(journal_path)
    if not isinstance(payload, dict):
        payload = {}
    done: list[str] = []
    for pair in payload.get("files") or []:
        if not isinstance(pair, (list, tuple)) or len(pair) < 2:
            continue
        stage, target = Path(pair[0]), Path(pair[1])
        try:
            if stage.exists():
                os.replace(stage, target)
            done.append(str(target))
        except OSError:
            continue
    try:
        journal_path.unlink()
    except OSError:
        pass
    return done


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------


def _task_record(task: Any) -> dict[str, Any]:
    if isinstance(task, dict):
        return dict(task)
    serialize = getattr(task, "to_json", None)
    if callable(serialize):
        try:
            return json.loads(serialize())
        except Exception:
            pass
    if isinstance(task, Task):
        return TaskStore.serialize(task)
    return {}


def _subtask_record(subtask: Any) -> dict[str, Any]:
    if isinstance(subtask, dict):
        return dict(subtask)
    to_dict = getattr(subtask, "to_dict", None)
    if callable(to_dict):
        try:
            return dict(to_dict())
        except Exception:
            return {}
    return {}


def _safe_name(name: str) -> str:
    out = "".join(c if (c.isalnum() or c in "-_.") else "_" for c in str(name))
    return out or "unnamed"


def _json_bytes(doc: Any) -> bytes:
    return json.dumps(doc, ensure_ascii=False, indent=2,
                      default=str).encode("utf-8")


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _read_json(path: Path) -> Any:
    p = Path(path)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None
