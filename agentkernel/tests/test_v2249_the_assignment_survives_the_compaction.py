"""v2.2.249: THE ASSIGNMENT SURVIVES THE COMPACTION.

The compaction drops the OLDEST part of the context -- and the oldest
part IS the turn's assignment: the piece's spec, the file's path, the
brief. The worker then says so, in the worker's own words (the LumiGreet
job 8d350c8a, the piece for prompts/first-30.md):

    "Cannot complete this redo: I have no read_file/write_file tooling,
     and the deliverable requirements + QC feedback for
     prompts/first-30.md are no longer in my context (compacted)."

...and the turn ends with no file. The v2.2.246 note lived in a tool
RESULT, and the compaction drops those too.

So the kernel re-states the assignment after a compaction: one file, the
exact path, what to do with it.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


class _NeverModel:
    async def complete(self, *a, **k):  # noqa: ANN001, ANN201
        raise AssertionError("the model must not be called")


class _Harness(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp.name
        self.addCleanup(self._restore_env)
        self.cid = "c-v2249"
        root = Path(self._tmp.name) / "companies" / "companies" / self.cid
        (root / "workspace" / "jobs").mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(root / "tasks.json")
        self.task = Task.new(
            "LumiGreet",
            spec={"deliverable_spec": {"required_files": [
                "prompts/first-30.md"], "entry": "prompts/first-30.md"}},
            created_by="OWNER")
        self.store.save(self.task)
        self.bus = MessageBus(Path(self._tmp.name) / "messages.jsonl")
        cfg = AgentConfig(role="Writer", company_id=self.cid,
                          system_prompt="", inbox=self.bus.subscribe("Writer"),
                          preferred_model="mock", max_iterations=2)
        self.agent = Agent(config=cfg, bus=self.bus, tasks=self.store,
                           meter=None, model_client=_NeverModel())
        self.agent.current_task_id = self.task.id
        piece = Subtask.new(
            parent_id=self.task.id, assigned_to="Writer",
            title="write prompts/first-30.md",
            spec={"output_path": "jobs/%s/prompts/first-30.md" % self.task.id})
        piece.state = SubtaskState.RUNNING
        self.store.save_subtask(piece)
        self.agent.current_subtask_id = piece.id
        (self.agent._piece_file_rel, self.agent._piece_file_abs,
         self.agent._piece_file_start) = self.agent._piece_file_snapshot()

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


class TestTheAssignmentSurvivesTheCompaction(_Harness):
    def test_the_assignment_is_restated_after_a_compaction(self) -> None:
        """THE FIX. The worker must not forget what it owes.

        The turn's assignment is the oldest thing in the context, so the
        compaction takes it first. The kernel puts it back.
        """
        ctx: list[dict] = [
            {"role": "system", "content": "you are a worker"},
            {"role": "user", "content": "YOUR ASSIGNMENT: write "
                                        "prompts/first-30.md for the job"},
        ]
        for i in range(60):
            ctx.append({"role": "assistant", "content": "thinking %d" % i})
            ctx.append({"role": "user", "content": "x" * 20000})
        self.agent._compact_context(ctx)
        text = "\n".join(str(m.get("content") or "") for m in ctx)
        want = "jobs/%s/prompts/first-30.md" % self.task.id
        self.assertIn(want, text,
                      "the assignment was not restated: %r" % (text[-400:],))
        self.assertIn("REMINDER", text,
                      "the restatement does not read as a reminder")
        self.assertIn("write_file", text,
                      "the restatement does not name the action")

    def test_nothing_is_restated_when_the_piece_owns_no_file(self) -> None:
        """THE FIX. The kernel only speaks for a piece that owns a file."""
        self.agent.current_subtask_id = ""
        ctx: list[dict] = [{"role": "user", "content": "hello"}]
        self.agent._restate_the_assignment(ctx)
        self.assertEqual(len(ctx), 1, "the kernel spoke without a piece")

    def test_the_restatement_names_the_path_not_a_basename(self) -> None:
        """THE FIX. The path is the whole file (v2.2.242)."""
        ctx: list[dict] = []
        self.agent._restate_the_assignment(ctx)
        self.assertEqual(len(ctx), 1)
        self.assertIn("jobs/%s/prompts/first-30.md" % self.task.id,
                      ctx[0]["content"])


if __name__ == "__main__":
    unittest.main()
