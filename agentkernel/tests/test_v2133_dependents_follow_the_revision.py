"""A DEPENDENT MUST FOLLOW THE REVISION of the piece it depends on.

v2.2.132. The graph-runtime gap, expressed in this kernel's terms.

``Subtask.is_ready`` says a piece is ready when every dependency is
PASSED. When the QC rejects a piece A, a NEW piece A' replaces it and A
becomes SUPERSEDED -- terminal, and NOT PASSED. So:

* a piece B that depends on A waits for A for ever. A can never pass
  again, A' is a different id, and ``_release_dependents`` looks for
  siblings whose ``depends_on`` names the piece that just passed -- so
  when A' passes it does not find B. B stays BLOCKED and the job can
  never ship.
* and a piece B that had already PASSED -- it integrated the copy the
  QC rejected -- keeps its PASSED state and ships an artifact nobody
  reviewed.

In a graph runtime the edge B -> A is CONDITIONAL and the state is
merged by a REDUCER. Here the edge is a field, so the edge is
REDIRECTED and the stale dependent is INVALIDATED.

These tests fail on the old code: the dependent stays pointing at the
superseded piece, and the stale dependent stays PASSED.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from agentkernel.task import Subtask, SubtaskState, Task, TaskState
from agentkernel.task_store import TaskStore


class TestTheDependencyFollowsTheRevision(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.base = self.root / "companies" / "co-test"
        self.base.mkdir(parents=True, exist_ok=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        self.store = TaskStore(self.base / "tasks.json")
        self.task = Task(
            id="job-1", title="a job", spec={"output_path": "jobs/job-1/out.md"},
            state=TaskState.IN_PROGRESS, created_at=0.0, updated_at=0.0,
            created_by="OWNER")
        self.store.save(self.task)

        # A: the piece the QC will reject.
        self.a = Subtask.new(
            parent_id="job-1", assigned_to="Copywriter", title="the copy",
            spec={"output_path": "jobs/job-1/copy.md"}, final=False)
        self.a.state = SubtaskState.FAILED
        self.store.save_subtask(self.a)

        # B: the piece that DEPENDS on A and waits for it.
        self.b = Subtask.new(
            parent_id="job-1", assigned_to="Integrator", title="integrate",
            spec={"output_path": "jobs/job-1/out.md"}, final=True)
        self.b.depends_on = [self.a.id]
        self.b.state = SubtaskState.BLOCKED
        self.store.save_subtask(self.b)

        # C: depends on B, transitively.
        self.c = Subtask.new(
            parent_id="job-1", assigned_to="Programmer", title="ship it",
            spec={"output_path": "jobs/job-1/app.html"}, final=True)
        self.c.depends_on = [self.b.id]
        self.c.state = SubtaskState.BLOCKED
        self.store.save_subtask(self.c)

        # D: an INDEPENDENT piece. A revision must not touch it.
        self.d = Subtask.new(
            parent_id="job-1", assigned_to="Designer", title="a logo",
            spec={"output_path": "jobs/job-1/logo.svg"}, final=False)
        self.d.state = SubtaskState.PASSED
        self.store.save_subtask(self.d)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self.tmp.cleanup()

    # -- helpers ----------------------------------------------------------

    def _revision(self) -> Subtask:
        """The piece that replaces A."""
        a2 = Subtask.new(
            parent_id="job-1", assigned_to="Copywriter", title="the copy (rev)",
            spec={"output_path": "jobs/job-1/copy.md",
                  "revision_of": self.a.id},
            final=False)
        a2.state = SubtaskState.RUNNING
        self.store.save_subtask(a2)
        return a2

    def _redirect(self) -> Subtask:
        """Create the replacement and redirect the dependents onto it."""
        from agentkernel.tools import _redirect_dependents_after_revision

        class _Ctx:
            tasks = self.store

        replacement = self._revision()
        _redirect_dependents_after_revision(
            _Ctx(), "job-1", {self.a.id: replacement.id})
        return replacement

    # -- the tests --------------------------------------------------------

    def test_the_dependent_waits_for_the_REPLACEMENT(self) -> None:
        """THE DEADLOCK. B must not wait for a piece that can never pass."""
        a2 = self._redirect()

        b = self.store.get_subtask(self.b.id)
        self.assertIn(
            a2.id, b.depends_on,
            "the dependent still waits for the SUPERSEDED piece: it can "
            "never pass again, so the job can never ship")
        self.assertNotIn(self.a.id, b.depends_on)

    def test_the_transitive_dependent_keeps_its_chain(self) -> None:
        """C waits for B, and B waits for the revision. The chain holds.

        C must NOT be pointed straight at the revision: it consumes B's
        output, not A's. Redirecting it would let it run before B has
        produced anything.
        """
        self._redirect()

        c = self.store.get_subtask(self.c.id)
        self.assertIn(
            self.b.id, c.depends_on,
            "the transitive dependent no longer waits for the piece it "
            "actually consumes")
        b = self.store.get_subtask(self.b.id)
        self.assertNotIn(self.a.id, b.depends_on,
                         "the chain still contains the superseded piece")

    def test_a_transitive_stale_dependent_is_reset(self) -> None:
        """C had built on B's output; B's input changed, so C is stale too."""
        c = self.store.get_subtask(self.c.id)
        c.state = SubtaskState.PASSED
        self.store.save_subtask(c)

        self._redirect()

        c = self.store.get_subtask(self.c.id)
        self.assertEqual(
            c.state, SubtaskState.BLOCKED,
            "a transitive dependent that was built on replaced content is "
            "still PASSED: the job would ship an artifact nobody reviewed")

    def test_a_stale_PASSED_dependent_is_reset(self) -> None:
        """A piece that integrated the REJECTED copy must run again."""
        b = self.store.get_subtask(self.b.id)
        b.state = SubtaskState.PASSED
        self.store.save_subtask(b)

        self._redirect()

        b = self.store.get_subtask(self.b.id)
        self.assertEqual(
            b.state, SubtaskState.BLOCKED,
            "a piece that was built on the rejected copy is still PASSED: "
            "the job would ship an artifact nobody reviewed")

    def test_an_independent_piece_is_untouched(self) -> None:
        """A revision must not reach across the job."""
        self._redirect()
        d = self.store.get_subtask(self.d.id)
        self.assertEqual(d.state, SubtaskState.PASSED,
                         "an unrelated piece was reset by a revision")

    def test_a_delivered_job_is_final(self) -> None:
        """A delivered job is not reopened by a plan."""
        t = self.store.get("job-1")
        t.state = TaskState.DELIVERED
        self.store.save(t)

        self._redirect()

        b = self.store.get_subtask(self.b.id)
        self.assertNotIn(
            self._revision().id, b.depends_on,
            "a DELIVERED job was reopened by a revision: only the "
            "customer's change request may do that")


if __name__ == "__main__":
    unittest.main()
