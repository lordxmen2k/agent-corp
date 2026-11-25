"""Task state machine.

A Task is the unit of work that flows through the company. The state
machine is the contract every agent and watchdog has to honor.

A Subtask is a piece of work assigned to a single worker role by the
COO. Subtasks form a graph via `depends_on`; a subtask with no deps
starts `ready`, otherwise `blocked`. Subtasks are reviewed by QC, and
the ones marked `final=true` are the ones the CEO ships.
"""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class TaskState(str, Enum):
    SUBMITTED = "submitted"
    QUOTING = "quoting"
    QUOTED = "quoted"
    AWAITING_USER_APPROVAL = "awaiting_user_approval"
    # v2.2.145: the job is PARKED on the provider's plan limit.
    #
    # It is NOT "awaiting_user_approval": nobody has to decide anything.
    # The model's provider account hit a periodic limit (HTTP 402, "the
    # Token Plan usage limit has been reached"), the key comes back on
    # its own, and the kernel resumes the job when it does. Ending the
    # job here -- which is what v2.2.144 did -- killed work that had
    # nothing wrong with it except a window that had not reset yet.
    #
    # It is not terminal: the job can still ship.
    PARKED = "parked"
    SALES_REVIEW = "sales_review"
    COO_ASSIGNED = "coo_assigned"
    IN_PROGRESS = "in_progress"
    QC_REVIEW = "qc_review"
    CUSTOMER_SIM = "customer_sim"
    CEO_REVIEW = "ceo_review"
    DELIVERED = "delivered"
    DECLINED = "declined"
    RETIRED = "retired"
    FAILED = "failed"

    @classmethod
    def terminal(cls) -> set["TaskState"]:
        return {cls.DELIVERED, cls.DECLINED, cls.RETIRED, cls.FAILED}


# Which states pass which gates and which bounce back to COO_ASSIGNED.
GATE_STATES: dict[TaskState, bool] = {
    TaskState.SALES_REVIEW: True,
    TaskState.QC_REVIEW: True,
    TaskState.CUSTOMER_SIM: True,
}


