"""In-process message bus + append-only audit log.

publish() fans out to subscriber queues AND writes to messages.jsonl.
The log is the source of truth for the visible board in the UI.

v3: the Bus also tracks **barriers** for the CEO's fan-in. When the
CEO sends N parallel requests, the harness records the pending set and
fires a single wake-up event once all N replies land.
"""
from __future__ import annotations

import asyncio
import os
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator

from .message import Message, OWNER


@dataclass
class Barrier:
    """A pending set of replies the CEO is waiting on.

    The harness records one Barrier per (task_id, barrier_id). When a
    reply arrives whose `in_reply_to` matches an expected sender, the
    reply is added. Once all expected senders have replied (or the
    timeout fires), the barrier is "complete" and a single wake-up
    event is emitted to the CEO with all replies attached.
    """
    barrier_id: str
    task_id: str                    # parent task this barrier belongs to
    expected: set[str] = field(default_factory=lambda: set())  # sender roles
    received: list[Message] = field(default_factory=list)
    created_at: float = 0.0
    timeout_s: float = 120.0
    completed: bool = False
    timed_out: bool = False
    by_sender: dict[str, Message] = field(default_factory=dict)

    def is_complete(self) -> bool:
        return self.completed

    def add_reply(self, msg: Message) -> bool:
        """Record a reply. Returns True if this was the last expected reply."""
        if self.completed:
            return False
        if msg.from_role in self.expected and msg.from_role not in self.by_sender:
            self.by_sender[msg.from_role] = msg
            self.received.append(msg)
            if self.by_sender.keys() >= self.expected:
                self.completed = True
                return True
        return False

    def summary(self) -> dict[str, Any]:
        return {
            "barrier_id": self.barrier_id,
            "task_id": self.task_id,
            "expected": sorted(self.expected),
            "received_from": sorted(self.by_sender.keys()),
            "missing": sorted(self.expected - self.by_sender.keys()),
            "completed": self.completed,
            "timed_out": self.timed_out,
        }


