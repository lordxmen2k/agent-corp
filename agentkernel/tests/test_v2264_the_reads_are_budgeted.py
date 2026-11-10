"""v2.2.264: THE READS ARE BUDGETED, AND A READ CANNOT PRODUCE THE FILE.

    "All this is your garbage, nothing works:"

THE MEASUREMENT -- the LumiGreet job (8d350c8a), 2026-10-29, five
minutes of one run:

    Programmer   read_file      65
    Programmer   run_python     21
    Programmer   write_file      4

Sixty-five reads, four writes, and every piece the Programmer owned was
still EMPTY. The v2.2.247 refusal covers ``run_python`` -- a script
cannot produce the deliverable -- and the model found the door next to
it: ``read_file``. A read is not a script, so it was never refused, and
the worker read the whole project and never wrote its file.

The note was in its tool result the whole time (70 messages carry it):
"Your piece is ONE FILE and it is NOT on disk yet ... Do not run another
script to look at the project: read what you need, then write that
file." The kernel told it. The model kept reading.

So the reads are BUDGETED. A worker gets the context it needs to write a
file that belongs with the other files -- and then it writes. Past the
budget, a read is refused with the one thing to do instead, and a
refused read counts toward the turn-end rule (v2.2.255), so a worker
that will not write does not get to spend the whole tool budget
looking.

The budget is small on purpose: a piece OWNS ONE FILE.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import paths as job_paths  # noqa: E402
from agentkernel.agent import (Agent, AgentConfig,  # noqa: E402
                               _PIECE_FILE_LOOK_MAX)
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.model_client import ToolCall  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


class _NeverModel:
    async def complete(self, *a, **k):  # noqa: ANN001, ANN201
        raise AssertionError("the model must not be called")


class _Harness(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp.name
        self.addCleanup(self._restore_env)
        self.cid = "c-v2264"
        root = Path(self._tmp.name) / "companies" / "companies" / self.cid
        (root / "workspace" / "jobs").mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(root / "tasks.json")
        self.task = Task.new(
            "LumiGreet",
            spec={"deliverable_spec": {"required_files": [
                "backend/src/server.ts"], "entry": "backend/src/server.ts"}},
            created_by="OWNER")
        self.store.save(self.task)
        self.bus = MessageBus(Path(self._tmp.name) / "messages.jsonl")
        cfg = AgentConfig(role="Programmer", company_id=self.cid,
                          system_prompt="", inbox=self.bus.subscribe("Programmer"),
                          preferred_model="mock", max_iterations=2)
        self.agent = Agent(config=cfg, bus=self.bus, tasks=self.store,
                           meter=None, model_client=_NeverModel())
        self.agent.current_task_id = self.task.id

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _piece(self, name: str = "backend/src/server.ts") -> Subtask:
        piece = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="write %s" % name,
            spec={"output_path": "jobs/%s/%s" % (self.task.id, name)})
        piece.state = SubtaskState.RUNNING
        self.store.save_subtask(piece)
        self.agent.current_subtask_id = piece.id
        (self.agent._piece_file_rel, self.agent._piece_file_abs,
         self.agent._piece_file_start) = self.agent._piece_file_snapshot()
        self.agent._piece_file_piece = self.agent._piece_file_piece_of(
            self.agent._piece_file_rel)
        return piece

    def _read(self, name: str = "backend/src/domain.ts") -> ToolCall:
        return ToolCall(name="read_file",
                        arguments={"path": "jobs/%s/%s" % (self.task.id, name)})

    def _refuse(self, call: ToolCall):
        return asyncio.run(self.agent._piece_file_explore_refusal(call))


class TestTheReadsAreBudgeted(_Harness):
    def test_the_reads_inside_the_budget_are_allowed(self) -> None:
        """THE FIX. The worker gets the context it needs."""
        self._piece()
        # The kernel has said the file is not there.
        note, _moved = asyncio.run(self.agent._piece_file_status())
        self.assertTrue(note, "the note did not fire")
        for _ in range(_PIECE_FILE_LOOK_MAX):
            out = self._refuse(self._read())
            self.assertIsNone(out, "a read inside the budget was refused")

    def test_the_read_past_the_budget_is_refused(self) -> None:
        """THE FIX. Sixty-five reads is not a turn of work."""
        self._piece()
        asyncio.run(self.agent._piece_file_status())
        for _ in range(_PIECE_FILE_LOOK_MAX):
            self._refuse(self._read())
        out = self._refuse(self._read())
        self.assertIsNotNone(out, "the read past the budget was allowed")
        self.assertEqual(out.get("refused"), "exploring_instead_of_writing")
        self.assertIn("write_file", out.get("note", ""),
                      "the refusal does not say what to do: %r" % (out,))
        self.assertIn(self.agent._piece_file_rel, out.get("note", ""),
                      "the refusal does not name the file: %r" % (out,))

    def test_a_script_is_still_refused(self) -> None:
        """THE FIX. The old rule is not weakened."""
        self._piece()
        asyncio.run(self.agent._piece_file_status())
        out = self._refuse(ToolCall(name="run_python",
                                     arguments={"code": "print(1)"}))
        self.assertIsNotNone(out)
        self.assertIn("write_file", out.get("note", ""))

    def test_the_budget_is_a_small_number(self) -> None:
        """THE FIX. A piece OWNS ONE FILE."""
        self.assertGreaterEqual(_PIECE_FILE_LOOK_MAX, 1)
        self.assertLessEqual(_PIECE_FILE_LOOK_MAX, 6,
                             "the budget grew until it was a reading list")


if __name__ == "__main__":
    unittest.main()
