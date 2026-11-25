"""v2.2.350 -- A PIECE THAT OWNS A FOLDER IS NOT A PIECE.

THE MEASUREMENT
---------------
The NimbusDesk eval job (``bfbd7daa``), measured on the build that ships
(v2.2.349), 2026-11-25. The brief declares six files and the job's file
set was fixed (v2.2.349), so the plan was small: six pieces for six
files, plus the packaging piece the COO's plan added.

**THE PACKAGING PIECE OWNED THE JOB FOLDER.** The kernel's own pin puts
a packaging piece's file at ``jobs/<task>/`` (v2.2.302: "a packaging
piece owns the JOB FOLDER: it is a check, not a file"). That path is a
DIRECTORY. No worker can produce it, and the kernel refused every
attempt::

    16:50:36 piece file not written: refusing run_python for Programmer
           (piece 6c36c88c) -- the file is jobs/bfbd7daa-.../ and a
           script cannot produce it

Eleven refusals, over fifty minutes, across two pieces (65d4b619 and
6c36c88c -- one per re-plan). The kernel re-dispatched the SAME
impossible piece::

    16:36:18 piece not done: Programmer produced nothing for piece
           65d4b619 -- re-dispatching it (attempt 1/2)

**AND THEN THE JOB HUNG.** A piece that is ``running`` counts as
"still working", so the QC's re-plan ask waited for a piece that can
never be handed over::

    17:24:50 qc_fail for task bfbd7daa is DEFERRED: 1 piece(s) are
           still working; the re-plan ask waits for them

The job had four minutes of its hour left. It shipped nothing, and the
runner scored it 0.000 while the six declared files sat on disk, correct,
at 0.700.

THE RULE
--------
**A PIECE THAT OWNS A FOLDER IS A CHECK, NOT A WORKER PIECE.** It can
never be handed over, so it must not block: not the ship gate, not the
re-plan ask, not the QC's fail ask. And it must not be re-dispatched --
a path that ends without changing the state of the stuck thing is a
dead end.

The rule already existed in two places (v2.2.181 in the replacement
plan, v2.2.182 in the ship gate) and they were not on these doors --
and they DISAGREED, because the bus one used the old proxy that reads
``Dockerfile`` as a folder. So there is ONE reader now
(``paths.piece_owns_a_folder``) and every door asks it.

This file proves the fix, and it is RED on the tree that ships.
"""
import asyncio
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import Agent  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


class _StubState:
    def __init__(self) -> None:
        self.calls: list = []


class _FolderJobCase(unittest.TestCase):
    """A job with a FAILED piece and a RUNNING piece that owns a folder."""

    CID = "co-test"
    JOB = "job-1"

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.base = self.root / "companies" / self.CID
        self.base.mkdir(parents=True, exist_ok=True)
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.CID
        self.store = TaskStore(self.base / "tasks.json")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self._write_the_job()

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data

    # -- the job ---------------------------------------------------------
    def _write_the_job(self) -> None:
        import time as _t
        old = _t.time() - 3600
        t = Task(id=self.JOB, title="a job", spec={},
                 state=TaskState.QC_REVIEW, created_at=old, updated_at=old,
                 created_by="OWNER")
        self.store.save(t)
        self.failed = self._piece("the script", "nimbusdesk-app.js",
                                  SubtaskState.FAILED, verdict="fail")
        # THE PACKAGING PIECE: the kernel's own pin puts a packaging
        # piece's file at the JOB FOLDER (v2.2.302). It is a directory.
        self.folder = self._piece("package the app",
                                  "jobs/%s/" % self.JOB,
                                  SubtaskState.RUNNING)

    def _piece(self, title: str, path: str, state: SubtaskState,
               verdict: str = "") -> Subtask:
        import time as _t
        sub = Subtask.new(self.JOB, "Programmer", title,
                           {"output_path": path}, final=False)
        sub.state = state
        sub.last_verdict = verdict
        sub.created_at = _t.time() - 3600
        sub.updated_at = _t.time() - 3600
        self.store._subtasks[sub.id] = sub
        self.store._save_subtasks()
        return sub

    def _ctx(self) -> ToolContext:
        return ToolContext(
            role="QC", company_id=self.CID, bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.JOB,
            current_subtask_id=None)

    def _state_of(self, sub: Subtask) -> str:
        return str(getattr(sub.state, "value", sub.state) or "")

    def _owns_a_folder(self, sub: Subtask) -> bool:
        """Ask the reader, whichever signature it has.

        The OLD reader took one argument; the NEW one also takes the
        company and the job, so the filesystem can be consulted. What
        the test is about is the ANSWER, not the signature -- so the
        test asks the old way when that is all there is.
        """
        from agentkernel.bus import _piece_owns_a_folder
        try:
            return bool(_piece_owns_a_folder(sub, self.CID, self.JOB))
        except TypeError:
            return bool(_piece_owns_a_folder(sub))


