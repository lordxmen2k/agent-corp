"""v2.2.256: THE OLD VERSION IS ALSO A FILE THE WORKER MUST WRITE.

    "I asked you to fix it all why you give me excuses and unfinished jobs"
    "All this is your garbage, nothing works:"

THE LIVE PROOF -- the LumiGreet job (8d350c8a), the Programmer's own
traces, 2026-10-29 02:03:15-02:03:27, the piece for
``infra/compose.production.yaml``:

    read_file   x 5
    run_python  x 25
    write_file  x 0

TWENTY-FIVE scripts and not one write. And the kernel had said NOTHING
about the file, so nothing stopped the scripts.

WHY THE KERNEL SAID NOTHING. v2.2.246 put the truth in the tool result
("your piece is ONE FILE and it is NOT on disk yet: <path>"), and
v2.2.247 refused the script that cannot produce the file. But the note
was withheld whenever the file on disk could not be PROVEN to be the
version the reviewer rejected -- and the file WAS on disk: it was the
old version. So the note did not fire, the refusal did not fire, and
the worker explored until the turn ran out.

The hand-over gate never asked that question. It refuses when the
worker wrote NOTHING this turn. So the kernel had TWO tests for ONE
fact and only ONE of them spoke: the gate refused at the END of the
turn, and the model -- in the MIDDLE of the turn -- was never told.

And the note the gate left behind LIED. It said "the file at <path> is
still the version the reviewer rejected. Write it NOW, with the fixes
the reviewer asked for" -- for a piece the reviewer never ruled on,
with no notes at all. That is the customer's paste, word for word:

    There are no reviewer notes for this file.

So:

1. A REVISION piece whose file has not moved this turn is TOLD, and the
   script that cannot produce it is REFUSED.
2. The note says what is TRUE: "the version the QC REJECTED" only when
   the reviewer ruled on it; "you wrote nothing this turn" when it did
   not.
3. There is ONE builder for the redo message -- ``revision_redo_note``
   -- and it names the path and the action in every variant.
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
from agentkernel.model_client import ToolCall  # noqa: E402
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
        self.cid = "c-v2256"
        root = Path(self._tmp.name) / "companies" / "companies" / self.cid
        (root / "workspace" / "jobs").mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(root / "tasks.json")
        self.task = Task.new(
            "LumiGreet",
            spec={"deliverable_spec": {
                "required_files": ["infra/compose.production.yaml"],
                "entry": "infra/compose.production.yaml"}},
            created_by="OWNER")
        self.store.save(self.task)
        self.bus = MessageBus(Path(self._tmp.name) / "messages.jsonl")
        cfg = AgentConfig(role="Programmer", company_id=self.cid,
                          system_prompt="",
                          inbox=self.bus.subscribe("Programmer"),
                          preferred_model="mock", max_iterations=2)
        self.agent = Agent(config=cfg, bus=self.bus, tasks=self.store,
                           meter=None, model_client=_NeverModel())
        self.agent.current_task_id = self.task.id
        self.name = "infra/compose.production.yaml"
        self.rel = "jobs/%s/%s" % (self.task.id, self.name)
        self.body = "services:\n  api:\n    build: ./backend\n"
        path = job_paths.job_dir(self.cid, self.task.id) / self.name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.body, encoding="utf-8")
        self.path = path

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

    def _revision(self, judged: bool = False) -> Subtask:
        """A revision piece over a file that is ALREADY on disk.

        ``judged=False`` is the live case: the reviewer never ruled on
        this file, so nothing can PROVE the bytes on disk are "the
        version the QC rejected" -- and the worker still has to write a
        new one.
        """
        old = Subtask.new(parent_id=self.task.id, assigned_to="Programmer",
                           title="write %s" % self.name,
                           spec={"output_path": self.rel})
        old.state = SubtaskState.FAILED
        if judged:
            # The hash of the BYTES ON DISK -- the kernel hashes the file,
            # so the test has to hash the file.
            digest = hashlib.sha256(self.path.read_bytes()).hexdigest()
            old.qc_file_hash = digest
            old.qc_content_hash = digest
        self.store.save_subtask(old)
        piece = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="%s -- owed by the job (no owner)" % self.name,
            # v2.2.334. THE PIECE CARRIES A REJECTION OF ITS OWN FILE.
            #
            # The rule this file guards used to be "a REVISION piece whose
            # file has not moved is told to write it". v2.2.334 narrows
            # it: the bytes must change only when there is something to
            # ANSWER, and the reviewer's notes have to name THIS file
            # (the same reader the brief uses). A revision with nothing
            # to answer is handed over as it is -- which is what stopped
            # the customer's LumiGreet job from rewriting fourteen whole
            # files with nothing to say about them.
            #
            # So the fixture carries a REAL rejection of its own file, and
            # the rule it tests is the rule that must still hold.
            spec={"output_path": self.rel, "revision_of": old.id,
                  "qc_feedback": ("FAIL -- %s does not define the api "
                                  "service." % self.name)})
        piece.state = SubtaskState.RUNNING
        # The file was written BEFORE the piece existed, so the worker
        # wrote nothing in this turn.
        piece.created_at = time.time() + 30.0
        self.store.save_subtask(piece)
        self.agent.current_subtask_id = piece.id
        (self.agent._piece_file_rel, self.agent._piece_file_abs,
         self.agent._piece_file_start) = self.agent._piece_file_snapshot()
        self.agent._piece_file_piece = self.agent._piece_file_piece_of(
            self.agent._piece_file_rel)
        return piece

    def _script(self, code: str = "print(1)") -> ToolCall:
        return ToolCall(name="run_python", arguments={"code": code})


class TestTheOldVersionIsAlsoAFileToWrite(_Harness):
    def test_the_kernel_speaks_about_the_file_that_did_not_move(self) -> None:
        """THE FIX. The file on disk is the OLD one, and the worker is told."""
        self._revision()
        note, moved = asyncio.run(self.agent._piece_file_status())
        self.assertTrue(note, "the kernel said nothing about the file")
        self.assertFalse(moved, "the turn is treated as delivered")
        self.assertIn(self.rel, note,
                      "the note does not name the path: %r" % (note,))
        self.assertIn("write_file", note,
                      "the note does not name the action: %r" % (note,))

    def test_the_script_that_cannot_produce_the_file_is_refused(self) -> None:
        """THE FIX. Twenty-five scripts is not a turn of work."""
        self._revision()
        asyncio.run(self.agent._piece_file_status())
        out = asyncio.run(self.agent._piece_file_explore_refusal(self._script()))
        self.assertIsNotNone(out, "the script was allowed: %r" % (out,))
        self.assertEqual(out.get("refused"), "exploring_instead_of_writing")
        self.assertIn(self.rel, out.get("note", ""),
                      "the refusal does not name the file: %r" % (out.get("note"),))

    def test_the_note_does_not_claim_a_verdict_that_does_not_exist(self) -> None:
        """THE FIX. THE CUSTOMER'S PASTE, SAID BACK TO US."""
        self._revision(judged=False)
        note, _moved = asyncio.run(self.agent._piece_file_status())
        self.assertNotIn("REJECTED", note,
                         "the note calls an unjudged file a rejection: %r" % (note,))
        self.assertNotIn("the fixes the reviewer asked for", note,
                         "the note asks for notes that do not exist: %r" % (note,))

    def test_a_file_the_reviewer_rejected_still_says_so(self) -> None:
        """THE FIX. The real rejection keeps its wording (v2.2.253)."""
        self._revision(judged=True)
        note, _moved = asyncio.run(self.agent._piece_file_status())
        self.assertIn("REJECTED", note,
                      "the real rejection lost its wording: %r" % (note,))
        self.assertIn("write_file", note,
                      "the note does not name the action: %r" % (note,))

    def test_a_piece_that_is_not_a_revision_is_not_told_to_rewrite(self) -> None:
        """THE FIX. Good work on disk is not a reason to rewrite it."""
        piece = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="write %s" % self.name,
            spec={"output_path": self.rel})
        piece.state = SubtaskState.RUNNING
        self.store.save_subtask(piece)
        self.agent.current_subtask_id = piece.id
        (self.agent._piece_file_rel, self.agent._piece_file_abs,
         self.agent._piece_file_start) = self.agent._piece_file_snapshot()
        self.agent._piece_file_piece = self.agent._piece_file_piece_of(
            self.agent._piece_file_rel)
        note, _moved = asyncio.run(self.agent._piece_file_status())
        self.assertEqual("", note,
                         "a worker whose file is on disk was told to rewrite it")


