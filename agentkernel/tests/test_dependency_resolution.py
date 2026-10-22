"""A dependency the kernel cannot resolve must not strand the job.

v2.2.56. The live symptom: the COO planned a landing page as three
pieces -- a design system, the page copy and the page -- and named the
dependencies the way a human writes them::

    depends_on: ["design-system", "page-copy"]

The kernel matched an id exactly, an output_path basename WITH its
extension, or a title that literally CONTAINED the dependency text, so
"design-system" matched neither the file "design-system.md" nor the
title "Design system". The plan was rejected, ONE subtask was marked
failed, the other two were created but NEVER dispatched, and the job
sat there forever with pieces nobody was working on.

Two fixes, one root cause:

1. the resolution matches the way a human names a piece -- the output
   file name with or without its extension, the title with punctuation
   and spacing collapsed;
2. a plan that STILL cannot resolve is rolled back WHOLE, and the COO
   is told which names it may use. A plan is atomic; half of one is
   not a plan.

These tests fail on the old code.
"""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402

try:
    from agentkernel.tools import _norm_dep, _resolve_dependency
except ImportError:  # the OLD code: the resolver does not exist yet
    # Allowed to fail so the BEHAVIOURAL tests below still run and still
    # fail on the old code. A collection error would hide which
    # behaviour regressed.
    def _resolve_dependency(dep, candidates):  # type: ignore[misc]
        return None

    def _norm_dep(text):  # type: ignore[misc]
        return str(text or "").lower()


class _Stub:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class TestTheResolver(unittest.TestCase):
    """The matching itself."""

    def test_the_kernel_has_a_dependency_resolver(self) -> None:
        self.assertTrue(
            callable(_resolve_dependency),
            "the kernel has no dependency resolver, so a plan whose "
            "dependencies are named the way a human names them cannot "
            "be resolved")

    def test_a_file_name_without_its_extension_matches(self) -> None:
        cands = [("id-1", "Design the visual system", "jobs/t/design-system.md")]
        self.assertEqual(_resolve_dependency("design-system", cands), "id-1")

    def test_a_file_name_with_its_extension_matches(self) -> None:
        cands = [("id-1", "Design the visual system", "jobs/t/design-system.md")]
        self.assertEqual(_resolve_dependency("design-system.md", cands), "id-1")

    def test_a_title_matches_with_the_spacing_collapsed(self) -> None:
        cands = [("id-1", "Design system", "jobs/t/other.md")]
        self.assertEqual(_resolve_dependency("design-system", cands), "id-1")

    def test_an_id_matches(self) -> None:
        cands = [("id-1", "Anything", "jobs/t/x.md")]
        self.assertEqual(_resolve_dependency("id-1", cands), "id-1")

    def test_a_name_that_matches_nothing_resolves_to_nothing(self) -> None:
        cands = [("id-1", "Design the visual system", "jobs/t/design-system.md")]
        self.assertIsNone(_resolve_dependency("nonsense", cands))

    def test_the_normalisation_collapses_punctuation_and_case(self) -> None:
        self.assertEqual(_norm_dep("Design-System"), "designsystem")
        self.assertEqual(_norm_dep("design_system"), "designsystem")
        self.assertEqual(_norm_dep("  Design System "), "designsystem")


class _PlanHarness:
    def __init__(self, tmp: str):
        self.store = TaskStore(Path(tmp) / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        self.bus = MessageBus(Path(tmp) / "messages.jsonl")

    def ctx(self, role: str = "COO") -> ToolContext:
        return ToolContext(
            role=role, company_id="c1", bus=self.bus, tasks=self.store,
            state=_Stub(), meter=None, current_task_id=self.task.id,
            current_subtask_id=None, turn_written_paths=set(),
        )

    def plan(self, subtasks: list[dict[str, Any]]) -> dict[str, Any]:
        from agentkernel.tools import _submit_plan
        ctx = self.ctx("COO")
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_submit_plan.fn(
                {"task_id": self.task.id, "subtasks": subtasks}, ctx))
        finally:
            loop.close()

    def subtasks(self) -> list[Subtask]:
        return list(self.store.all_subtasks(parent_id=self.task.id))


