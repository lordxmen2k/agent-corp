"""A BINARY DELIVERABLE IS WRITTEN BY THE TOOL THAT CAN WRITE IT (v2.2.318).

Found LIVE on the customer's own job, measured on the deployed v2.2.317
build, 2026-11-22: the LumiGreet job
``44c4247c-b201-4c5f-aa68-6a773cb85135`` (Software Developer Corp
``b0882d0f5ac3``).

WHAT HAPPENED

The kernel has a rule (v2.2.247) that refuses a script which cannot
produce the file a piece owes, and the refusal says::

    A script cannot produce your file, so this script did not run. ...
    Write the file now: write_file(path="...", content=...) with the
    finished file.

The rule is right for a TEXT deliverable: ``write_file`` can produce it.
And it is FALSE for a BINARY one -- ``write_file`` writes UTF-8 text, so
it cannot produce a PNG at all. The worker that follows the instruction
writes TEXT under a ``.png`` name, and the customer receives a file that
is not an image.

That is worse than a missing file, because nothing can see it: the
package check asks whether the file is THERE, and it IS there. The
manifest points at ``/icons/icon-192.png``, the file exists, and the app
the customer installs has no icon.

Live proof, from the job's own conversation -- the Programmer's attempts
at ``package-lock.json``::

    ERROR: A script cannot produce your file, so this script did not run.
    The file on disk is the version the QC REJECTED:
    jobs/44c4247c-.../package-lock.json ...

Forty pieces tried to produce that lockfile. The kernel refused the tool
that could produce it and pointed at the one that cannot.

THE RULE

A deliverable is written by the tool that CAN write it.

* A TEXT deliverable is written by ``write_file``. A script cannot
  produce it, and the kernel refuses the script -- because the model was
  exploring the project instead of writing, and the turn must end with
  its file.
* A BINARY deliverable is written by ``run_python``, which runs in the
  job's own folder and can write real bytes. The script is NOT refused,
  and the guidance says so.

The file still has to MOVE: a script that prints and does not write has
produced nothing, exactly like a read that prints and does not write.
So the nag and the turn-end check are unchanged.

These tests fail on the old tree on the ASSERTION.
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
    """One piece, over one file, in a store the kernel can read."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp.name
        self.addCleanup(self._restore_env)
        self.cid = "c-v2318b"
        root = Path(self._tmp.name) / "companies" / "companies" / self.cid
        (root / "workspace" / "jobs").mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(root / "tasks.json")
        self.task = Task.new(
            "LumiGreet",
            spec={"deliverable_spec": {
                "required_files": ["frontend/public/icons/icon-192.png"],
                "entry": "frontend/public/icons/icon-192.png"}},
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
        self.name = "frontend/public/icons/icon-192.png"
        self.rel = "jobs/%s/%s" % (self.task.id, self.name)
        self.path = job_paths.job_dir(self.cid, self.task.id) / self.name
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
        self.addCleanup(self._close_bus)

    def _close_bus(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _revision(self, name: str | None = None) -> Subtask:
        """A revision piece over a file that is ALREADY on disk."""
        rel = self.rel if name is None else "jobs/%s/%s" % (self.task.id, name)
        old = Subtask.new(parent_id=self.task.id, assigned_to="Programmer",
                           title="write %s" % rel,
                           spec={"output_path": rel})
        old.state = SubtaskState.FAILED
        self.store.save_subtask(old)
        piece = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="%s -- owed by the job (no owner)" % rel,
            # v2.2.334. The piece carries a rejection of its OWN file:
            # the bytes must change only when there is something to
            # answer, and the reviewer's notes have to name this file.
            spec={"output_path": rel, "revision_of": old.id,
                  "qc_feedback": ("FAIL -- %s is not a real image."
                                  % rel.rsplit("/", 1)[-1])})
        piece.state = SubtaskState.RUNNING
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

    def _read(self) -> ToolCall:
        return ToolCall(name="read_file", arguments={"path": self.rel})


class TestTheBinaryFileIsWrittenAsBinary(_Harness):
    """v2.2.318. THE TOOL THAT CAN WRITE IT."""

    def test_the_note_names_the_tool_that_can_write_a_png(self) -> None:
        self._revision()
        note, moved = asyncio.run(self.agent._piece_file_status())
        self.assertTrue(note, "the kernel said nothing about the file")
        self.assertFalse(moved, "the turn is treated as delivered")
        self.assertIn(self.rel, note,
                      "the note does not name the path: %r" % (note,))
        self.assertIn("run_python", note,
                      "the note does not name the action that can produce a "
                      "PNG: %r" % (note,))

    def test_the_script_is_not_refused_for_a_binary_file(self) -> None:
        """The premise of the refusal is FALSE for a PNG: write_file writes
        text, so it cannot produce one either."""
        self._revision()
        asyncio.run(self.agent._piece_file_status())
        out = asyncio.run(self.agent._piece_file_explore_refusal(self._script()))
        self.assertIsNone(out,
                          "the only tool that can write a PNG was refused: "
                          "%r" % (out,))

    def test_the_read_refusal_names_the_tool_that_can_write_it(self) -> None:
        self._revision()
        asyncio.run(self.agent._piece_file_status())
        self.agent._piece_file_reads = 99
        out = asyncio.run(self.agent._piece_file_explore_refusal(self._read()))
        self.assertIsNotNone(out, "the read was allowed: %r" % (out,))
        self.assertIn("run_python", out.get("note", ""),
                      "the read refusal does not name the tool that can "
                      "produce the file: %r" % (out.get("note"),))


class TestTheOldCasesStillHold(_Harness):
    """A change that widens a feature must also prove the old case works."""

    def test_a_text_file_is_still_written_with_write_file(self) -> None:
        """The old case still works: a YAML file is text."""
        name = "infra/compose.production.yaml"
        path = job_paths.job_dir(self.cid, self.task.id) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("services:\n  api:\n    build: ./backend\n",
                        encoding="utf-8")
        self.name = name
        self.rel = "jobs/%s/%s" % (self.task.id, name)
        self.path = path
        self._revision(name)
        note, _moved = asyncio.run(self.agent._piece_file_status())
        self.assertIn("write_file", note,
                      "the note does not name the action: %r" % (note,))

    def test_the_script_is_still_refused_for_a_text_file(self) -> None:
        """Twenty-five scripts is not a turn of work, and that rule stands."""
        name = "infra/compose.production.yaml"
        path = job_paths.job_dir(self.cid, self.task.id) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("services:\n  api:\n    build: ./backend\n",
                        encoding="utf-8")
        self.name = name
        self.rel = "jobs/%s/%s" % (self.task.id, name)
        self.path = path
        self._revision(name)
        asyncio.run(self.agent._piece_file_status())
        out = asyncio.run(self.agent._piece_file_explore_refusal(self._script()))
        self.assertIsNotNone(out,
                             "the script was allowed for a TEXT file: %r"
                             % (out,))
        self.assertEqual(out.get("refused"), "exploring_instead_of_writing")

    def test_a_file_that_moved_is_not_told_anything(self) -> None:
        """Good work on disk is not a reason to rewrite it."""
        piece = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="write %s" % self.rel,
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


if __name__ == "__main__":
    unittest.main()
