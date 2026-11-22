"""A BURST OF REFUSALS IS ONE REFUSAL (v2.2.226).

THE LIVE INCIDENT (LumiGreet job 69d124c5, measured on the v2.2.223
build).

A role is a POOL. The Programmer role had three instances live, and
each one that picked the piece up found the file on disk unchanged and
refused the hand-over. THREE REFUSALS LANDED INSIDE SEVENTEEN SECONDS
and the cap of three fired, so the piece failed -- not because the
worker had refused three times over three attempts, but because three
instances of the same worker had refused AT ONCE.

So a refusal only counts when the last counted refusal is at least
``_REVISION_REFUSAL_WINDOW`` seconds old. A burst is one refusal; a
worker that really is stuck is counted once per window, and the piece
still ends -- on evidence rather than on a coincidence.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from agentkernel.agent import Agent, AgentConfig, _REVISION_REFUSAL_WINDOW  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.paths import REVISION_REFUSAL_RULE  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


class _NeverModel:
    async def complete(self, *a, **kw):  # pragma: no cover - not used
        return {"text": "", "tool_calls": []}


class TestTheBurst(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="v2226-")
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp
        self.addCleanup(self._restore_env)
        self.cid = "co-v2226"
        self.company = Path(self._tmp) / "companies" / "companies" / self.cid
        self.company.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(self.company / "tasks.json")
        self.bus = MessageBus(Path(self._tmp) / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.job = Task.new("job", spec={"brief": "do the thing."},
                             created_by="OWNER")
        self.store.save(self.job)
        self.piece = Subtask.new(
            parent_id=self.job.id, assigned_to="Programmer",
            title="the page", spec={"output_path": "jobs/x/index.html"})
        self.piece.state = SubtaskState.RUNNING
        self.store.save_subtask(self.piece)

    def _restore_env(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _agent(self) -> Agent:
        cfg = AgentConfig(
            role="Programmer", company_id=self.cid, system_prompt="",
            inbox=asyncio.Queue(), preferred_model="test-model")
        ag = Agent(config=cfg, bus=self.bus, tasks=self.store,
                   meter=None, model_client=_NeverModel())
        ag.current_task_id = self.job.id
        ag.current_subtask_id = self.piece.id
        return ag

    def _refuse(self, at: float) -> None:
        piece = self.store.get_subtask(self.piece.id)
        notes = getattr(piece, "notes", None) or []
        # v2.2.325: a refusal carries the rule it was made under, and the
        # count only counts refusals made under the CURRENT rule. This
        # test is about the BURST, not about which rule -- so it records
        # its refusals under the current rule, the way the kernel does.
        notes.append({"kind": "revision_handoff_refused", "at": at,
                      "rule": REVISION_REFUSAL_RULE})
        piece.notes = notes
        self.store.save_subtask(piece)

    def _count(self) -> int:
        ag = self._agent()
        return int(ag._revision_refusal_count(self.store.get_subtask(self.piece.id)))

    def test_three_refusals_inside_the_window_are_one(self) -> None:
        self._refuse(1000.0)
        self._refuse(1005.0)
        self._refuse(1017.0)
        self.assertEqual(
            1, self._count(),
            "three instances of the pool refusing inside seventeen seconds "
            "is ONE refusal seen three times")

    def test_refusals_that_are_apart_are_counted(self) -> None:
        base = 1000.0
        for i in range(3):
            self._refuse(base + i * (_REVISION_REFUSAL_WINDOW + 1.0))
        self.assertEqual(
            3, self._count(),
            "a worker that really is stuck is counted once per window")

    def test_a_refusal_that_never_happened_is_not_counted(self) -> None:
        self.assertEqual(0, self._count())

    def test_the_window_is_a_real_window(self) -> None:
        self.assertGreaterEqual(_REVISION_REFUSAL_WINDOW, 10.0,
                                "a burst of pool refusals needs room to "
                                "breathe; ten seconds is not enough")


if __name__ == "__main__":
    unittest.main()
