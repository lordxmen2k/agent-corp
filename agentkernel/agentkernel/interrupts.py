"""A job can STOP at a named point and ask a HUMAN a question. v2.2.133.

LangGraph's headline primitive is the INTERRUPT: a typed pause in the
middle of a run, where the graph stops at a named point, asks a human a
question, waits for a typed answer, and resumes. agent-corp had
human-in-the-loop, but it was stage-shaped: an approvals queue, a
simulated customer, a free-text PING_USER. The kernel could ask "may I
do this?" but it could not park a job at a named point and take a
STRUCTURED answer back.

This module is that primitive. An interrupt:

  * is raised at a NAMED point in the job (``point``);
  * declares WHAT it needs -- a key, a question, a TYPE, and the choices
    when the answer is a closed set;
  * is DURABLE -- the record lives on disk next to the task store, and
    the task itself carries a marker saying it is waiting for THIS
    question, so a restart does not lose the pause and the operator can
    find it after the fact;
  * is ANSWERABLE EXACTLY ONCE -- a second answer is refused, and an
    answer of the WRONG TYPE is refused with a clear message and never
    coerced ("42" is not the number 42).

The rules live here, in the kernel, and not in the HTTP layer: the
control plane calls ``raise_interrupt`` / ``answer_interrupt`` and
reports what the kernel decided. The dashboard is a view of this, not a
second implementation of it.

Where the job's state says "waiting"
------------------------------------

The task ladder (``task.TaskState``) is FORWARD ONLY: it records the
furthest point the workflow reached. An interrupt can be raised at ANY
point of a job -- including late ones -- so it cannot be a rung on that
ladder: parking a QC-review job on ``awaiting_user_approval`` would
move it BACKWARDS and then forwards again, and the watchdogs that read
the ladder would see a job that is neither running nor finished.

So the interrupt is a PARKING state carried as a field on the task:
``task.spec["interrupt"]``. The spec is the job's durable parameter bag
(it survives a restart -- ``task_store`` persists it verbatim), and the
ONE key the kernel owns in there is ``interrupt``. The field says::

    {"id", "key", "question", "type", "choices", "point",
     "raised_at", "status": "open"}

and, once the answer is in, the SAME field keeps the answer::

    {"id", "key", "question", "type", "status": "answered",
     "answer", "answered_at", "answered_by"}

so the operator can find what the human decided after the fact. The
field is written by ``task_flow.on_interrupt_raised`` and cleared by
``task_flow.on_interrupt_answered`` -- the task flow module owns the
task's state, this module owns the interrupt.

Two processes, one file
-----------------------

The kernel raises the interrupt; the CONTROL PLANE (a different
process) answers it. Both read and write the SAME file, so the store
reloads before every read that must see a human's answer: the kernel's
copy of the file goes stale the moment the answer lands.
"""
from __future__ import annotations

import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import paths
from . import task_flow
from .message import OWNER, Message, MessageKind

log = logging.getLogger(__name__)


# ---- the types an answer may have --------------------------------------

TYPE_STRING = "string"
TYPE_NUMBER = "number"
TYPE_BOOLEAN = "boolean"
TYPE_CHOICE = "choice"

#: Every type an answer may declare.
ANSWER_TYPES = (TYPE_STRING, TYPE_NUMBER, TYPE_BOOLEAN, TYPE_CHOICE)

STATUS_OPEN = "open"
STATUS_ANSWERED = "answered"

#: The file the interrupts live in, next to the task store.
STORE_FILENAME = "interrupts.json"


class InterruptError(Exception):
    """A refusal.

    Raised when an interrupt is malformed, when an answer does not fit
    the declared type, or when an interrupt is answered twice. The
    message is written for the HUMAN who has to fix it.
    """


class InterruptAlreadyAnswered(InterruptError):
    """The interrupt was answered before.

    An interrupt is answered EXACTLY ONCE: a second answer is a
    mistake, not a correction.
    """


class InterruptTypeMismatch(InterruptError):
    """The answer does not fit the type the interrupt declared."""


# ---- the record ---------------------------------------------------------