class TestTheOneReader(_FolderJobCase):
    """ONE reader, so two doors cannot disagree."""

    def test_a_file_with_no_extension_is_not_a_folder(self):
        """THE KEPT INVARIANT, AND THE OLD PROXY'S BUG.

        The bus used to answer "does this piece own a folder?" with the
        PROXY -- "the last segment of the path has no dot in it" -- so a
        piece that owned ``Dockerfile`` was read as a folder piece. The
        v2.2.323 rule is the truth: a file with no extension is still a
        file.
        """
        from agentkernel.bus import _piece_owns_a_folder
        sub = Subtask.new(self.JOB, "Programmer", "the image",
                          {"output_path": "jobs/%s/Dockerfile" % self.JOB},
                          final=False)
        self.assertFalse(
            self._owns_a_folder(sub),
            "Dockerfile is a FILE: the proxy that read it as a folder "
            "made the kernel treat the piece that writes it as a piece "
            "no worker can do")

    def test_the_job_folder_is_a_folder(self):
        """The packaging piece owns the JOB FOLDER (v2.2.302)."""
        from agentkernel.bus import _piece_owns_a_folder
        sub = Subtask.new(self.JOB, "Programmer", "package the app",
                          {"output_path": "jobs/%s/" % self.JOB},
                          final=False)
        self.assertTrue(
            self._owns_a_folder(sub),
            "the job folder is a DIRECTORY: no worker can produce it, so "
            "the piece that owns it is a check and not a deliverable")


class TestTheFolderPieceEndsInAState(_FolderJobCase):
    """A path that ends without changing the state of the stuck thing is
    a dead end."""

    def test_a_folder_piece_is_failed_and_not_re_dispatched(self):
        """THE DEFECT: the kernel re-dispatched the impossible piece."""
        from agentkernel.agent import Agent as _Agent

        class _StubAgent:
            _piece_redispatch_count = _Agent._piece_redispatch_count

            def _piece_correction_text(self, piece: Subtask) -> str:
                return ""

            def __init__(self, case: "_FolderJobCase") -> None:
                self.tasks = case.store
                self.bus = case.bus
                self.config = types.SimpleNamespace(
                    role="Programmer", company_id=case.CID)
                self.current_task_id = case.JOB

        piece = self.folder
        messages: list = []
        what = asyncio.new_event_loop().run_until_complete(
            _Agent._redispatch_unfinished_piece(
                _StubAgent(self), piece, messages))
        self.assertEqual(
            what, "failed",
            "a piece that owns a FOLDER is not a piece a worker can do: "
            "re-dispatching it produces the SAME impossible piece, and the "
            "NimbusDesk job burned fifty minutes and eleven refusals on "
            "exactly that loop")
        self.assertEqual(
            self._state_of(piece), "failed",
            "the piece must END IN A STATE: a folder piece that is still "
            "running is a piece the re-plan ask waits for, and the job "
            "waits for ever for a piece that can never be handed over")


class TestTheRePlanIsNotDeferredForAFolderPiece(_FolderJobCase):
    """The gate that waits for the job to be quiet must not wait for a
    piece nobody can do."""

    def test_the_re_plan_ask_is_published(self):
        """THE DEADLOCK: the ask waited for the folder piece."""
        from unittest.mock import patch

        published: list = []

        async def _publish(task_id: str) -> bool:
            published.append(task_id)
            return True

        self.bus._replan_asked[self.JOB] = 0
        self.bus._replan_asked_at[self.JOB] = 0.0
        with patch.object(self.bus, "_publish_a_revision_request", _publish):
            asyncio.new_event_loop().run_until_complete(
                self.bus._request_a_replan_for_failed_pieces(self.JOB))
        self.assertTrue(
            published,
            "the re-plan ask must NOT wait for a piece that owns a "
            "folder: it can never be handed over, so waiting for it means "
            "the ask is never made and the job hangs -- the NimbusDesk "
            "job sat in qc_review for its last four minutes saying "
            "'the re-plan ask waits for them'")

    def test_the_qc_fail_ask_is_published(self):
        """THE OTHER DOOR: the QC's fail ask waited for it too."""
        from agentkernel.tools import _emit_qc_failed
        ctx = self._ctx()
        queue = self.bus.get_wakeup_queue("CEO")
        asyncio.new_event_loop().run_until_complete(
            _emit_qc_failed(self.JOB, ctx))
        self.assertTrue(
            queue.qsize() > 0,
            "the qc_fail event must NOT be deferred for a piece that owns "
            "a folder: the QC's verdict is recorded, the re-plan ask is "
            "the only thing that follows it, and deferring that ask is "
            "how the job hung")

    def test_a_real_file_with_no_extension_still_defers_the_re_plan(self):
        """THE KEPT INVARIANT: the fix must not let real work through."""
        from unittest.mock import patch

        published: list = []

        async def _publish(task_id: str) -> bool:
            published.append(task_id)
            return True

        running = self._piece("write the image", "Dockerfile",
                              SubtaskState.RUNNING)
        self.bus._replan_asked[self.JOB] = 0
        self.bus._replan_asked_at[self.JOB] = 0.0
        with patch.object(self.bus, "_publish_a_revision_request", _publish):
            asyncio.new_event_loop().run_until_complete(
                self.bus._request_a_replan_for_failed_pieces(self.JOB))
        self.assertFalse(
            published,
            "a piece that owns a REAL FILE is still work in flight, and the "
            "re-plan must still wait for it: the plan replaces the pieces "
            "it names, and asking while a worker is writing throws that "
            "work away")
        self.assertEqual(
            self._state_of(running), "running",
            "the piece is untouched: the fix is about folder pieces only")


if __name__ == "__main__":
    unittest.main()
