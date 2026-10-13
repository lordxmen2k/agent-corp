"""Message types for the in-process coordination bus.

Every bus publication also gets written to messages.jsonl by the bus
itself; the dataclass is the in-memory shape and the JSON wire format.
"""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class MessageKind(str, Enum):
    REQUEST = "request"          # agent A asking agent B to do something
    RESPONSE = "response"        # agent B answering A
    BROADCAST = "broadcast"      # everyone in a channel hears it
    STATUS = "status"            # status update (state, progress, etc.)
    PING_USER = "ping_user"      # last-resort escalation to the human
    TASK_EVENT = "task_event"    # task moved between states
    TOOL_CALL = "tool_call"      # agent invoked a tool (audit only)


# Special pseudo-role the user is addressed as.
OWNER = "OWNER"


@dataclass
class Message:
    id: str
    timestamp: float
    from_role: str
    to_role: str           # agent role name, or OWNER, or "*" for broadcast
    kind: MessageKind
    body: dict[str, Any]   # JSON-serializable
    task_id: str | None = None
    company_id: str | None = None

    @staticmethod
    def new(
        from_role: str,
        to_role: str,
        kind: MessageKind,
        body: dict[str, Any],
        task_id: str | None = None,
        company_id: str | None = None,
    ) -> "Message":
        return Message(
            id=str(uuid.uuid4()),
            timestamp=time.time(),
            from_role=from_role,
            to_role=to_role,
            kind=kind,
            body=body,
            task_id=task_id,
            company_id=company_id,
        )

    def to_jsonl(self) -> str:
        d = asdict(self)
        d["kind"] = self.kind.value
        return json.dumps(d, ensure_ascii=False)

    @staticmethod
    def from_jsonl(line: str) -> "Message":
        d = json.loads(line)
        d["kind"] = MessageKind(d["kind"])
        return Message(**d)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "timestamp": self.timestamp,
            "from": self.from_role,
            "to": self.to_role,
            "kind": self.kind.value,
            "body": self.body,
            "task_id": self.task_id,
            "company_id": self.company_id,
        }

    def is_for(self, role: str) -> bool:
        return self.to_role == role or self.to_role == "*"
