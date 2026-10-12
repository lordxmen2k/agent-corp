"""In-process message bus + append-only audit log.

publish() fans out to subscriber queues AND writes to messages.jsonl.
The log is the source of truth for the visible board in the UI.
"""
from __future__ import annotations

import asyncio
import os
from collections import defaultdict
from pathlib import Path
from typing import AsyncIterator

from .message import Message, OWNER


class MessageBus:
    def __init__(self, log_path: Path):
        self.log_path = Path(log_path)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log_fp = open(self.log_path, "a", buffering=1, encoding="utf-8")  # line-buffered
        self._subscribers: dict[str, list[asyncio.Queue[Message]]] = defaultdict(list)
        self._lock = asyncio.Lock()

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
        # 2) fan out
        targets: list[asyncio.Queue[Message]] = []
        if msg.to_role == "*":
            for queues in self._subscribers.values():
                targets.extend(queues)
        else:
            targets = list(self._subscribers.get(msg.to_role, []))
            if msg.to_role == OWNER:
                # owner's inbox lives outside this process; the company
                # container's WS server registers a queue under OWNER
                # already
                pass
        for q in targets:
            await q.put(msg)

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
