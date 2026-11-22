"""A JOB THAT IS STILL WORKING IS NOT ASKED TO RE-PLAN, AND A MANIFEST
THAT POINTS AT A FILE THE PACKAGE DOES NOT CONTAIN IS A BROKEN PACKAGE.

v2.2.314. Found LIVE, in the customer's own job (company ``b0882d0f5ac3``,
job ``44c4247c-b201-4c5f-aa68-6a773cb85135``), on the deployed v2.2.313
build on 2026-11-22.

TWO DEFECTS, TWO CONTRACTS
--------------------------

**1. The ask for a new plan was not gated.** v2.2.313 gated ONE of the
two paths that ask the COO to re-plan a job whose piece failed -- the
delivery gate. The other one was still open. When a piece fails the QC,
``tools._emit_qc_failed`` wakes the CEO (whose prompt tells it to ask
the COO to re-plan) AND tells the COO directly. Both happened while the
rest of the job was still working.

A plan REPLACES the pieces it names. So every one of those asks was a
fresh round of work thrown away: the job reached 377 superseded pieces
and stopped moving. The pieces it superseded were the REVISIONS of the
failed piece -- each failed piece asked for a new plan, each new plan
superseded the revision that was already working on that file, and the
file was never finished.

The rule is the one v2.2.313 wrote down: **a job that is still working
is not asked to re-plan.** The ask waits for the job to be quiet.

**2. The QC could not see a manifest that points at files the package
does not contain.** The LumiGreet package declares 28 files, and one of
them -- ``frontend/public/manifest.webmanifest`` -- names three icons
that are NOT in the package::

    "icons": [
      {"src": "/icons/icon-192.png", "sizes": "192x192"},
      {"src": "/icons/icon-512.png", "sizes": "512x512"},
      {"src": "/icons/icon-maskable-512.png", "sizes": "512x512"}
    ]

The only image in the package is ``lumigreet.svg``; a 370 KB
``image-0.png`` sits unreferenced at the job root. So the worker wrote
an icon, but not at the path the manifest names, and nobody noticed.

The QC passed the manifest. The static checker bans the word
"placeholder", looks for unfilled template slots and reads the required
sections -- and none of those can see that a file is simply not there.
The customer receives a zip: an icon that is not in the zip does not
exist, and the app they install has no icon at all.

WHAT IS NOT A REFERENCE
-----------------------
A manifest also holds ROUTES. ``"start_url": "/"`` is a route, not a
file, and a check that flagged it would fail every manifest ever
written. Only the ``icons`` and ``screenshots`` lists are read, and only
a reference that names an ASSET is checked.

These tests fail on the old tree, on the ASSERTION and not on an import:
the old tree asked the COO to re-plan a job that was working, and the old
tree passed a package whose manifest pointed at three files that were not
in it.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path

from agentkernel import tools
from agentkernel.bus import MessageBus
from agentkernel.task import Subtask, SubtaskState, Task
from agentkernel.task_store import TaskStore
from agentkernel.tools import ToolContext


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict] = []


class _Harness(unittest.TestCase):
    """A company, a job, and the folders the kernel reads."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-v2314"
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        self.store = TaskStore(self.root / "companies" / self.cid / "tasks.json")
        self.task = Task.new("job", spec={"text": "build the package"},
                             created_by="test")
        self.store.save(self.task)
        self.job_dir = (self.root / "companies" / self.cid / "workspace"
                        / "jobs" / self.task.id)
        self.job_dir.mkdir(parents=True, exist_ok=True)

        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.bus._task_store = self.store
        self.bus._task_lookup_fn = self.store.get
        self.coo_inbox = self.bus.subscribe("COO")

    def tearDown(self) -> None:
        self.bus.close()
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

    def _ctx(self, role: str = "QC") -> ToolContext:
        return ToolContext(
            role=role, company_id=self.cid, bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id)

    def _piece(self, title: str, state: SubtaskState,
               verdict: str = "", notes: str = "") -> Subtask:
        piece = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer", title=title,
            spec={"output_path": "jobs/%s/%s" % (self.task.id, title)})
        piece.transition(SubtaskState.RUNNING, by="harness")
        if state in (SubtaskState.IN_QC, SubtaskState.FAILED,
                     SubtaskState.PASSED):
            piece.transition(SubtaskState.IN_QC, by="Programmer")
        if state == SubtaskState.FAILED:
            piece.transition(SubtaskState.FAILED, by="QC", note=notes)
        if verdict:
            piece.last_verdict = verdict
        if notes:
            piece.last_notes = notes
        self.store.save_subtask(piece)
        return piece