class TestThePlanIsAtomic(unittest.TestCase):
    """A plan that cannot resolve is rolled back whole."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.h = _PlanHarness(self.tmp.name)

    def tearDown(self) -> None:
        self.h.bus.close()
        self.tmp.cleanup()

    def _three_piece_plan(self) -> list[dict[str, Any]]:
        return [
            {"title": "Design the visual system", "assigned_to": "Designer",
             "depends_on": [], "final": False,
             "spec": {"output_path": "jobs/t/design-system.md"}},
            {"title": "Write the page copy", "assigned_to": "Copywriter",
             "depends_on": [], "final": False,
             "spec": {"output_path": "jobs/t/page-copy.md"}},
            {"title": "Build the page", "assigned_to": "Programmer",
             "depends_on": ["design-system", "page-copy"], "final": True,
             "spec": {"output_path": "jobs/t/index.html"}},
        ]

    def test_a_human_named_dependency_resolves(self) -> None:
        """The live case: "design-system" for the file "design-system.md"."""
        out = self.h.plan(self._three_piece_plan())
        self.assertNotIn("error", out, f"the plan was refused: {out}")
        subs = self.h.subtasks()
        self.assertEqual(len(subs), 3)
        page = next(s for s in subs if s.assigned_to == "Programmer")
        self.assertEqual(len(page.depends_on), 2)
        self.assertTrue(all(d for d in page.depends_on))

    def test_the_pieces_that_have_no_dependencies_are_dispatched(self) -> None:
        """The stranding bug: they were created and never dispatched."""
        out = self.h.plan(self._three_piece_plan())
        self.assertEqual(len(out.get("dispatched") or []), 2,
                         "the two independent pieces must be running")
        self.assertEqual(len(out.get("deferred") or []), 1)
        started = [s for s in self.h.subtasks()
                   if s.state in (SubtaskState.READY, SubtaskState.RUNNING)]
        self.assertEqual(len(started), 2,
                         "the two independent pieces must not be left "
                         "created-but-idle")

    def test_an_unresolvable_dependency_rolls_the_plan_back(self) -> None:
        plan = self._three_piece_plan()
        plan[2]["depends_on"] = ["a piece that does not exist"]
        out = self.h.plan(plan)
        self.assertIn("error", out)
        self.assertIn("does not match any piece", out["error"])
        # Nothing is left half-created: every subtask is superseded.
        for s in self.h.subtasks():
            self.assertIn(s.state, (SubtaskState.SUPERSEDED,
                                    SubtaskState.READY), s.state)
        live = [s for s in self.h.subtasks() if s.state != SubtaskState.SUPERSEDED]
        self.assertEqual(live, [],
                         "a rolled-back plan must leave nothing running")

    def test_the_error_says_which_names_the_coo_may_use(self) -> None:
        plan = self._three_piece_plan()
        plan[2]["depends_on"] = ["nonsense"]
        out = self.h.plan(plan)
        self.assertIn("design-system", out.get("dependency_names", ""))
        self.assertIn("page-copy", out.get("dependency_names", ""))

    def test_a_rolled_back_plan_does_not_fail_a_subtask(self) -> None:
        """A failed subtask is what stranded the job: the pieces that
        depend on it never start and nothing wakes the job again."""
        plan = self._three_piece_plan()
        plan[2]["depends_on"] = ["nonsense"]
        self.h.plan(plan)
        for s in self.h.subtasks():
            self.assertNotEqual(s.state, SubtaskState.FAILED,
                                "a bad plan must not fail a piece")

    def test_depends_on_titles_still_works(self) -> None:
        plan = self._three_piece_plan()
        plan[2]["depends_on"] = []
        plan[2]["depends_on_titles"] = ["Design the visual system",
                                        "Write the page copy"]
        out = self.h.plan(plan)
        self.assertNotIn("error", out, f"the plan was refused: {out}")
        page = next(s for s in self.h.subtasks()
                    if s.assigned_to == "Programmer")
        self.assertEqual(len(page.depends_on), 2)


if __name__ == "__main__":
    unittest.main()