@dataclass
class Task:
    id: str
    title: str
    spec: dict[str, Any]               # job description, requirements, files
    state: TaskState
    created_at: float
    updated_at: float
    created_by: str                    # role or OWNER
    assigned_to: str | None = None
    parent_id: str | None = None
    artifacts: list[str] = field(default_factory=list)   # produced file paths
    cost_virtual: float = 0.0          # credits consumed
    cost_real: float = 0.0             # human-equivalent estimate (USD)
    revisions: int = 0                 # times a watchdog kicked it back
    notes: list[dict[str, Any]] = field(default_factory=list)
    history: list[dict[str, Any]] = field(default_factory=list)  # state transitions
    # v3.1: per-job deadline. Absolute timestamp (time.time()).
    # 0.0 means "no deadline." The kernel auto-declines if past.
    deadline_at: float = 0.0
    # v2.2.130: the number of PAID RENDERS this JOB has bought.
    #
    # A cap that resets every turn is not a cap. The agent is
    # recreated every turn; the TASK is not. The live Marigold Press
    # cover job bought TWENTY-FOUR paid renders for ONE cover because
    # the replacement counter was reset at the START OF EVERY TURN.
    #
    # So the counter lives on the TASK, because the task IS the job,
    # and it is persisted with it (see ``task_store``). The policy --
    # how many renders a job may buy -- lives in ``budgets``.
    render_count: int = 0
    # The number of KERNEL TAKEOVERS this JOB has paid for.
    #
    # A takeover is the kernel finishing a job the agent stopped
    # working on. It is a rescue, and a rescue that repeats for ever on
    # the same job is not a rescue -- it is the loop the live
    # force-progress incident produced: a subtask that was already
    # PASSED and settled was taken over again and again, because the
    # gate's iteration counter never reset.
    #
    # The same rule as the render count: the counter lives on the TASK,
    # because the task IS the job and the agent is recreated every
    # turn. The policy -- how many takeovers a job may suffer -- lives
    # in ``budgets``.
    takeover_count: int = 0
    # v2.2.145: WHY this job is parked, and on WHOSE account.
    #
    # The job folder is the deliverable, and the state lives on the
    # TASK because the task IS the job: the fields are persisted with
    # it (``task_store``), so a company that restarts mid-outage still
    # knows which provider to wait for.
    #
    # ``parked_provider`` is the provider whose window was exhausted.
    # The kernel resumes the job when that provider answers again --
    # and only then, because a timer is not evidence.
    parked_provider: str = ""
    parked_reason: str = ""
    parked_at: float = 0.0
    # v2.2.310: WHERE THE PARK INTERRUPTED THE JOB.
    #
    # The park is a PAUSE, not a restart. The state the job was in when
    # the provider's window closed is the state it comes back to, so the
    # work that was in flight continues instead of beginning again.
    #
    # Live proof -- the customer's LumiGreet job (44c4247c), 2026-11-21.
    # The job was IN_PROGRESS with twenty pieces running when the
    # provider answered HTTP 402. The resume put it back to "submitted",
    # which is the state of a job that has never started: the delivery
    # gate skipped it for ever ("the plan has not been submitted, so
    # nothing in the job folder is a deliverable yet"), the twenty
    # running pieces were never re-dispatched, and every agent sat in
    # "inbox timeout (qsize=0)" while the job held fifteen of its
    # twenty-eight files. The job could neither ship nor finish.
    #
    # So the park REMEMBERS where it interrupted the job, and the resume
    # puts the job back THERE.
    parked_from_state: str = ""

    @staticmethod
    def new(title: str, spec: dict[str, Any], created_by: str) -> "Task":
        now = time.time()
        return Task(
            id=str(uuid.uuid4()),
            title=title,
            spec=spec,
            state=TaskState.SUBMITTED,
            created_at=now,
            updated_at=now,
            created_by=created_by,
        )

    def transition(self, new_state: TaskState, by: str, note: str = "",
                   force: bool = False) -> bool:
        """Move the task to ``new_state``.

        v2.2.8: a TERMINAL task does not move back. Delivery is a
        promise to the client; a later update_task from a confused agent
        must not silently un-deliver it.

        Live symptom: the auto-deliver watchdog marked a task DELIVERED
        while the job was still running, and the next update_task from
        the live flow put it back to "quoting" -- the dashboard flapped
        between delivered and in-progress.

        ``force=True`` is for the explicit operator paths (the retire
        endpoint and the manual set_task_state endpoint), which are
        allowed to override a terminal state.
        """
        old = self.state
        if (not force and old in TaskState.terminal()
                and new_state != old):
            self.history.append({
                "at": time.time(),
                "from": old.value,
                "to": new_state.value,
                "by": by,
                "note": f"REJECTED: {note}" if note else
                        "REJECTED: task is terminal",
            })
            return False
        self.state = new_state
        self.updated_at = time.time()
        self.history.append({
            "at": self.updated_at,
            "from": old.value,
            "to": new_state.value,
            "by": by,
            "note": note,
        })
        return True

    def add_note(self, by: str, text: str) -> None:
        self.notes.append({
            "at": time.time(),
            "by": by,
            "text": text,
        })

    def record_render(self, count: int = 1) -> int:
        """Count ``count`` more PAID RENDERS against this job.

        Returns the job's new total. One render is one artifact the
        CUSTOMER pays for, so the number belongs to the job and not to
        the turn that happened to produce it.

        The caller persists the task (see ``TaskStore.record_job_render``)
        -- this method only counts.
        """
        try:
            step = max(0, int(count))
        except (TypeError, ValueError):
            step = 0
        self.render_count = max(0, int(self.render_count or 0)) + step
        self.updated_at = time.time()
        return self.render_count

    def record_takeover(self, count: int = 1) -> int:
        """Count ``count`` more KERNEL TAKEOVERS against this job.

        Returns the job's new total. A takeover is the kernel finishing
        a job the agent stopped working on, so the number belongs to
        the job and not to the turn that happened to trigger it.

        The caller persists the task (see
        ``TaskStore.record_job_takeover``) -- this method only counts.
        """
        try:
            step = max(0, int(count))
        except (TypeError, ValueError):
            step = 0
        self.takeover_count = max(0, int(self.takeover_count or 0)) + step
        self.updated_at = time.time()
        return self.takeover_count

    def to_json(self) -> str:
        d = asdict(self)
        d["state"] = self.state.value
        return json.dumps(d, ensure_ascii=False, indent=2)

    @staticmethod
    def from_json(s: str) -> "Task":
        d = json.loads(s)
        d["state"] = TaskState(d["state"])
        return Task(**d)