class TestTheJobIsNotRePlannedWhileItIsWorking(_Harness):
    """A job that is still working is not asked to re-plan."""

    def _emit(self) -> None:
        from agentkernel.tools import _emit_qc_failed
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(_emit_qc_failed(self.task.id, self._ctx()))
        finally:
            loop.close()

    def _wakeups(self) -> list[dict]:
        queue = self.bus.get_wakeup_queue("CEO")
        out: list[dict] = []
        while not queue.empty():
            out.append(queue.get_nowait())
        return out

    def _revision_asks(self) -> int:
        n = 0
        while not self.coo_inbox.empty():
            msg = self.coo_inbox.get_nowait()
            body = msg.body if isinstance(msg.body, dict) else {}
            if "Revision needed" in str(body.get("text") or ""):
                n += 1
        return n

    def test_the_ceo_is_not_woken_while_the_job_is_working(self):
        """THE LIVE CASE: the CEO woke up and asked for a new plan while
        twenty pieces were still writing."""
        self._piece("compose.yaml", SubtaskState.FAILED, verdict="fail",
                    notes="the file is not there")
        self._piece("backend/src/server.ts", SubtaskState.RUNNING)
        self._emit()
        wakeups = self._wakeups()
        self.assertEqual(
            [], wakeups,
            "the CEO was woken with a qc_fail event while the job was still "
            "WORKING: the plan it asks for replaces the pieces that are "
            "writing the files right now")

    def test_the_coo_is_not_asked_while_the_job_is_working(self):
        """THE LIVE CASE: the COO was told DIRECTLY to re-plan."""
        self._piece("compose.yaml", SubtaskState.FAILED, verdict="fail",
                    notes="the file is not there")
        self._piece("backend/src/server.ts", SubtaskState.RUNNING)
        self._emit()
        self.assertEqual(
            0, self._revision_asks(),
            "the COO was asked to re-plan a job that was still WORKING: the "
            "plan replaces the pieces that are writing the files right now")

    def test_a_piece_in_qc_also_counts_as_working(self):
        """A piece that is in the QC is not finished work either."""
        self._piece("compose.yaml", SubtaskState.FAILED, verdict="fail",
                    notes="the file is not there")
        self._piece("backend/src/server.ts", SubtaskState.IN_QC)
        self._emit()
        self.assertEqual(
            [], self._wakeups(),
            "the CEO was woken while a piece was still with the QC")
        self.assertEqual(
            0, self._revision_asks(),
            "the COO was asked to re-plan while a piece was still with the QC")

    def test_the_deferral_is_counted(self):
        """An operator has to be able to see that the ask was held back."""
        before = self.bus.crutch_counters.get("qc_fail_deferred_until_quiet", 0)
        self._piece("compose.yaml", SubtaskState.FAILED, verdict="fail",
                    notes="the file is not there")
        self._piece("backend/src/server.ts", SubtaskState.RUNNING)
        self._emit()
        after = self.bus.crutch_counters.get("qc_fail_deferred_until_quiet", 0)
        self.assertEqual(
            before + 1, after,
            "the held-back ask was not counted: the operator cannot see a "
            "re-plan that was refused because the job was still working")

    def test_a_quiet_job_is_still_asked_to_re_plan(self):
        """THE OLD CASE MUST NOT CHANGE: a job with a failed piece and
        nothing in flight IS asked to re-plan."""
        self._piece("compose.yaml", SubtaskState.FAILED, verdict="fail",
                    notes="the file is not there")
        self._emit()
        wakeups = self._wakeups()
        self.assertEqual(
            1, len(wakeups),
            "the CEO was NOT woken for a failed piece on a quiet job: the "
            "work that piece owes would never be planned")
        self.assertEqual(
            "qc_fail", wakeups[0].get("event"),
            "the wrong event reached the CEO: %r" % (wakeups[0],))

    def test_a_quiet_job_is_still_told_to_re_plan(self):
        """THE OLD CASE MUST NOT CHANGE: the COO still hears about it."""
        self._piece("compose.yaml", SubtaskState.FAILED, verdict="fail",
                    notes="the file is not there")
        self._emit()
        self.assertEqual(
            1, self._revision_asks(),
            "the COO was NOT asked to re-plan a failed piece on a quiet job")