@dataclass
class Interrupt:
    """One question the job is parked on."""

    id: str
    task_id: str
    key: str
    question: str
    type: str = TYPE_STRING
    choices: list[str] = field(default_factory=list)
    point: str = ""                      # the NAMED point in the job
    context: dict[str, Any] = field(default_factory=dict)
    created_at: float = 0.0
    created_by: str = "kernel"
    status: str = STATUS_OPEN
    answer: Any = None
    answered_at: float | None = None
    answered_by: str = ""

    @property
    def is_open(self) -> bool:
        return self.status == STATUS_OPEN

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "task_id": self.task_id,
            "key": self.key,
            "question": self.question,
            "type": self.type,
            "choices": list(self.choices),
            "point": self.point,
            "context": dict(self.context),
            "created_at": self.created_at,
            "created_by": self.created_by,
            "status": self.status,
            "answer": self.answer,
            "answered_at": self.answered_at,
            "answered_by": self.answered_by,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Interrupt":
        return cls(
            id=str(d.get("id") or ""),
            task_id=str(d.get("task_id") or ""),
            key=str(d.get("key") or ""),
            question=str(d.get("question") or ""),
            type=str(d.get("type") or TYPE_STRING),
            choices=[str(c) for c in (d.get("choices") or [])],
            point=str(d.get("point") or ""),
            context=dict(d.get("context") or {}),
            created_at=float(d.get("created_at") or 0.0),
            created_by=str(d.get("created_by") or "kernel"),
            status=str(d.get("status") or STATUS_OPEN),
            answer=d.get("answer"),
            answered_at=d.get("answered_at"),
            answered_by=str(d.get("answered_by") or ""),
        )


# ---- the store ----------------------------------------------------------

class InterruptStore:
    """Every interrupt this company raised, on disk.

    The file sits next to the task store (``interrupts.json`` in the
    company folder) so the kernel and the control plane read the SAME
    record: the kernel raises, the operator answers, the kernel reads
    the answer back.

    The write is atomic (temp file + replace), like ``task_store`` and
    ``changes``: a half-written file must never be readable.
    """

    def __init__(self, path: str | os.PathLike[str]):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._items: dict[str, Interrupt] = {}
        self.reload()

    # -- the disk ---------------------------------------------------------
    def reload(self) -> None:
        """Re-read the file.

        The control plane answers interrupts in a DIFFERENT process, so
        the kernel's copy of this file goes stale the moment a human
        answers. Every read that must see the answer reloads first.
        """
        self._items = {}
        try:
            raw = self.path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            log.warning("interrupts: %s is not readable json", self.path)
            return
        items = data.get("interrupts") if isinstance(data, dict) else data
        for d in items or []:
            if not isinstance(d, dict):
                continue
            i = Interrupt.from_dict(d)
            if i.id:
                self._items[i.id] = i

    def save(self) -> None:
        """Write every interrupt back, atomically."""
        out = {"version": 1,
               "interrupts": [i.to_dict() for i in self.all()]}
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(out, indent=2, ensure_ascii=False),
                       encoding="utf-8")
        tmp.replace(self.path)

    # -- the records ------------------------------------------------------
    def add(self, i: Interrupt) -> Interrupt:
        self._items[i.id] = i
        return i

    def get(self, interrupt_id: str) -> Interrupt | None:
        return self._items.get(str(interrupt_id))

    def all(self) -> list[Interrupt]:
        return list(self._items.values())

    def open_for(self, task_id: str) -> list[Interrupt]:
        """The interrupts this job is waiting on."""
        return [i for i in self._items.values()
                if i.task_id == task_id and i.is_open]

    def answered_for(self, task_id: str) -> list[Interrupt]:
        """The interrupts this job already got an answer for."""
        return [i for i in self._items.values()
                if i.task_id == task_id and not i.is_open]


def store_for(company_id: str) -> InterruptStore:
    """The interrupt store of one company.

    ``<company>/interrupts.json`` -- the same folder the task store
    lives in, so the two never drift apart.
    """
    return InterruptStore(paths.company_root(company_id) / STORE_FILENAME)


# ---- validation ---------------------------------------------------------

