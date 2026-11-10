"""THE OWED FILE GETS A PIECE (v2.2.224, v2.2.225).

THE LIVE INCIDENT (LumiGreet job 69d124c5, measured on the v2.2.223
build).

The job declared six files. Five of them had a live owner -- passed,
failed or running. ``app.js`` had SEVENTEEN pieces over the job's life
and EVERY one of them was SUPERSEDED, so no piece owned it any more.

The kernel's rescue plan replaces the FAILED pieces
(``paths.failed_piece_replacements``), so ``app.js`` was never in it.
The file was never written, the customer saw a set that was missing a
file, and the customer panel -- which lists the files the LIVE pieces
own -- showed nothing wrong at all: the file was simply absent.

So:

  * ``paths.owed_declared_files`` (v2.2.224) is the ONE reader of "the
    job owes this file and nobody owns it",
  * the rescue plan carries those files (v2.2.225), with
    ``spec.revision_of`` so the plan lock knows the plan is a revision.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from agentkernel import paths  # noqa: E402
from agentkernel.agent import _replacement_rescue_plan  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


class _Harness(unittest.TestCase):
    """One job, with pieces, in a store the kernel can read."""

    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="v2225-")
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp
        self.addCleanup(self._restore_env)
        self.cid = "co-v2225"
        self.company = Path(self._tmp) / "companies" / "companies" / self.cid
        self.company.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(self.company / "tasks.json")
        self.job = Task.new(
            "job",
            spec={"deliverable_spec": {
                "required_files": ["index.html", "app.js"],
                "entry": "index.html",
            }},
            created_by="OWNER")
        self.store.save(self.job)

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _piece(self, name: str, state: SubtaskState, role: str = "Programmer",
               title: str | None = None) -> Subtask:
        piece = Subtask.new(
            parent_id=self.job.id, assigned_to=role,
            title=title or ("write %s" % name),
            spec={"output_path": "jobs/%s/%s" % (self.job.id, name)})
        piece.state = state
        self.store.save_subtask(piece)
        return piece


class TestTheOwedFiles(_Harness):
    """v2.2.224. THE ONE READER."""

    def test_a_file_with_no_live_owner_is_owed(self) -> None:
        self._piece("index.html", SubtaskState.PASSED)
        self._piece("app.js", SubtaskState.SUPERSEDED)
        owed = paths.owed_declared_files(
            self.store, self.job.id, ["index.html", "app.js"])
        self.assertEqual(["app.js"], [o["file"] for o in owed],
                         "app.js is owed: every piece of it was superseded")

    def test_a_file_a_live_piece_owns_is_not_owed(self) -> None:
        self._piece("index.html", SubtaskState.RUNNING)
        self._piece("app.js", SubtaskState.FAILED)
        owed = paths.owed_declared_files(
            self.store, self.job.id, ["index.html", "app.js"])
        self.assertEqual([], [o["file"] for o in owed],
                         "a failed piece still owns its file: the rescue "
                         "planner replaces that one")

    def test_a_passed_piece_owns_its_file(self) -> None:
        self._piece("index.html", SubtaskState.PASSED)
        self._piece("app.js", SubtaskState.PASSED)
        owed = paths.owed_declared_files(
            self.store, self.job.id, ["index.html", "app.js"])
        self.assertEqual([], [o["file"] for o in owed])

    def test_the_owed_file_carries_the_role_that_wrote_it(self) -> None:
        self._piece("app.js", SubtaskState.SUPERSEDED, role="Programmer")
        owed = paths.owed_declared_files(self.store, self.job.id, ["app.js"])
        self.assertEqual("Programmer", owed[0]["role"])

    def test_nothing_declared_is_nothing_owed(self) -> None:
        self.assertEqual([], paths.owed_declared_files(
            self.store, self.job.id, []))


class TestTheRescuePlanCarriesTheOwedFiles(_Harness):
    """v2.2.225. THE PLAN PICKS THE OWED FILES UP."""

    def test_the_plan_has_a_piece_for_the_owed_file(self) -> None:
        self._piece("index.html", SubtaskState.FAILED)
        self._piece("app.js", SubtaskState.SUPERSEDED)
        plan = _replacement_rescue_plan(self.store, self.job.id)
        paths_in_plan = [str(p.get("output_path") or "") for p in plan]
        self.assertIn("jobs/%s/app.js" % self.job.id, paths_in_plan,
                      "the rescue plan must cover the file nobody owns")
        self.assertIn("jobs/%s/index.html" % self.job.id, paths_in_plan,
                      "the rescue plan must still replace the failed file")

    def test_the_owed_piece_is_a_revision(self) -> None:
        """Without ``revision_of`` the plan lock refuses the plan."""
        piece = self._piece("app.js", SubtaskState.SUPERSEDED)
        plan = _replacement_rescue_plan(self.store, self.job.id)
        item = [p for p in plan
                if str(p.get("output_path") or "").endswith("app.js")]
        self.assertEqual(1, len(item))
        self.assertEqual(piece.id,
                         (item[0].get("spec") or {}).get("revision_of"),
                         "the owed piece must say what it replaces, or the "
                         "plan lock calls it a duplicate")

    def test_the_owed_piece_says_it_is_owed(self) -> None:
        """The marker that gives the job a fresh rescue budget."""
        self._piece("app.js", SubtaskState.SUPERSEDED)
        plan = _replacement_rescue_plan(self.store, self.job.id)
        item = [p for p in plan
                if str(p.get("output_path") or "").endswith("app.js")]
        self.assertTrue((item[0].get("spec") or {}).get("owed_by_job"),
                        "the owed piece must be marked as NEW WORK")

    def test_a_job_with_nothing_owed_plans_nothing(self) -> None:
        self._piece("index.html", SubtaskState.RUNNING)
        self._piece("app.js", SubtaskState.PASSED)
        plan = _replacement_rescue_plan(self.store, self.job.id)
        self.assertEqual([], plan)


if __name__ == "__main__":
    unittest.main()
