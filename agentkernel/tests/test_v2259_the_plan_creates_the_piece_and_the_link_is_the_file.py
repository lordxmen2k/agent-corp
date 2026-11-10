"""v2.2.259 + v2.2.260: THE JOB CAN MOVE, AND THE DELIVERABLE IS CONSISTENT.

    "I asked you to fix it all why you give me excuses and unfinished jobs"
    "All this is your garbage, nothing works:"

TWO DEFECTS, ONE JOB. The LumiGreet job (8d350c8a) sat PARKED, and the
only route that moves it -- the customer's own resume -- answered:

    the job could not be resumed: the kernel could not plan a
    replacement for this job: it has no failed piece to replace, or the
    plan was refused

v2.2.259 -- THE PLAN REUSED A PIECE THAT WAS OVER.

The plan's dedupe skips a FAILED piece and a SUPERSEDED piece, but not a
PASSED one. So a plan that asked for work to be done AGAIN reused the
piece that had already passed, the READY transition was refused ("the
piece is passed and may not start again"), the plan dispatched NOTHING,
and the resume said no. The live log:

    the replacement plan for 8d350c8a dispatched nothing (b268c2ab,
    086d7ac8, 5002f385, 181fc671): the job cannot resume in place

v2.2.260 -- THE CHECKER SAID A FILE OF THE DELIVERABLE WAS NOT IN IT.

The hand-over of frontend/index.html was refused over and over with:

    the deliverable is not consistent yet -- the page loads
    '/manifest.webmanifest' with <link> but that file is not part of
    the deliverable, so the browser gets a 404

The file IS part of the deliverable: frontend/public/manifest.webmanifest.
The page is at frontend/index.html and the manifest at
frontend/public/manifest.webmanifest, and after the build both are
served from the same root -- so "/manifest.webmanifest" IS that file.
The checker looked for it at the root, did not find it, and refused the
hand-over of a deliverable that hangs together.
"""
from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.static_check import check_web_set  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext, _submit_plan  # noqa: E402


class _Stub:
    def get(self, *_a: Any, **_k: Any) -> Any:
        return None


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
        ctx = self.ctx("COO")
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_submit_plan.fn(
                {"task_id": self.task.id, "subtasks": subtasks}, ctx))
        finally:
            loop.close()

    def subtasks(self) -> list[Subtask]:
        return list(self.store.all_subtasks(parent_id=self.task.id))


