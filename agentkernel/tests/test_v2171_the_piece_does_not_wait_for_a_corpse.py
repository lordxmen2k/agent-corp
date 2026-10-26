"""A PIECE MUST NOT WAIT FOR A PIECE THAT NO LONGER EXISTS (v2.2.171).

Found LIVE, by the final measurement, on the deployed v2.2.170 build: the
Tico Coffee brew calculator, job ``42a21ee4``, sat in ``qc_review`` until
the evaluation gave up on it at the 2400 s timeout.

The timeline, from the piece histories and the container log:

    12:17:13  the plan: copy, styles, programmer (deps: copy, styles),
              integrator (deps: copy, styles, programmer; final)
    12:18:18  the QC rejected the stylesheet
    12:18:37  the COO revised it. The revision was created, the old
              stylesheet was SUPERSEDED, and the programmer's edge was
              redirected to the revision. In the SAME moment the plan
              reconcile superseded the PROGRAMMER -- the plan it locked
              named only the revision, so the programmer was an orphan.
    12:18:57  the revision PASSED. The programmer still waited for the
              copy, which had not passed yet, so nothing was released.
    12:20:09  the copy PASSED. The programmer's dependencies were all
              satisfied -- but the programmer was SUPERSEDED, so there
              was nothing left to release.

And the INTEGRATOR -- the last owner of ``index.html`` -- still waited
for the programmer. ``Subtask.is_ready`` says a piece is ready when every
dependency is PASSED, and a SUPERSEDED piece is not PASSED and never will
be. So the integrator waited for a corpse for ever: the job could neither
ship nor fail, and the evaluation timed out.

v2.2.132 solved this shape for a REVISED piece -- the edge is REDIRECTED
to the revision. The plan reconcile had no answer for it, because the
piece it superseded was DROPPED and not replaced.

These tests fail on the old tree on the ASSERTION: the failure has to say
which piece was still waiting for which corpse.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

CID = "c1"


class _FakeBus:
    """Records what the kernel published, so a dispatch is observable."""

    def __init__(self) -> None:
        self.published: list[object] = []

    async def publish(self, message) -> None:
        self.published.append(message)


class _Ctx:
    def __init__(self, tasks: TaskStore, bus: _FakeBus) -> None:
        self.tasks = tasks
        self.bus = bus
        self.company_id = CID


class TestAPieceDoesNotWaitForACorpse(unittest.TestCase):
    """The live shape: a revised plan, a dropped piece, a survivor."""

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
        # the job's folder, with NOTHING in it: index.html is owed.
        self.folder = (self.root / "companies" / CID / "workspace" / "jobs"
                       / self.task.id)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.bus = _FakeBus()
        self.ctx = _Ctx(self.store, self.bus)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    # -- the pieces --------------------------------------------------------

    def _piece(self, role: str, title: str, output: str, deps: list[str],
               state: SubtaskState, created: float,
               final: bool = False) -> Subtask:
        sub = Subtask.new(self.task.id, role, title, {}, final=final)
        sub.state = state
        sub.deliverable_path = f"jobs/{self.task.id}/{output}"
        sub.spec = {"output_path": f"jobs/{self.task.id}/{output}"}
        sub.depends_on = list(deps)
        sub.created_at = created
        sub.updated_at = created
        self.store.save_subtask(sub)
        return sub

    def _the_job(self):
        """The live shape, in the live order.

        ``copy`` passed. ``styles`` failed and was replaced by a
        revision. ``programmer`` waited for both and was DROPPED by the
        plan the revision locked. ``integrator`` -- the final piece, the
        last owner of ``index.html`` -- waited for the programmer.
        """
        copy = self._piece("Copywriter", "the copy", "copy.md", [],
                           SubtaskState.PASSED, 100.0)
        styles = self._piece("Designer", "the styles", "styles.css", [],
                             SubtaskState.FAILED, 110.0)
        programmer = self._piece("Programmer", "build it", "app.md",
                                 [copy.id, styles.id],
                                 SubtaskState.BLOCKED, 120.0)
        integrator = self._piece("Integrator", "integrate", "index.html",
                                 [copy.id, styles.id, programmer.id],
                                 SubtaskState.BLOCKED, 130.0, final=True)
        revision = self._piece("Designer", "the styles (rev 1)", "styles.css",
                               [], SubtaskState.PASSED, 140.0)
        revision.spec = dict(revision.spec)
        revision.spec["revision_of"] = styles.id
        self.store.save_subtask(revision)
        # the redirect the revision does
        for sub in (programmer, integrator):
            sub.depends_on = [revision.id if d == styles.id else d
                              for d in sub.depends_on]
            self.store.save_subtask(sub)
        plan = [{"subtask_id": revision.id, "title": revision.title,
                 "assigned_to": "Designer", "final": False}]
        return copy, styles, programmer, integrator, revision, plan

    def _reconcile(self, plan) -> list[str]:
        from agentkernel import plan_reconcile
        return plan_reconcile.reconcile(self.store, self.task.id, plan,
                                        company_id=CID)

    def _repair(self, plan) -> list[str]:
        """Repair the edges that point at pieces which no longer exist.

        The OLD tree has no such repair -- the edges are left pointing at
        the corpse -- so the fallback does NOTHING, and the test fails on
        the ASSERTION about the edge rather than on an AttributeError.
        """
        from agentkernel import plan_reconcile
        repair = getattr(plan_reconcile, "repair_dead_edges", None)
        if repair is None:
            return []
        return repair(self.store, self.task.id, plan)

    def _release(self) -> list[str]:
        """Release the pieces whose dependencies are all satisfied.

        The OLD tree has no such sweep: it releases the dependents of ONE
        piece, and only when that piece BECOMES PASSED. The fallback
        emulates that -- the pieces that have passed release their
        dependents -- so the test fails on the ASSERTION about the
        release rather than on an ImportError.
        """
        try:
            from agentkernel.tools import _release_ready_dependents
        except ImportError:
            from agentkernel.tools import _release_dependents
            released: list[str] = []
            for s in list(self.store.all_subtasks(self.task.id)):
                if s.state == SubtaskState.PASSED:
                    asyncio.run(_release_dependents(s, self.ctx))
                    released.append(s.id)
            return released
        return asyncio.run(_release_ready_dependents(self.ctx, self.task.id))

    # -- the tests ---------------------------------------------------------

    def test_the_survivor_does_not_wait_for_the_superseded_piece(self) -> None:
        """THE DEFECT: the edge to the corpse is gone."""
        (copy, _styles, programmer, integrator, _rev, plan) = self._the_job()

        self._reconcile(plan)
        self._repair(plan)

        dead = self.store.get_subtask(programmer.id)
        alive = self.store.get_subtask(integrator.id)
        self.assertNotIn(
            dead.id, alive.depends_on,
            "the survivor still waits for the piece that was superseded: a "
            "superseded piece is not PASSED and never will be, so the job "
            "can never ship")
        self.assertIn(copy.id, alive.depends_on,
                      "a live dependency was removed")

    def test_the_survivor_runs_when_its_dependencies_are_satisfied(self) -> None:
        """THE DEADLOCK: the survivor is RELEASED and DISPATCHED."""
        (_copy, _styles, _programmer, integrator, _rev, plan) = self._the_job()

        self._reconcile(plan)
        self._repair(plan)
        released = self._release()

        alive = self.store.get_subtask(integrator.id)
        self.assertIn(
            integrator.id, released,
            "the survivor was not released even though every dependency is "
            "satisfied: the job can neither ship nor fail")
        self.assertNotEqual(
            alive.state, SubtaskState.BLOCKED,
            "the survivor is still blocked even though every dependency is "
            "satisfied")
        self.assertTrue(
            self.bus.published,
            "the survivor was released but nobody was asked to do the work")

    def test_the_edge_is_redirected_when_the_plan_still_owns_the_file(self) -> None:
        """When the current plan has somebody who owns the file, wait for
        THAT one -- the work is still the job's."""
        from agentkernel import plan_reconcile
        (copy, _styles, programmer, integrator, _rev, _plan) = self._the_job()
        successor = self._piece("Programmer", "build it (rev 1)", "app.md",
                                [copy.id], SubtaskState.READY, 150.0)
        plan = [{"subtask_id": successor.id, "title": successor.title,
                 "assigned_to": "Programmer", "final": False}]

        # the reconcile supersedes the programmer -- the plan the
        # revision locked does not name it
        self._reconcile(plan)
        self._repair(plan)

        dead = self.store.get_subtask(programmer.id)
        alive = self.store.get_subtask(integrator.id)
        self.assertIn(
            successor.id, alive.depends_on,
            "the edge was not redirected to the piece that took the file "
            "over: the work is still the job's and somebody will do it")
        self.assertNotIn(dead.id, alive.depends_on)

    def test_a_live_dependency_is_not_touched(self) -> None:
        """The repair must not reach into a healthy graph."""
        (copy, _styles, _programmer, integrator, _rev, plan) = self._the_job()

        self._repair(plan)

        alive = self.store.get_subtask(integrator.id)
        self.assertIn(copy.id, alive.depends_on,
                      "a live dependency was removed")

    def test_a_superseded_piece_is_left_alone(self) -> None:
        """A dead branch stays a dead branch."""
        (_copy, _styles, programmer, _integrator, _rev, plan) = self._the_job()
        before = list(self.store.get_subtask(programmer.id).depends_on)

        self._repair(plan)

        after = list(self.store.get_subtask(programmer.id).depends_on)
        self.assertEqual(before, after,
                         "a superseded piece was rewritten")

    def test_the_release_sweep_releases_a_piece_nobody_triggered(self) -> None:
        """The general rule: a piece whose dependencies are all satisfied
        RUNS -- whatever made them satisfied."""
        (copy, _styles, _programmer, integrator, _rev, _plan) = self._the_job()
        alive = self.store.get_subtask(integrator.id)
        alive.depends_on = [copy.id]
        self.store.save_subtask(alive)

        released = self._release()

        alive = self.store.get_subtask(integrator.id)
        self.assertIn(integrator.id, released,
                      "a piece whose dependencies are all satisfied was not "
                      "released")
        self.assertNotEqual(alive.state, SubtaskState.BLOCKED,
                            "a piece whose dependencies are all satisfied is "
                            "still blocked")
        self.assertTrue(self.bus.published,
                        "the piece was released but nobody was dispatched")

    def test_the_release_sweep_leaves_a_piece_that_is_not_ready(self) -> None:
        """It must not release a piece that is still waiting."""
        (copy, _styles, programmer, _integrator, _rev, _plan) = self._the_job()
        waiting = self.store.get_subtask(programmer.id)
        waiting.state = SubtaskState.BLOCKED
        waiting.depends_on = [copy.id, "a-piece-that-does-not-exist"]
        self.store.save_subtask(waiting)

        released = self._release()

        waiting = self.store.get_subtask(programmer.id)
        self.assertNotIn(programmer.id, released,
                         "a piece that is still waiting was released")
        self.assertEqual(waiting.state, SubtaskState.BLOCKED,
                         "a piece that is still waiting was released")


if __name__ == "__main__":
    unittest.main()
