"""Task state machine.

A Task is the unit of work that flows through the company. The state
machine is the contract every agent and watchdog has to honor.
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
    SALES_REVIEW = "sales_review"
    COO_ASSIGNED = "coo_assigned"
    IN_PROGRESS = "in_progress"
    QC_REVIEW = "qc_review"
    CUSTOMER_SIM = "customer_sim"
    CEO_REVIEW = "ceo_review"
    DELIVERED = "delivered"
    RETIRED = "retired"
    FAILED = "failed"

    @classmethod
    def terminal(cls) -> set["TaskState"]:
        return {cls.DELIVERED, cls.RETIRED, cls.FAILED}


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

    def transition(self, new_state: TaskState, by: str, note: str = "") -> None:
        old = self.state
        self.state = new_state
        self.updated_at = time.time()
        self.history.append({
            "at": self.updated_at,
            "from": old.value,
            "to": new_state.value,
            "by": by,
            "note": note,
        })

    def add_note(self, by: str, text: str) -> None:
        self.notes.append({
            "at": time.time(),
            "by": by,
            "text": text,
        })

    def to_json(self) -> str:
        d = asdict(self)
        d["state"] = self.state.value
        return json.dumps(d, ensure_ascii=False, indent=2)

    @staticmethod
    def from_json(s: str) -> "Task":
        d = json.loads(s)
        d["state"] = TaskState(d["state"])
        return Task(**d)