def validate_answer(interrupt: Interrupt, value: Any) -> tuple[bool, Any, str]:
    """Check ``value`` against the declared type.

    Returns ``(ok, value, why)``. NO COERCION, ever: the string "42" is
    not the number 42, and the number 1 is not the boolean True. A wrong
    type is refused with a message that says what was expected and what
    arrived, because the human who has to answer again is reading it.
    """
    kind = (interrupt.type or TYPE_STRING).strip().lower()
    if kind == TYPE_STRING:
        if isinstance(value, str):
            return True, value, ""
        return False, None, ("the answer must be a string, got %s"
                             % _type_name(value))
    if kind == TYPE_NUMBER:
        # ``bool`` is a subclass of ``int`` in python; a boolean is not
        # a number here, and accepting it would silently change meaning.
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False, None, ("the answer must be a number, got %s"
                                 % _type_name(value))
        number = float(value)
        if number != number or number in (float("inf"), float("-inf")):
            return False, None, "the answer must be a finite number"
        return True, number, ""
    if kind == TYPE_BOOLEAN:
        if isinstance(value, bool):
            return True, value, ""
        return False, None, ("the answer must be true or false, got %s"
                             % _type_name(value))
    if kind == TYPE_CHOICE:
        if not isinstance(value, str):
            return False, None, ("the answer must be one of %s, got %s"
                                 % (", ".join(interrupt.choices) or "(none)",
                                    _type_name(value)))
        if value not in (interrupt.choices or []):
            return False, None, ("the answer must be one of %s, got %r"
                                 % (", ".join(interrupt.choices) or "(none)",
                                    value))
        return True, value, ""
    return False, None, ("unknown answer type %r (expected one of %s)"
                         % (interrupt.type, ", ".join(ANSWER_TYPES)))


def _type_name(value: Any) -> str:
    """What a human calls this kind of value."""
    if value is None:
        return "nothing"
    if isinstance(value, bool):
        return "true/false"
    if isinstance(value, str):
        return "text"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, list):
        return "a list"
    if isinstance(value, dict):
        return "an object"
    return type(value).__name__


# ---- raising ------------------------------------------------------------

def _check_declaration(key: str, question: str, kind: str,
                       choices: list[str]) -> tuple[str, str, str, list[str]]:
    """The declaration itself must make sense before anything is raised."""
    key = str(key or "").strip()
    question = str(question or "").strip()
    kind = str(kind or "").strip().lower()
    choices = [str(c) for c in (choices or [])]
    if not key:
        raise InterruptError("an interrupt needs a key: the name of the answer")
    if not question:
        raise InterruptError("an interrupt needs a question to ask")
    if kind not in ANSWER_TYPES:
        raise InterruptError(
            "unknown answer type %r (expected one of %s)"
            % (kind, ", ".join(ANSWER_TYPES)))
    if kind == TYPE_CHOICE and not choices:
        raise InterruptError(
            "a %r answer needs the choices it allows" % TYPE_CHOICE)
    if kind == TYPE_CHOICE and len(set(choices)) != len(choices):
        raise InterruptError("the choices of a %r answer must differ"
                             % TYPE_CHOICE)
    return key, question, kind, choices


def raise_interrupt(
    task_id: str,
    key: str,
    question: str,
    type: str = TYPE_STRING,
    choices: list[str] | None = None,
    point: str = "",
    by: str = "kernel",
    context: dict[str, Any] | None = None,
    company_id: str = "",
    tasks: Any = None,
    store: InterruptStore | None = None,
) -> Interrupt:
    """Raise an interrupt and park the job on it.

    The job keeps running (the kernel does not block on a thread), but
    from now on the task says it is waiting for THIS question: the
    durable record is in the interrupt store, and the task carries the
    marker (see ``task_flow.on_interrupt_raised``).

    Raising the SAME key twice on the SAME job returns the interrupt
    that is already open: the kernel may re-ask, but a job must never
    stack two copies of the same question.
    """
    key, question, kind, choices = _check_declaration(
        key, question, type, choices)
    task_id = str(task_id or "").strip()
    if not task_id:
        raise InterruptError("an interrupt needs the job it belongs to")
    if store is None:
        if not company_id:
            raise InterruptError(
                "an interrupt needs a company (or an explicit store)")
        store = store_for(company_id)
    store.reload()
    for existing in store.open_for(task_id):
        if existing.key == key:
            log.info("interrupts: %s already open on %s", key, task_id)
            return existing
    i = Interrupt(
        id=uuid.uuid4().hex[:12],
        task_id=task_id,
        key=key,
        question=question,
        type=kind,
        choices=choices,
        point=str(point or ""),
        context=dict(context or {}),
        created_at=time.time(),
        created_by=str(by or "kernel"),
        status=STATUS_OPEN,
    )
    store.add(i)
    store.save()
    if tasks is not None:
        task_flow.on_interrupt_raised(tasks, task_id, i, by=i.created_by)
    log.info("interrupts: %s raised on %s at %s", i.key, task_id, i.point)
    return i


# ---- answering ----------------------------------------------------------

