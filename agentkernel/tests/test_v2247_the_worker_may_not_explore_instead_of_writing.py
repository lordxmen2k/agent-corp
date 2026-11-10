"""v2.2.247: THE WORKER MAY NOT EXPLORE INSTEAD OF WRITING.

    "jobs need to finnish there is no getting stuck unless its something
    like the API key stops working bots dont get to decide the completion
    of the job."

v2.2.246 put the truth in the tool result -- "your piece is ONE FILE and
it is NOT on disk yet: jobs/<id>/<file>" -- and the model read it and ran
another script anyway. Live proof, the LumiGreet job (8d350c8a) on the
v2.2.246 build, the Programmer's own traces:

    run_python -> the result starts with the note
    read_file  -> backend/src/domain.ts
    run_python -> grep conversation.jsonl for "server.ts" (59 hits)
    run_python -> unzip the deliverable
    run_python -> print config.ts exports

Five tool calls, zero writes.

A NOTE is advice. A REFUSAL is a rule. So the kernel now refuses the one
tool that cannot produce the deliverable -- a script -- once it has said
the file is not there, and the refusal names the file to write instead.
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
from agentkernel.agent import Agent, AgentConfig  # noqa: E402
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
        self.cid = "c-v2247"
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

    def _write(self, name: str, body: str) -> Path:
        job = job_paths.job_dir(self.cid, self.task.id)
        path = job / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        return path

    def _script(self, code: str = "print(1)") -> ToolCall:
        return ToolCall(name="run_python", arguments={"code": code})


class TestTheWorkerMayNotExploreInsteadOfWriting(_Harness):
    def test_one_free_look_is_allowed(self) -> None:
        """The model may read the project before it writes.

        The refusal starts AFTER the kernel has said "your file is not
        there". Before that, a script is a legitimate way to look.
        """
        self._piece()
        out = asyncio.run(self.agent._piece_file_explore_refusal(self._script()))
        self.assertIsNone(out, "the first look was refused: %r" % (out,))

    def test_the_script_is_refused_once_the_file_is_known_to_be_missing(self) -> None:
        """THE FIX. A script cannot produce the file the piece owes."""
        self._piece()
        # The kernel has said the file is not there.
        note, _moved = asyncio.run(self.agent._piece_file_status())
        self.assertTrue(note, "the note did not fire")
        self.assertIn("write_file", note, "the note does not name the action")
        out = asyncio.run(self.agent._piece_file_explore_refusal(self._script()))
        self.assertIsNotNone(out, "the script was allowed after the note")
        self.assertEqual(out.get("refused"), "exploring_instead_of_writing")
        want = "jobs/%s/backend/src/server.ts" % self.task.id
        self.assertIn(want, out.get("note", ""),
                      "the refusal does not name the file: %r" % (out.get("note"),))
        self.assertIn("error", out, "the refusal is not an error")

    def test_the_refusal_is_counted_so_the_turn_can_end(self) -> None:
        """THE FIX. A worker that will not write does not get the budget.

        Two refusals and the turn ends -- the same rule as any other
        repeated refusal (v2.2.105).
        """
        self._piece()
        asyncio.run(self.agent._piece_file_status())
        asyncio.run(self.agent._piece_file_explore_refusal(self._script("a")))
        self.assertEqual(self.agent._piece_explore_refusals, 1)
        asyncio.run(self.agent._piece_file_explore_refusal(self._script("b")))
        self.assertEqual(self.agent._piece_explore_refusals, 2)

    def test_a_file_that_is_there_is_never_refused(self) -> None:
        """THE FIX. Once the file is on disk, the worker may work."""
        self._piece()
        asyncio.run(self.agent._piece_file_status())
        self._write("backend/src/server.ts", "export const server = 1;")
        out = asyncio.run(self.agent._piece_file_explore_refusal(self._script()))
        self.assertIsNone(out, "a worker with its file was refused: %r" % (out,))

    def test_a_worker_with_no_piece_is_never_refused(self) -> None:
        """THE FIX. A worker that owns no file owes no file."""
        self._piece()
        self.agent.current_subtask_id = None
        out = asyncio.run(self.agent._piece_file_explore_refusal(self._script()))
        self.assertIsNone(out, "a worker with no piece was refused: %r" % (out,))


if __name__ == "__main__":
    unittest.main()