# ---- v3: Subtasks ----

class SubtaskState(str, Enum):
    BLOCKED = "blocked"      # waiting on dependencies
    READY = "ready"          # dependencies passed, waiting for a worker instance
    RUNNING = "running"      # a worker instance has started
    IN_QC = "in_qc"          # worker finished, QC is reviewing
    PASSED = "passed"        # QC approved
    FAILED = "failed"        # QC rejected
    SUPERSEDED = "superseded"  # replaced by a revision

    @classmethod
    def terminal(cls) -> set["SubtaskState"]:
        return {cls.PASSED, cls.FAILED, cls.SUPERSEDED}


@dataclass
class Subtask:
    id: str
    parent_id: str                       # parent Task id
    assigned_to: str                     # role: Copywriter, Designer, Integrator, etc.
    title: str
    spec: dict[str, Any]                 # brief, shared_brief, assignment, requirements, output_path, etc.
    state: SubtaskState
    created_at: float
    updated_at: float
    final: bool = False                  # True if this is part of the shippable output
    depends_on: list[str] = field(default_factory=list)  # subtask ids
    supersedes: str | None = None        # subtask id this one replaces
    revision_count: int = 0
    last_verdict: str = ""               # "pass" | "fail" | ""
    last_notes: str = ""
    deliverable_path: str = ""           # path written by the worker
    # v2.2.18: the content hash of the deliverable the QC last ruled
    # on. A verdict is final for the content it judged: the QC may
    # rule again only when the file actually changed (a revision).
    qc_content_hash: str = ""
    # v2.2.174: the hash of the ONE FILE the QC judged, when the piece
    # owns one file inside a larger set.
    #
    # ``qc_content_hash`` is the hash of the WHOLE SET when the piece
    # declares one (v2.2.121), so it answers "did the SET change?" and not
    # "did the file the QC rejected change?". The reader that asks "did the
    # worker redo the work?" needs the second answer, or it hands the
    # REJECTED bytes back to the reviewer because a DIFFERENT file of the
    # set moved.
    qc_file_hash: str = ""
    # v2.2.352. THE BYTES THE REVIEWER WAS SHOWN.
    #
    # A verdict is about a VERSION of the file. The kernel used to
    # record the hash of a LATER read of the file -- so the record
    # could describe bytes the reviewer never saw, and the hand-over
    # gate compared the file with itself and called every rewrite a
    # no-op.
    #
    # Live proof -- the Bolt brand-voice eval job (18b30851), measured
    # on the v2.2.349 build, 2026-11-25: the piece's verdict said the
    # deliverable was "byte-identical to the version QC already rejected"
    # (7,039 bytes) while the hash the SAME verdict recorded was the
    # 12,513-byte file on disk.
    qc_judged_file_hash: str = ""
    qc_judged_content_hash: str = ""
    history: list[dict[str, Any]] = field(default_factory=list)
    # v2.2.233. THE PIECE'S NOTES ARE A FIELD.
    #
    # The refused hand-off (v2.2.173) and the per-piece rescue count
    # (v2.2.227) were attached to the piece as a DYNAMIC attribute. The
    # store writes the piece with ``asdict``, which writes only the
    # DECLARED fields -- so the notes were never written, and
    # ``from_dict`` would have refused a record that carried them. The
    # count lived in one process's memory and was reset by the next save:
    # a cap that resets on the next save is not a cap.
    #
    # Live proof -- the LumiGreet job (69d124c5), measured on the
    # v2.2.223 build: the piece refused a hand-over, the piece was
    # saved, and the count was gone.
    notes: list[dict[str, Any]] = field(default_factory=list)
    # v2.2.312. HOW MANY TIMES THIS PIECE'S VERDICT NAMED NO DEFECT.
    #
    # A FAIL that says nothing about the deliverable is not a verdict:
    # the worker is sent back with nothing to fix, so the file comes
    # back the same and the job walks in a circle. The kernel refuses
    # such a verdict and asks the reviewer again -- and this count is
    # the CAP on the asking.
    #
    # It is a FIELD and not an attribute, for the reason the notes are
    # a field: the store writes the piece with ``asdict``, so a
    # dynamic attribute is never written and the count resets on the
    # next save. A cap that resets is not a cap.
    #
    # Live proof -- the customer's LumiGreet job (44c4247c), measured
    # on the v2.2.311 build: seven FAIL verdicts, three of them naming
    # no defect at all ("placeholder - not a real review", "Not ready
    # to submit: my working context was compacted and I no longer hold
    # the literal job brief", "Not yet written -- I have not received
    # the brief"), and seventeen of the twenty running revisions
    # carrying NO feedback at all.
    verdict_refusals: int = 0

    @staticmethod
    def new(parent_id: str, assigned_to: str, title: str, spec: dict[str, Any],
            final: bool = False, depends_on: list[str] | None = None,
            supersedes: str | None = None) -> "Subtask":
        now = time.time()
        deps = depends_on or []
        state = SubtaskState.BLOCKED if deps else SubtaskState.READY
        return Subtask(
            id=str(uuid.uuid4()),
            parent_id=parent_id,
            assigned_to=assigned_to,
            title=title,
            spec=spec,
            state=state,
            created_at=now,
            updated_at=now,
            final=final,
            depends_on=deps,
            supersedes=supersedes,
        )

    def transition(self, new_state: SubtaskState, by: str, note: str = "",
                   force: bool = False) -> bool:
        """Move this subtask to ``new_state``.

        v2.2.23: a TERMINAL SUBTASK IS FINAL.

        Every worker prompt ends with "Call
        update_task(task_id=<subtask_id>, status='delivered')". That call
        means "my file is written and it is with QC". But the QC can
        rule on the file BEFORE the worker makes that call -- the
        kernel hands the deliverable to QC as soon as it is written. A
        late worker call then dragged the subtask back from ``passed``
        to ``in_qc``.

        Live symptom: task 8b661d49 (MiraTent) was delivered
        correctly, and 21 seconds later the subtask history read
        ``passed -> in_qc by=Copywriter``. A delivered task whose
        subtask is back in review is a corrupted record, and it would
        have blocked the auto-deliver watchdog from ever shipping it.

        Returns False when the move was refused.
        """
        old = self.state
        if (not force and old in SubtaskState.terminal()
                and new_state != old):
            return False
        self.state = new_state
        self.updated_at = time.time()
        self.history.append({
            "at": self.updated_at,
            "from": old.value,
            "to": new_state.value,
            "by": by,
            "note": note,
        })
        return True

    def is_ready(self, all_subtasks: dict[str, "Subtask"]) -> bool:
        """A subtask is ready if all dependencies are PASSED (or have no deps)."""
        if not self.depends_on:
            return True
        for dep_id in self.depends_on:
            dep = all_subtasks.get(dep_id)
            if not dep or dep.state != SubtaskState.PASSED:
                return False
        return True

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["state"] = self.state.value
        return d

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "Subtask":
        d = dict(d)
        d["state"] = SubtaskState(d["state"])
        return Subtask(**d)