class TestTheRefusalNoteIsTrue(_Harness):
    def test_the_refusal_does_not_claim_a_rejection_that_did_not_happen(self) -> None:
        """THE FIX. No reviewer notes means no claim of a rejection."""
        self._revision(judged=False)
        handed = asyncio.run(self.agent._hand_off_deliverable_on_disk(None))
        self.assertFalse(handed, "the old bytes were handed over")
        note = self.agent._handoff_refusal_note
        self.assertTrue(note, "the refusal left no note for the model")
        self.assertNotIn("the version the reviewer rejected", note,
                         "the note claims a verdict that does not exist: %r" % (note,))
        self.assertNotIn("the fixes the reviewer asked for", note,
                         "the note asks for notes that do not exist: %r" % (note,))

    def test_the_refusal_names_the_path_and_the_action(self) -> None:
        """THE FIX. A worker cannot write a file it is not given."""
        self._revision(judged=False)
        asyncio.run(self.agent._hand_off_deliverable_on_disk(None))
        note = self.agent._handoff_refusal_note
        self.assertIn("REFUSED", note, "the note does not say what happened")
        self.assertIn(self.rel, note, "the note does not name the path: %r" % (note,))
        self.assertIn("write_file", note, "the note does not name the action: %r" % (note,))


if __name__ == "__main__":
    unittest.main()
