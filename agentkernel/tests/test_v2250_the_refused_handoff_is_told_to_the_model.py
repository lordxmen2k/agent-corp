"""v2.2.250: THE REFUSED HAND-OVER IS TOLD TO THE MODEL.

The kernel watches the declared deliverable between tool calls and, when
the file has stopped changing, hands it to the reviewer. The hand-over
can be REFUSED -- the piece is a revision and the worker wrote nothing
this turn, so the file on disk is still the version the reviewer
rejected.

The refusal was told to the worker by PUBLISHING A MESSAGE to its own
inbox. The worker is IN A TURN: the message is read in the NEXT turn.
So in the current turn the model saw a tool call that did nothing, and
tried again -- and again -- and again.

Live proof -- the LumiGreet job (8d350c8a), four seconds of log:

    20:55:50,456 hand-off on disk REFUSED ... README.md ... redo the work
    20:55:50,652 hand-off on disk REFUSED ... README.md ... redo the work
    20:55:50,891 hand-off on disk REFUSED ... worker.ts ... redo the work
    20:55:51,698 hand-off on disk REFUSED ... worker.ts ... redo the work
    20:55:52,747 ... 20:55:52,965 ... 20:55:53,124 ... 20:55:53,268 ...

Eight refusals, eight model calls, and then the piece failed for "not
redoing the work the QC asked for after 3 refusals".

So the refusal goes into the TOOL RESULT, where the model is already
reading.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import paths as job_paths  # noqa: E402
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
        self.cid = "c-v2250"
        root = Path(self._tmp.name) / "companies" / "companies" / self.cid
        (root / "workspace" / "jobs").mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(root / "tasks.json")
        self.task = Task.new(
            "LumiGreet",
            spec={"deliverable_spec": {"required_files": ["README.md"],
                                       "entry": "README.md"}},
            created_by="OWNER")
        self.store.save(self.task)
        self.bus = MessageBus(Path(self._tmp.name) / "messages.jsonl")
        cfg = AgentConfig(role="Writer", company_id=self.cid,
                          system_prompt="", inbox=self.bus.subscribe("Writer"),
                          preferred_model="mock", max_iterations=2)
        self.agent = Agent(config=cfg, bus=self.bus, tasks=self.store,
                           meter=None, model_client=_NeverModel())
        self.agent.current_task_id = self.task.id
        self.body = "# LumiGreet\n\nthe version the reviewer rejected\n"
        self.path = job_paths.job_dir(self.cid, self.task.id) / "README.md"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(self.body, encoding="utf-8")
        self.digest = hashlib.sha256(self.body.encode("utf-8")).hexdigest()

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

    def _revision(self) -> Subtask:
        """A revision piece whose file on disk is the REJECTED bytes."""
        old = Subtask.new(parent_id=self.task.id, assigned_to="Writer",
                           title="write README.md",
                           spec={"output_path": "jobs/%s/README.md" % self.task.id})
        old.qc_file_hash = self.digest
        old.qc_content_hash = self.digest
        # v2.2.335. THE FIXTURE CARRIES A REAL REJECTION OF ITS OWN FILE.
        #
        # The rejection used to be a hash and nothing else: no verdict and
        # no notes. That is the shape of a rejection that named NO defect,
        # and v2.2.335 says such a piece is not owed a rework -- so the
        # hand-over would no longer be refused. The rule this test guards
        # (the refused hand-over is told to the model, with the path and
        # the reason) is still tested, and only the case that changed
        # moved.
        old.last_verdict = "fail"
        old.last_notes = (
            "the reviewer rejected README.md: the contrast ratios are "
            "wrong: 1.50:1 is not readable.")
        old.state = SubtaskState.FAILED
        self.store.save_subtask(old)
        piece = Subtask.new(
            parent_id=self.task.id, assigned_to="Writer",
            title="redo README.md",
            spec={"output_path": "jobs/%s/README.md" % self.task.id,
                  "revision_of": old.id})
        piece.state = SubtaskState.RUNNING
        # The file was written BEFORE the piece existed, so the worker
        # wrote nothing in this turn: that is the case the hand-over
        # refuses.
        piece.created_at = time.time() + 30.0
        self.store.save_subtask(piece)
        self.agent.current_subtask_id = piece.id
        return piece


class TestTheRefusedHandoffIsToldToTheModel(_Harness):
    def test_the_refusal_note_says_why_and_says_what_to_do(self) -> None:
        """THE FIX. The model is told, in the turn it is in."""
        self._revision()
        handed = asyncio.run(self.agent._hand_off_deliverable_on_disk(None))
        self.assertFalse(handed, "the rejected bytes were handed over")
        note = self.agent._handoff_refusal_note
        self.assertTrue(note, "the refusal left no note for the model")
        self.assertIn("README.md", note, "the note does not name the file")
        self.assertIn("write_file", note, "the note does not name the action")
        self.assertIn("REFUSED", note, "the note does not say what happened")

    def test_the_note_names_the_path_the_worker_has_to_write(self) -> None:
        """THE FIX. The path is the whole file (v2.2.242)."""
        self._revision()
        asyncio.run(self.agent._hand_off_deliverable_on_disk(None))
        note = self.agent._handoff_refusal_note
        self.assertIn("jobs/%s/README.md" % self.task.id, note,
                      "the note does not name the exact path: %r" % (note,))


if __name__ == "__main__":
    unittest.main()
