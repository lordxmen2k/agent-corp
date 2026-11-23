"""v2.2.246: THE TURN MUST END WITH ITS FILE.

    "jobs need to finnish there is no getting stuck unless its something
    like the API key stops working bots dont get to decide the completion
    of the job."

A piece owns a FILE. The worker was asked for that file, and the turn
ended with no file.

Live measurement -- the LumiGreet job (8d350c8a), v2.2.245 build, the
job's own traces:

    Programmer   398 model calls, 385 run_python, 46 read_file, 0 write
    Engineer     95 model calls, 111 run_python,  7 read_file, 0 write

and 162 turns across both jobs ended with "the worker wrote nothing this
turn". The cause is one line of kernel code: a SUCCESSFUL tool call
counted as progress (v2.2.9). ``run_python`` succeeds every single time,
so a worker that ran scripts and printed their output for a whole turn
was a worker MAKING PROGRESS -- and nothing in the loop ever said "the
file is still not there".

So the kernel now measures the FILE:

* a tool call that leaves the piece's file exactly as it was is NOT
  progress;
* the tool result carries the one instruction that matters -- the EXACT
  path to write -- so the model acts on the answer it is already reading.

These tests fail on the old tree: there was no note, and every
successful tool call counted as progress.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import paths as job_paths  # noqa: E402
from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


class _NeverModel:
    """These tests never call the model."""

    async def complete(self, *a, **k):  # noqa: ANN001, ANN201
        raise AssertionError("the model must not be called")


class _Harness(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp.name
        self.addCleanup(self._restore_env)
        self.cid = "c-v2246"
        root = Path(self._tmp.name) / "companies" / "companies" / self.cid
        (root / "workspace" / "jobs").mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(root / "tasks.json")
        self.task = Task.new(
            "LumiGreet",
            spec={"deliverable_spec": {"required_files": [
                "backend/src/worker.ts"], "entry": "backend/src/worker.ts"}},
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

    def _piece(self, name: str = "backend/src/worker.ts",
               revision_of: str = "") -> Subtask:
        spec = {"output_path": "jobs/%s/%s" % (self.task.id, name)}
        if revision_of:
            spec["revision_of"] = revision_of
        piece = Subtask.new(parent_id=self.task.id, assigned_to="Programmer",
                            title="write %s" % name, spec=spec)
        piece.state = SubtaskState.RUNNING
        self.store.save_subtask(piece)
        self.agent.current_subtask_id = piece.id
        return piece

    def _snapshot(self) -> None:
        (self.agent._piece_file_rel, self.agent._piece_file_abs,
         self.agent._piece_file_start) = self.agent._piece_file_snapshot()
        self.agent._piece_file_piece = self.agent._piece_file_piece_of(
            self.agent._piece_file_rel)

    def _write(self, name: str, body: str) -> Path:
        job = job_paths.job_dir(self.cid, self.task.id)
        path = job / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        return path


class TestTheTurnMustEndWithItsFile(_Harness):
    def test_the_tool_result_carries_the_note_and_the_exact_path(self) -> None:
        """THE FIX. The tool result says the file is not there, and where.

        On the old tree the tool result was just the script's output, so
        the model had no reason to stop running scripts.
        """
        self._piece()
        self._snapshot()
        out, moved = asyncio.run(
            self.agent._apply_piece_file_note({"stdout": "all good"}))
        self.assertIn("note", out, "the tool result carries no note: %r" % (out,))
        want = "jobs/%s/backend/src/worker.ts" % self.task.id
        self.assertIn(want, out["note"],
                      "the note does not name the exact path: %r" % (out["note"],))
        self.assertFalse(moved,
                         "a turn that produced no file is not progress")

    def test_the_note_is_the_first_thing_in_the_tool_result(self) -> None:
        """THE FIX. The result is cut to 8000 characters.

        A note at the END of a long script output would be cut off, and
        the one instruction that matters would be the one that is lost.
        """
        self._piece()
        self._snapshot()
        out, _moved = asyncio.run(
            self.agent._apply_piece_file_note({"stdout": "x" * 20000}))
        self.assertEqual(list(out.keys())[0], "note",
                         "the note is not first: %r" % (list(out.keys()),))
        self.assertIn("stdout", out, "the original result was lost")

    def test_writing_the_file_ends_the_nag(self) -> None:
        """THE FIX. Once the file is there, the kernel stops talking."""
        self._piece()
        self._snapshot()
        self._write("backend/src/worker.ts", "export const worker = 1;")
        out, moved = asyncio.run(
            self.agent._apply_piece_file_note({"stdout": "wrote it"}))
        self.assertNotIn("note", out, "the kernel nagged after the file: %r" % (out,))
        self.assertTrue(moved, "a turn that wrote the file is progress")

    def test_a_file_that_is_already_good_is_not_chased(self) -> None:
        """THE FIX. The hand-over owns a file the QC has not rejected.

        Telling the worker to write it again would make it rewrite good
        work -- and the file on disk is what the customer gets.
        """
        self._piece()
        self._snapshot()
        self._write("backend/src/worker.ts", "export const worker = 1;")
        out, moved = asyncio.run(
            self.agent._apply_piece_file_note({"stdout": "looked"}))
        self.assertNotIn("note", out, "the kernel chased a good file: %r" % (out,))
        self.assertTrue(moved, "the hand-over owns that file")

    def test_the_rejected_file_is_told_to_change(self) -> None:
        """THE FIX. The file on disk is the version the QC REJECTED.

        Then the worker still owes a NEW one, and the note has to say
        so -- otherwise the worker rewrites the same bytes and the QC
        rejects them again.
        """
        original = self._piece()
        body = "export const worker = 1; // the version the QC rejected"
        path = self._write("backend/src/worker.ts", body)
        original.qc_file_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()
        original.qc_content_hash = original.qc_file_hash
        # v2.2.335. THE FIXTURE CARRIES A REAL REJECTION OF ITS OWN FILE.
        #
        # The rejection used to be a hash and nothing else: no verdict and
        # no notes. That is the shape of a rejection that named NO defect,
        # and v2.2.335 says such a piece is not owed a rework -- so the
        # note would no longer be built. The rule this test guards (a file
        # the reviewer REALLY rejected is told to change) is still
        # tested, and only the case that changed moved.
        original.last_verdict = "fail"
        original.last_notes = (
            "the reviewer rejected backend/src/worker.ts: it does not "
            "close the bracket it opens.")
        self.store.save_subtask(original)
        revision = self._piece(revision_of=original.id)
        self._snapshot()
        out, moved = asyncio.run(
            self.agent._apply_piece_file_note({"stdout": "rewrote it"}))
        self.assertIn("note", out, "the kernel let the rejected file pass: %r" % (out,))
        self.assertIn("REJECTED", out["note"],
                      "the note does not say the file was rejected: %r" % (out["note"],))
        self.assertFalse(moved, "rewriting the rejected bytes is not progress")
        self.assertEqual(revision.id, self.agent.current_subtask_id)
        self.assertTrue(path.is_file())

    def test_the_nag_is_capped(self) -> None:
        """THE FIX. A correction the model ignores twice is a loop.

        The kernel says it three times and then stops saying it -- but
        the turn still does not count as progress, so the piece is
        re-dispatched instead of being left to rot.
        """
        self._piece()
        self._snapshot()
        notes = 0
        moved = True
        for _ in range(6):
            out, moved = asyncio.run(
                self.agent._apply_piece_file_note({"stdout": "still looking"}))
            if isinstance(out, dict) and out.get("note"):
                notes += 1
        self.assertEqual(notes, 3, "the kernel said it %d times" % notes)
        self.assertFalse(moved, "a turn with no file is still not progress")

    def test_a_role_that_owns_no_file_is_never_nagged(self) -> None:
        """THE FIX. The reviewer judges files; it does not write them."""
        self._piece()
        self.agent.config.role = "QC"
        self._snapshot()
        out, moved = asyncio.run(
            self.agent._apply_piece_file_note({"stdout": "verdict"}))
        self.assertNotIn("note", out, "the QC was told to write a file: %r" % (out,))
        self.assertTrue(moved)


if __name__ == "__main__":
    unittest.main()