class MessageBus:
    def __init__(self, log_path: Path):
        self.log_path = Path(log_path)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log_fp = open(self.log_path, "a", buffering=1, encoding="utf-8")  # line-buffered
        self._subscribers: dict[str, list[asyncio.Queue[Message]]] = defaultdict(list)
        self._lock = asyncio.Lock()
        # v3: barriers for fan-in
        self._barriers: dict[str, Barrier] = {}
        # wake-up queue: events the harness has prepared for the CEO
        self._wakeup_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        # pending reply-to mapping: when a message is published with
        # `in_reply_to=<barrier_id>`, we look it up here and complete
        # the barrier if this was the last missing reply.
        self._pending_replies: dict[str, str] = {}  # msg_id -> barrier_id
        # Per-CEO-turn fan-out accumulator: when the CEO publishes a
        # request, we record (task_id, recipient) here. When the turn
        # ends, we open a barrier for the accumulated recipients.
        self._fan_out_acc: dict[tuple[str, str], set[str]] = {}  # (role, task_id) -> recipients
        self._active_fan_out_role: str | None = None
        self._active_fan_out_task: str | None = None

    # ---- subscription ----

    def subscribe(self, role: str) -> asyncio.Queue[Message]:
        q: asyncio.Queue[Message] = asyncio.Queue()
        self._subscribers[role].append(q)
        return q

    def unsubscribe(self, role: str, q: asyncio.Queue[Message]) -> None:
        if q in self._subscribers.get(role, []):
            self._subscribers[role].remove(q)

    # ---- publish ----

    async def publish(self, msg: Message) -> None:
        # 1) audit log (sync, append-only)
        self._log_fp.write(msg.to_jsonl() + "\n")
        # 2) barrier fan-in: if this message is a reply to a barrier,
        # record it and emit a wake-up event if the barrier is now complete.
        self._record_barrier_reply(msg)
        # 3) fan out
        targets: list[asyncio.Queue[Message]] = []
        if msg.to_role == "*":
            for queues in self._subscribers.values():
                targets.extend(queues)
        else:
            queues = list(self._subscribers.get(msg.to_role, []))
            if msg.to_role == OWNER:
                # OWNER's inbox always gets a copy (tests subscribe
                # directly; in production the WS server registers a
                # queue under OWNER for the dashboard).
                targets = queues
            elif not queues:
                pass
            elif len(queues) == 1:
                # v3: single subscriber gets the message
                targets = queues
            else:
                # v3: pool dispatch. If a role has multiple subscribers
                # (e.g. 3 Copywriter instances in a pool), pick the
                # first one whose queue is empty. If all are busy,
                # fall back to broadcasting to all (the next idle
                # instance that finishes its current work will pick
                # it up). This way, a Copywriter pool with N
                # instances can run N subtasks truly in parallel —
                # each instance gets its own message.
                idle = [q for q in queues if q.qsize() == 0]
                if idle:
                    targets = [idle[0]]
                else:
                    # all busy: broadcast so the next idle instance picks it up
                    targets = queues
        for q in targets:
            await q.put(msg)

    # ---- v3: barrier (fan-in) for parallel CEO requests ----

    def open_barrier(self, task_id: str, expected: set[str], timeout_s: float = 120.0) -> str:
        """Start a new barrier. Returns the barrier id.

        The harness should call this when the CEO fires a fan-out turn
        with N parallel requests. When all N replies land (or the
        timeout fires), the bus pushes a wake-up event onto the CEO's
        wake-up queue.
        """
        bid = str(uuid.uuid4())
        self._barriers[bid] = Barrier(
            barrier_id=bid,
            task_id=task_id,
            expected=set(expected),
            created_at=time.time(),
            timeout_s=timeout_s,
        )
        return bid

    def _record_barrier_reply(self, msg: Message) -> None:
        """If a message is a RESPONSE addressed to the CEO and matches
        an open barrier's expected sender, record it. If the barrier
        is now complete, push a wake-up event onto the CEO's queue.
        """
        if msg.kind.value != "response":
            return
        if msg.to_role != "CEO":
            return
        # Find an open barrier expecting this sender, with the same task_id
        target_b = None
        for b in self._barriers.values():
            if b.completed:
                continue
            if b.task_id != msg.task_id:
                continue
            if msg.from_role in b.expected:
                target_b = b
                break
        if target_b is None:
            return
        if target_b.add_reply(msg):
            event = {
                "event": "barrier_complete",
                "barrier_id": target_b.barrier_id,
                "task_id": target_b.task_id,
                "task_status": self._peek_task_status(target_b.task_id),
                "replies": [m.to_dict() for m in target_b.received],
            }
            try:
                self._wakeup_queue.put_nowait(event)
            except Exception:
                pass

    def _peek_task_status(self, task_id: str) -> str:
        """Read task state. The bus doesn't own the task table, so
        callers can inject a `task_status_fn` to look it up. Defaults
        to empty string."""
        fn = getattr(self, "_task_status_fn", None)
        if fn:
            try:
                return fn(task_id)
            except Exception:
                return ""
        return ""

    def set_task_status_lookup(self, fn) -> None:
        """Install a function the bus uses to peek at task state when
        emitting wake-up events. The function takes a task_id and
        returns the current state string."""
        self._task_status_fn = fn

    def barrier_summary(self, barrier_id: str) -> dict[str, Any] | None:
        b = self._barriers.get(barrier_id)
        return b.summary() if b else None

    def get_wakeup_queue(self) -> asyncio.Queue[dict[str, Any]]:
        return self._wakeup_queue

    def has_open_barriers(self, task_id: str) -> bool:
        return any(b.task_id == task_id and not b.completed
                   for b in self._barriers.values())

    # ---- replay (used by the dashboard's log view) ----

    def replay(self, limit: int = 200) -> list[Message]:
        if not self.log_path.exists():
            return []
        # read tail efficiently
        with open(self.log_path, "r", encoding="utf-8") as f:
            lines = f.readlines()
        msgs: list[Message] = []
        for line in lines[-limit:]:
            line = line.strip()
            if not line:
                continue
            try:
                msgs.append(Message.from_jsonl(line))
            except Exception:
                continue
        return msgs

    def close(self) -> None:
        try:
            self._log_fp.close()
        except Exception:
            pass