class TestAManifestMustPointAtFilesThePackageHolds(_Harness):
    """A package must contain every file its manifest points at."""

    def _write(self, rel: str, content: str) -> None:
        path = self.job_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def _manifest_json(self, icons: list[str]) -> str:
        return json.dumps({
            "name": "LumiGreet",
            "start_url": "/",
            "scope": "/",
            "display": "standalone",
            "icons": [{"src": src, "sizes": "192x192"} for src in icons],
        }, indent=2)

    def _manifest(self, names: list[str]) -> dict:
        return {"files": [{"path": n} for n in names]}

    def test_a_manifest_that_points_at_a_missing_icon_fails_the_package(self):
        """THE LIVE CASE: the manifest named three icons and the package
        held none of them, and the QC passed it."""
        self._write("frontend/public/manifest.webmanifest",
                    self._manifest_json(["/icons/icon-192.png",
                                         "/icons/icon-512.png"]))
        self._write("lumigreet.svg", "<svg xmlns='http://www.w3.org/2000/svg'/>")
        manifest = self._manifest(["frontend/public/manifest.webmanifest",
                                   "lumigreet.svg"])
        failures = tools._run_package_checks(
            self.cid, self.task.id, {}, manifest)
        self.assertTrue(
            failures,
            "a package whose manifest points at /icons/icon-192.png -- which "
            "is not in the package -- PASSED the check: the customer would "
            "install an app with no icon")
        self.assertTrue(
            any("icon-192.png" in f for f in failures),
            "the failure does not name the missing file: %r" % (failures,))

    def test_a_manifest_whose_icons_are_in_the_package_passes(self):
        """THE OLD CASE MUST NOT CHANGE: a whole package passes."""
        self._write("frontend/public/manifest.webmanifest",
                    self._manifest_json(["/icons/icon-192.png"]))
        self._write("frontend/public/icons/icon-192.png", "PNG-ish")
        manifest = self._manifest(["frontend/public/manifest.webmanifest",
                                   "frontend/public/icons/icon-192.png"])
        failures = tools._run_package_checks(
            self.cid, self.task.id, {}, manifest)
        self.assertEqual(
            [], failures,
            "a package that DOES hold the file its manifest names was "
            "failed: %r" % (failures,))

    def test_a_route_is_not_a_missing_file(self):
        """``start_url`` and ``scope`` are routes, not files."""
        self._write("frontend/public/manifest.webmanifest",
                    self._manifest_json([]))
        manifest = self._manifest(["frontend/public/manifest.webmanifest"])
        failures = tools._run_package_checks(
            self.cid, self.task.id, {}, manifest)
        self.assertEqual(
            [], failures,
            "a manifest was failed for a ROUTE: %r" % (failures,))

    def test_a_file_the_job_still_owes_is_not_a_missing_file(self):
        """A file a live piece has not written YET is late, not missing."""
        self._write("frontend/public/manifest.webmanifest",
                    self._manifest_json(["/icons/icon-192.png"]))
        manifest = self._manifest(["frontend/public/manifest.webmanifest"])
        owning = self._piece("frontend/public/icons/icon-192.png",
                             SubtaskState.RUNNING)
        try:
            failures = tools._run_package_checks(
                self.cid, self.task.id, {}, manifest, tasks=self.store)
        except TypeError:
            self.fail(
                "the package check cannot see what the job still owes: a "
                "file that a live piece is going to write is reported as "
                "missing")
        self.assertEqual(
            [], failures,
            "a package was failed for a file that the piece %s still owes: "
            "%r" % (owning.id[:8], failures))

    def test_a_manifest_that_is_not_json_is_not_a_kernel_failure(self):
        """A broken manifest is the reviewer's business, not a crash."""
        self._write("frontend/public/manifest.webmanifest", "{not json")
        manifest = self._manifest(["frontend/public/manifest.webmanifest"])
        failures = tools._run_package_checks(
            self.cid, self.task.id, {}, manifest)
        self.assertEqual(
            [], failures,
            "a manifest that is not JSON was failed by the machine check "
            "instead of being handed to the reviewer: %r" % (failures,))


if __name__ == "__main__":
    unittest.main()