class TestThePlanCreatesThePieceThatIsDue(unittest.TestCase):
    """v2.2.259. A plan that asks for the work AGAIN gets a NEW piece."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.h = _PlanHarness(self.tmp.name)
        self.rel = "jobs/%s/frontend/index.html" % self.h.task.id
        # The piece the plan REVISES: it failed, and the plan is asking
        # for that work to be done again.
        self.revised = Subtask.new(
            parent_id=self.h.task.id, assigned_to="Programmer",
            title="frontend/index.html -- owed by the job (no owner)",
            spec={"output_path": self.rel})
        self.revised.state = SubtaskState.FAILED
        self.h.store.save_subtask(self.revised)
        # And ANOTHER piece for the SAME file, which PASSED. The dedupe
        # looks for "a piece for this file with a similar title" -- and
        # it found this one, whose READY transition is refused.
        #
        # Live proof -- the LumiGreet job (8d350c8a): "the replacement
        # plan for 8d350c8a dispatched nothing (b268c2ab, 086d7ac8,
        # 5002f385, 181fc671)".
        self.passed = Subtask.new(
            parent_id=self.h.task.id, assigned_to="Programmer",
            title="frontend/index.html -- owed by the job (no owner)",
            spec={"output_path": self.rel})
        self.passed.state = SubtaskState.PASSED
        self.passed.deliverable_path = self.rel
        self.h.store.save_subtask(self.passed)

    def tearDown(self) -> None:
        self.h.bus.close()
        self.tmp.cleanup()

    def _item(self) -> dict[str, Any]:
        return {
            "title": "frontend/index.html -- owed by the job (no owner)",
            "assigned_to": "Programmer",
            "final": False,
            "output_path": self.rel,
            "spec": {
                "output_path": self.rel,
                "revision_of": self.revised.id,
                "brief": "Write frontend/index.html to %s." % self.rel,
            },
        }

    def test_the_plan_dispatches_the_work(self) -> None:
        """THE FIX. The resume must be able to dispatch something."""
        out = self.h.plan([self._item()])
        dispatched = list(out.get("dispatched") or [])
        deferred = list(out.get("deferred") or [])
        refused = list(out.get("refused") or [])
        self.assertTrue(dispatched or deferred,
                        "the plan dispatched nothing: %r" % (refused,))

    def test_the_plan_creates_a_NEW_piece(self) -> None:
        """THE FIX. The piece that is over is history, not the work."""
        before = {s.id for s in self.h.subtasks()}
        self.h.plan([self._item()])
        after = [s for s in self.h.subtasks() if s.id not in before]
        self.assertTrue(after,
                        "no new piece: the plan reused the piece that passed")
        self.assertNotEqual(self.passed.id, after[0].id)
        self.assertEqual(self.rel, (after[0].spec or {}).get("output_path"))

    def test_a_fresh_plan_still_reuses_the_work_that_is_done(self) -> None:
        """THE FIX. The rule is NARROW: only a REVISION makes a new piece.

        With no FAILED piece for the file, the plan names work that is
        already done -- so it reuses it and does not redo the file.
        """
        self.revised.state = SubtaskState.SUPERSEDED
        self.h.store.save_subtask(self.revised)
        item = self._item()
        item["spec"].pop("revision_of")
        before = {s.id for s in self.h.subtasks()}
        self.h.plan([item])
        after = [s for s in self.h.subtasks() if s.id not in before]
        self.assertFalse(after,
                         "a fresh plan redid work that had already passed")


class TestTheRootAbsoluteLinkIsTheFile(unittest.TestCase):
    """v2.2.260. A link to "/x" names the file "x"."""

    def test_the_manifest_is_part_of_the_deliverable(self) -> None:
        """THE FIX. The hand-over of frontend/index.html was refused for it."""
        files = {
            "frontend/index.html": (
                '<html><head><link rel="manifest" href="/manifest.webmanifest">'
                '<link rel="icon" href="/icon-192.png"></head>'
                '<body><script type="module" src="/src/main.tsx"></script>'
                '</body></html>'),
            "frontend/public/manifest.webmanifest": '{"name":"LumiGreet"}',
            "frontend/src/main.tsx": "export const x = 1;",
        }
        findings = check_web_set(files)
        missing = [f for f in findings if f.kind == "missing_asset"]
        detail = " | ".join(f.detail for f in missing)
        self.assertNotIn("manifest.webmanifest", detail,
                         "the manifest was called a missing file: %s" % detail)

    def test_a_file_the_deliverable_does_not_declare_is_still_an_error(self) -> None:
        """THE FIX. The rule did not get weaker."""
        files = {
            "frontend/index.html": (
                '<html><head><link rel="icon" href="/icon-192.png"></head>'
                '<body></body></html>'),
            "frontend/public/manifest.webmanifest": '{"name":"LumiGreet"}',
        }
        findings = check_web_set(files)
        missing = [f for f in findings if f.kind == "missing_asset"]
        self.assertTrue(missing, "a 404 was called consistent")
        self.assertIn("icon-192.png",
                      " | ".join(f.detail for f in missing))

    def test_a_relative_link_still_resolves_against_the_page(self) -> None:
        """THE FIX. The old resolution is unchanged."""
        files = {
            "frontend/index.html": (
                '<html><head><link rel="stylesheet" href="styles.css"></head>'
                '<body></body></html>'),
            "frontend/styles.css": ".a{color:red}",
        }
        findings = check_web_set(files)
        missing = [f for f in findings if f.kind == "missing_asset"]
        self.assertFalse(missing,
                         "a relative link was called missing: %r" % (missing,))


if __name__ == "__main__":
    unittest.main()
