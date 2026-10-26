"""A FILE NOBODY OWNS IS NOBODY'S JOB TO PRODUCE (v2.2.169).

Found LIVE, on the deployed v2.2.165 build, by the measurement's first
brief: the Tico Coffee brew calculator (job ``b4751f79``).

The plan reconcile superseded three orphan pieces:

    plan-reconcile: task b4751f79 -- superseded 3 orphan piece(s):
    caf08ef9, 51ae5435, 38daee74

One of them was the PROGRAMMER, and it owned ``index.html`` -- a file the
job DECLARED. The plan did not replace it. So ``index.html`` was a file
the job was still owed, it was not on disk, and NOBODY owned it any
more.

The kernel then did what it always does with a file nobody owns: it
asked the piece that WAS working to write it. The Designer, whose piece
was ``design-spec.md``, was told it still owed ``index.html``:

    asked Designer to finish the deliverable set for 9b554536 --
    missing: jobs/b4751f79-d4bf-4769-9253-41a976fee407/index.html

and it failed for it. That is the v2.2.160 disaster again -- "the
COPYWRITER -- whose piece was ``tips.md`` -- was told it still owed
``index.html``" -- in a path v2.2.160 did not cover, because v2.2.160
fixed who SHIPS and not who may be ORPHANED.

THE RULE: a piece that owns a file the job is still owed is not an
orphan. It is the last owner of that file, and dropping it does not
clean up -- it makes the file nobody's.

These tests fail on the old tree on the ASSERTION: the old reconcile
superseded the piece, and the failure has to say which piece it
superseded.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

CID = "c1"


class TestAPieceThatOwnsAFileIsNotAnOrphan(unittest.TestCase):
    """The reconcile, on a job whose contract names three files."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new(
            "job",
            spec={
                "brief": "Build the Tico Coffee brew calculator.",
                "deliverable_spec": {
                    "required_files": ["index.html", "styles.css", "app.js"],
                    "entry": "index.html",
                },
            },
            created_by="OWNER",
        )
        self.task.state = TaskState.IN_PROGRESS
        self.store.save(self.task)
        self.folder = (self.root / "companies" / CID / "workspace" / "jobs"
                       / self.task.id)
        self.folder.mkdir(parents=True, exist_ok=True)
        # The plan's two pieces: created AFTER the orphan.
        self.copy = self._piece("Copywriter", "copy-deck.md", 200.0)
        self.design = self._piece("Designer", "design-spec.md", 300.0)
        # The orphan: created BEFORE the plan, and it owns index.html.
        self.prog = self._piece("Programmer", "index.html", 100.0)
        self.plan = [
            {"subtask_id": self.copy.id},
            {"subtask_id": self.design.id},
        ]

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _piece(self, role: str, output: str, created: float) -> Subtask:
        sub = Subtask.new(self.task.id, role, f"the {role} piece", {},
                          final=False)
        sub.state = SubtaskState.READY
        sub.deliverable_path = f"jobs/{self.task.id}/{output}"
        sub.created_at = created
        sub.updated_at = created
        self.store.save_subtask(sub)
        return sub

    def _reconcile(self) -> list[str]:
        """Run the reconcile, on a tree that may not know about the company.

        v2.2.169 added the ``company_id`` parameter -- the reconcile has
        to know which company's folder to look in to know whether the
        file is on disk. The OLD tree has no such parameter, and calling
        it with one would be a TypeError rather than the ASSERTION that
        proves the defect. So the old call is tried first when the new
        one is refused, and the old tree then supersedes the piece --
        which is exactly what the test below says it must not do.
        """
        from agentkernel.plan_reconcile import reconcile
        try:
            return reconcile(self.store, self.task.id, self.plan,
                             company_id=CID)
        except TypeError:
            return reconcile(self.store, self.task.id, self.plan)

    def _state_of(self, sub: Subtask) -> str:
        got = self.store.get_subtask(sub.id)
        raw = getattr(got, "state", "")
        return str(getattr(raw, "value", raw) or "")

    # -- the DEFECT -------------------------------------------------------

    def test_the_programmer_that_owns_a_missing_file_is_kept(self) -> None:
        """THE DEFECT: the file's last owner was orphaned."""
        superseded = self._reconcile()
        self.assertNotIn(
            self.prog.id, superseded,
            "the piece that owns index.html was superseded, so index.html "
            "was left with NOBODY: %r" % (superseded,))
        self.assertEqual(
            self._state_of(self.prog), "ready",
            "the piece that owns the file the job is still owed must stay "
            "alive: it is the last owner of that file")

    def test_the_orphan_that_owns_nothing_is_still_superseded(self) -> None:
        """The OLD case: an orphan with no declared file is dropped."""
        side = self._piece("Copywriter", "side-note.md", 50.0)
        superseded = self._reconcile()
        self.assertIn(
            side.id, superseded,
            "a piece that owns nothing the job declared is still an "
            f"orphan and is superseded: {superseded!r}")

    def test_the_orphan_whose_file_is_on_disk_is_still_superseded(self) -> None:
        """The OLD case: the work is DONE, so the piece can go."""
        (self.folder / "index.html").write_text("<html></html>",
                                                encoding="utf-8")
        superseded = self._reconcile()
        self.assertIn(
            self.prog.id, superseded,
            "a piece whose file IS on disk has nothing left to prove and "
            f"is superseded as before: {superseded!r}")

    def test_the_orphan_whose_file_another_piece_owns_is_superseded(self) -> None:
        """The OLD case: somebody else owns the file now."""
        (self.folder / "index.html").write_text("<html></html>",
                                                encoding="utf-8")
        prog2 = self._piece("Programmer", "index.html", 400.0)
        self.plan.append({"subtask_id": prog2.id})
        superseded = self._reconcile()
        self.assertIn(
            self.prog.id, superseded,
            "a piece whose file a piece of the CURRENT plan owns is "
            f"superseded as before: {superseded!r}")


if __name__ == "__main__":
    unittest.main()
