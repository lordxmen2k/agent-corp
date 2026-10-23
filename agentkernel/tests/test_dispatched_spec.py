"""The kernel's capture of the ORIGINAL brief does not travel with the
work order (v2.2.118).

Live symptom: the Tico Coffee landing page (``fd52ea79``). The second
change request on a job handed the worker an assignment of 11,030
characters with the customer's change in it TWICE -- because the brief
of a job is REPLACED by a revision's assignment, so the next revision
read that assignment as the job's brief and nested it.

v2.2.118 fixed that by capturing the job's original brief under
``original_brief`` on the piece's spec. But the whole spec is
dispatched to the worker, so the capture travelled too -- and put the
job's brief in front of the worker a second time, next to the CONTEXT
block that already carries it. The duplication came back through the
front door.

So the capture stays in the STATE and the work order does not carry
it: the worker is shown the assignment, and the assignment's CONTEXT
block is where the original brief lives.

These tests fail on the old code.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import _dispatch  # noqa: E402

CID = "c1"

INDEX = "<!doctype html>\n<html><body>the delivered page</body></html>"
CSS = ".hero-cta {\n  margin: 0;\n}\n"

ORIGINAL_BRIEF = ("Tico Coffee Roasters is a family-run Costa Rican coffee "
                  "roaster. Build the landing page.")


class _Ctx:
    def __init__(self, company_id, tasks, bus):
        self.company_id = company_id
        self.tasks = tasks
        self.bus = bus


class TestTheCaptureDoesNotTravelWithTheWorkOrder(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        company = self.root / "companies" / CID
        company.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(company / "tasks.json")
        self.bus = MessageBus(company / "messages.jsonl")
        self.addCleanup(self.bus.close)
        self.bus._company_id = CID
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.inbox = self.bus.subscribe("Programmer")

        self.task = Task.new("job", spec={}, created_by="test")
        self.task.state = TaskState.IN_PROGRESS
        self.store.save(self.task)
        self.folder_rel = "jobs/%s" % self.task.id
        folder = self.root / "companies" / CID / "workspace" / self.folder_rel
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "index.html").write_text(INDEX, encoding="utf-8")
        (folder / "styles.css").write_text(CSS, encoding="utf-8")

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _piece(self, **spec_over) -> Subtask:
        spec = {
            "output_path": "%s/index.html" % self.folder_rel,
            "revision_of": "base-1",
            "change_request": "cr-1",
            "qc_feedback": "add width: 100% to .hero-cta",
            "base_version": 1,
            "target_file": "styles.css",
        }
        spec.update(spec_over)
        piece = Subtask.new(self.task.id, "Programmer", "the page (change)",
                             {}, final=True)
        piece.state = SubtaskState.READY
        piece.deliverable_path = "%s/index.html" % self.folder_rel
        piece.spec = spec
        self.store.save_subtask(piece)
        return piece

    def _dispatch_and_read(self, piece) -> dict:
        ctx = _Ctx(CID, self.store, self.bus)
        asyncio.run(_dispatch(piece, ctx))
        self.assertFalse(self.inbox.empty(), "the worker was not dispatched")
        return dict(self.inbox.get_nowait().body or {})

    def test_the_capture_is_not_dispatched_to_the_worker(self):
        """THE DEFECT: the capture travelled with the work order."""
        piece = self._piece(original_brief=ORIGINAL_BRIEF)
        body = self._dispatch_and_read(piece)
        spec = body.get("spec")
        self.assertIsInstance(spec, dict)
        self.assertNotIn(
            "original_brief", spec,
            "the kernel's capture of the original brief must not travel "
            "with the work order: the assignment's CONTEXT block already "
            "carries it, and the second copy is the duplication v2.2.118 "
            "removed")

    def test_the_work_order_still_travels(self):
        """THE OLD CASE: the assignment itself is still dispatched."""
        piece = self._piece(original_brief=ORIGINAL_BRIEF,
                            brief="THE CUSTOMER'S CHANGE: add width: 100%")
        body = self._dispatch_and_read(piece)
        spec = body.get("spec") or {}
        self.assertEqual(spec.get("brief"),
                         "THE CUSTOMER'S CHANGE: add width: 100%")
        self.assertEqual(spec.get("target_file"), "styles.css")
        self.assertEqual(spec.get("base_version"), 1)

    def test_a_spec_without_the_capture_is_dispatched_as_it_is(self):
        """THE OLD CASE: a first delivery's spec is untouched."""
        piece = self._piece(brief="build the page")
        body = self._dispatch_and_read(piece)
        spec = body.get("spec") or {}
        self.assertEqual(spec.get("brief"), "build the page")
        self.assertNotIn("original_brief", spec)


if __name__ == "__main__":
    unittest.main()
