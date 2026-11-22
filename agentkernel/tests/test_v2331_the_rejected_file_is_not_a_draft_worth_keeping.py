"""A FILE THE QC REJECTED IS NOT A DRAFT WORTH KEEPING (v2.2.331).

Found LIVE, in the customer's own job (company ``b0882d0f5ac3``, job
``44c4247c-b201-4c5f-aa68-6a773cb85135``), measured on the deployed
v2.2.330 build on 2026-11-22.

WHAT HAPPENED
-------------

v2.2.330 fixed the contradiction -- the kernel told the worker to READ
THE FILE and then refused the read -- and the fix WORKED: the worker
read the file it was told to read, and wrote a new version of it.

And then the keep-the-best rule refused the new version:

    kept the best draft for jobs/44c4247c-.../README.md: the candidate
        was worse (it is shorter than the draft already on disk
        (2155 words < 5614 words))
    hand-off on disk REFUSED for 44c4247c: the file at
        jobs/.../README.md is the version the QC REJECTED (content hash
        fbf5a4f1d8ef8be70eb2ef8d5d09a689)
    hand-off on disk REFUSED and CAPPED for 44c4247c: the worker did not
        redo the work the QC asked for after 3 refusals -- failing the
        piece and ENDING this file's rework: it is not planned again

The file on disk was the version the QC REFUSED. The reviewer had said
what was wrong with it, and the worker's rewrite was the attempt to fix
it -- and the rule kept the refused bytes because the fix was SHORTER.

"shorter than the version the reviewer rejected" is not a bar worth
keeping. The job does not want those bytes.

THE RULE
--------

**A file that is the version the QC rejected is not a draft worth
keeping.** The worker's rewrite of it lands, whatever its size.

The reader is ``rejected_bytes_on_disk`` -- the SAME reader the
hand-over gate asks, so the rule and the gate cannot disagree about
which bytes are the rejected ones.

This test fails on the old tree on the ASSERTION and not on an import.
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
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402

CID = "co-v2331"
NAME = "README.md"
#: The version the QC REJECTED: long.
REJECTED = ("# LumiGreet\n\n" + ("A long paragraph of documentation. " * 40)
            + "\n")
#: The worker's rewrite: SHORTER. With no deterministic checks to
#: compare, a shorter candidate is "strictly worse" -- which is how the
#: rejected bytes won every comparison on the live job.
REWRITE = "# LumiGreet\n\nA short fix.\n"


class _Stub:
    def __init__(self) -> None:
        self.calls: list[dict] = []


class _Harness:
    """A job, a REVISION piece, the piece it replaces, and the file.

    The harness models the live shape exactly: the file on disk is the
    version the QC rejected, the revision piece carries
    ``spec.revision_of`` pointing at the rejected piece, and that piece
    carries the hash of the ONE file the QC judged.

    ``rejected`` says whether the QC recorded that hash. When it does
    not, the file on disk is NOT the rejected version -- and the
    keep-the-best rule must still protect it.
    """

    def __init__(self, case: unittest.TestCase, on_disk: str,
                 rejected: bool = True, role: str = "NotARole") -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        case.addCleanup(lambda: tmp.cleanup())
        old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = tmp.name
        case.addCleanup(_Harness._restore_env, old)
        self.root = Path(tmp.name)
        company_root = job_paths.resolve_company_root(CID)
        (company_root / "workspace" / "jobs").mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(str(company_root / "tasks.json"))
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)

        self.path = (job_paths.job_dir(CID, self.task.id) / NAME)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(on_disk, encoding="utf-8")

        # The piece the QC ruled on: it carries the hash of the ONE file
        # the QC judged (v2.2.174).
        self.old = Subtask.new(
            parent_id=self.task.id, assigned_to=role,
            title="write %s" % NAME,
            spec={"output_path": "jobs/%s/%s" % (self.task.id, NAME)})
        self.old.deliverable_path = "jobs/%s/%s" % (self.task.id, NAME)
        if rejected:
            self.old.qc_file_hash = hashlib.sha256(
                self.path.read_bytes()).hexdigest()
            self.old.qc_content_hash = self.old.qc_file_hash
        self.old.transition(SubtaskState.FAILED, by="QC")
        self.store.save_subtask(self.old)

        # The revision: it replaces the rejected piece.
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to=role,
            title="redo %s" % NAME,
            spec={"output_path": "jobs/%s/%s" % (self.task.id, NAME),
                  "revision_of": self.old.id,
                  "qc_feedback": "the reviewer rejected the last version"})
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(self.sub)

        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = CID
        case.addCleanup(self.close)
        self.written: set[str] = set()

    def ctx(self) -> ToolContext:
        return ToolContext(
            role="Programmer", company_id=CID, bus=self.bus, tasks=self.store,
            state=_Stub(), meter=None, current_task_id=self.task.id,
            current_subtask_id=self.sub.id, turn_written_paths=self.written)

    def write(self, content: str) -> dict:
        from agentkernel.tools import _write_file
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_write_file.fn(
                {"path": "jobs/%s/%s" % (self.task.id, NAME),
                 "content": content}, self.ctx()))
        finally:
            loop.close()

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _restore_env(old: str | None) -> None:
        if old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = old


class TestTheRejectedFileIsNotKept(unittest.TestCase):
    """THE FIX."""

    def test_the_rewrite_of_a_rejected_file_lands(self) -> None:
        """THE LIVE CASE. The rejected bytes won every comparison."""
        harness = _Harness(self, REJECTED, rejected=True)
        out = harness.write(REWRITE)
        self.assertNotIn(
            "kept_existing", out,
            "the file on disk was the version the QC REJECTED, so it is not "
            "a draft worth keeping: the reviewer said what was wrong with "
            "it, and the worker's rewrite is the attempt to fix it. The "
            "rule kept the refused bytes because the fix was SHORTER, the "
            "hand-over was refused for an unchanged hash, the cap was "
            "spent, and the file's rework ended with the REJECTED content "
            "on disk. out=%r" % (out,))
        self.assertIn("A short fix.",
                      harness.path.read_text(encoding="utf-8"),
                      "the rewrite did not land on disk")


class TestTheOldCasesStillHold(unittest.TestCase):
    """A change that widens a feature must also prove the old case works."""

    def test_a_file_that_was_never_rejected_is_still_kept(self) -> None:
        """THE OLD CASE. Keep-the-best still protects a good draft."""
        harness = _Harness(self, REJECTED, rejected=False)
        out = harness.write(REWRITE)
        self.assertIn(
            "kept_existing", out,
            "the keep-the-best rule still protects a draft that nobody "
            "rejected: a shorter rewrite of a good file must not replace "
            "it. out=%r" % (out,))

    def test_a_whole_file_that_was_never_rejected_is_still_kept(self) -> None:
        """THE OLD CASE. A shorter rewrite of a good file is refused."""
        harness = _Harness(self, "export const x = 1;\n" * 4, rejected=False)
        out = harness.write("export const x = 2;\n")
        self.assertIn(
            "kept_existing", out,
            "a shorter rewrite of a good file must not replace it. out=%r"
            % (out,))


if __name__ == "__main__":
    unittest.main()