def answer_interrupt(
    store: InterruptStore,
    interrupt_id: str,
    value: Any,
    by: str = "operator",
    tasks: Any = None,
) -> Interrupt:
    """The ONE place an interrupt gets answered.

    Two refusals, and they are different refusals:

    * the answer does not fit the declared type -> REFUSED, and the
      interrupt stays OPEN. Nothing is coerced and nothing is written.
    * the interrupt was already answered -> REFUSED. An interrupt is
      answered exactly once; a second answer is a mistake, not a
      correction.
    """
    store.reload()
    i = store.get(interrupt_id)
    if i is None:
        raise InterruptError("there is no interrupt %r" % str(interrupt_id))
    if not i.is_open:
        raise InterruptAlreadyAnswered(
            "this interrupt was already answered (at %s, by %s)"
            % (i.answered_at, i.answered_by or "somebody"))
    ok, normalized, why = validate_answer(i, value)
    if not ok:
        raise InterruptTypeMismatch(why)
    i.status = STATUS_ANSWERED
    i.answer = normalized
    i.answered_at = time.time()
    i.answered_by = str(by or "operator")
    store.save()
    if tasks is not None:
        task_flow.on_interrupt_answered(
            tasks, i.task_id, i.id, answer=normalized, by=i.answered_by)
    log.info("interrupts: %s answered on %s by %s", i.key, i.task_id, i.answered_by)
    return i


# ---- reading ------------------------------------------------------------

def open_interrupts(store: InterruptStore, task_id: str) -> list[Interrupt]:
    """The interrupts a job is waiting on."""
    store.reload()
    return store.open_for(task_id)


def answered_interrupts(store: InterruptStore, task_id: str) -> list[Interrupt]:
    """The interrupts a job already got an answer for."""
    store.reload()
    return store.answered_for(task_id)


def pending_answers(store: InterruptStore, task_id: str) -> list[Interrupt]:
    """The answers the kernel has not picked up yet.

    The kernel calls this when it wakes on a job: an answer that landed
    in the file (written by the control plane) has to reach the agent
    that asked the question.
    """
    return answered_interrupts(store, task_id)


# ---- the messages -------------------------------------------------------

async def publish_interrupt(
    bus: Any,
    interrupt: Interrupt,
    company_id: str = "",
    to_role: str = OWNER,
    from_role: str = "",
) -> Message:
    """Put the question in front of the human.

    The durable record is the truth; this message is how the human
    learns that the job stopped and what it is waiting for.
    """
    msg = Message.new(
        from_role=from_role or interrupt.created_by or "kernel",
        to_role=to_role,
        kind=MessageKind.PING_USER,
        body={
            "action": "interrupt",
            "interrupt_id": interrupt.id,
            "key": interrupt.key,
            "question": interrupt.question,
            "type": interrupt.type,
            "choices": list(interrupt.choices),
            "point": interrupt.point,
            "note": ("The job is PAUSED on this question. Do not guess: the "
                     "answer changes the deliverable."),
        },
        task_id=interrupt.task_id,
        company_id=company_id or None,
    )
    await bus.publish(msg)
    return msg


async def publish_answer(
    bus: Any,
    interrupt: Interrupt,
    company_id: str = "",
    to_role: str = "CEO",
    from_role: str = OWNER,
) -> Message:
    """Hand the answer back to the agent that asked for it.

    This is the RESUME: the job was parked, the human answered, and
    the agent that raised the interrupt is woken up with the answer.
    """
    msg = Message.new(
        from_role=from_role,
        to_role=to_role,
        kind=MessageKind.REQUEST,
        body={
            "action": "interrupt_answered",
            "interrupt_id": interrupt.id,
            "key": interrupt.key,
            "point": interrupt.point,
            "question": interrupt.question,
            "type": interrupt.type,
            "answer": interrupt.answer,
            "note": ("A human answered the question this job was parked on. "
                     "Carry on with THIS answer -- do not ask again."),
        },
        task_id=interrupt.task_id,
        company_id=company_id or None,
    )
    await bus.publish(msg)
    return msg


def resume_text(interrupt: Interrupt) -> str:
    """The one line that carries the answer back to the job.

    Used by the control plane when it tells a running company to carry
    on: the typed value is in the message, the human-readable text is
    for the log.
    """
    return ("the human answered the question %r: %s"
            % (interrupt.key, json.dumps(interrupt.answer, ensure_ascii=False)))
