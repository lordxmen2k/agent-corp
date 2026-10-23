"""The version number counts the versions the CUSTOMER RECEIVED.

v2.2.100.

THE LIVE DEFECT
---------------
The live Tico Coffee job (``fd52ea79``) had delivered exactly ONE
version of its landing page. Its ``.versions/`` folder held THREE
snapshots, and its change-request list held three requests:

* ``2154ab31`` -- failed. The reviewer was right: the revision rewrote
  the page instead of editing it.
* ``6a1c37bf`` -- failed. The reviewer was right again.
* ``1691529c`` -- **open, with no subtask behind it**. This one crashed
  the request half-way through (the ``%``-format bug of v2.2.99) after
  the snapshot and the record had already been written.

The version number was derived from the number of snapshot folders::

    current_version = len(.versions/v*) + 1

so it counted every ATTEMPT. The customer's next change request was
going to be told:

    This is version 5 of the deliverable; version 4 stays downloadable.

They had received one version.

THE RULE
--------
A version number counts DELIVERIES. A change request that fails does not
produce a version, does not leave a snapshot behind, and does not close
the customer's ability to ask again. A request that never reached the
worker is closed, not left open for ever.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.changes import (  # noqa: E402
    STATUS_FAILED, STATUS_WORKING, ChangeRequestStore, current_version,
    job_folder, open_change_request, store_path,
)
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402

APPROVED = "<html><body><h1>APPROVED PAGE</h1></body></html>"
REWRITE = "<html><body><h1>REWRITTEN INSTEAD</h1></body></html>"


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class _Harness:
    """A DELIVERED job with a delivered piece, on disk."""

    def __init__(self, tmp: str):
        self.root = Path(tmp)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = self.cid
        # ONE subscription: the bus dispatches a role's message to its
        # first IDLE subscriber, so a second subscribe() would leave the
        # first inbox as the idle one.
        self.inbox = self.bus.subscribe("Programmer")
        self.task = Task.new("Tico Coffee Roasters landing page",
                             spec={"brief": "Build the page."},
                             created_by="OWNER")
        self.task.state = TaskState.DELIVERED
        self.store.save(self.task)
        self.sub = Subtask.new(parent_id=self.task.id,
                               assigned_to="Programmer",
                               title="Build the landing page", final=True,
                               spec={"output_path":
                                     f"jobs/{self.task.id}/index.html"})
        self.sub.state = SubtaskState.PASSED
        self.sub.deliverable_path = f"jobs/{self.task.id}/index.html"
        self.store.save_subtask(self.sub)
        self.folder = job_folder(self.cid, self.task.id)
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "index.html").write_text(APPROVED, encoding="utf-8")

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def ctx(self, subtask_id: str = "") -> ToolContext:
        return ToolContext(
            role="QC", company_id=self.cid, bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=subtask_id or self.sub.id)

    # -- the customer's action ------------------------------------------

    def ask_for_a_change(self, text: str = "add width: 100% to .hero-media") \
            -> dict:
        return asyncio.run(open_change_request(
            company_id=self.cid, task_id=self.task.id, text=text,
            tasks=self.store, bus=self.bus))

    # -- the revision, and its failure ----------------------------------

    def fail_the_revision(self, result: dict) -> dict:
        """The reviewer rules the revision a FAIL. The kernel rolls back."""
        sub_id = str(result.get("subtask_id") or "")
        sub = self.store.get_subtask(sub_id)
        sub.state = SubtaskState.IN_QC
        sub.deliverable_path = f"jobs/{self.task.id}/index.html"
        self.store.save_subtask(sub)
        # The worker rewrote the page instead of editing it.
        (self.folder / "index.html").write_text(REWRITE, encoding="utf-8")
        from agentkernel.tools import _qc_verdict
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_qc_verdict.fn({
                "verdict": "fail",
                "notes": "the requested change is not implemented",
                "deliverable_path": f"jobs/{self.task.id}/index.html",
                "subtask_id": sub_id,
            }, self.ctx(sub_id)))
        finally:
            loop.close()

    def ship_the_revision(self, result: dict) -> dict:
        """The reviewer PASSES the revision, and the job SHIPS.

        The request closes when the version SHIPS -- the package is
        rebuilt at delivery, and that is the one place that decides
        "the job shipped, here is its package".
        """
        sub_id = str(result.get("subtask_id") or "")
        sub = self.store.get_subtask(sub_id)
        sub.state = SubtaskState.IN_QC
        sub.deliverable_path = f"jobs/{self.task.id}/index.html"
        self.store.save_subtask(sub)
        (self.folder / "index.html").write_text(
            "<html><body><h1>EDITED, NOT REWRITTEN</h1></body></html>",
            encoding="utf-8")
        from agentkernel.tools import _qc_verdict, refresh_task_package
        loop = asyncio.new_event_loop()
        try:
            verdict = loop.run_until_complete(_qc_verdict.fn({
                "verdict": "pass",
                "notes": "the change is made",
                "deliverable_path": f"jobs/{self.task.id}/index.html",
                "subtask_id": sub_id,
            }, self.ctx(sub_id)))
            # The job ships.
            task = self.store.get(self.task.id)
            task.transition(TaskState.DELIVERED, by="CEO", force=True)
            self.store.save(task)
            refresh_task_package(self.ctx(sub_id), self.task.id)
            return verdict
        finally:
            loop.close()


class TestTheVersionCountsDeliveries(unittest.TestCase):
    """A failed change request does not produce a version."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self._tmp.cleanup()

    def test_the_first_change_is_version_2(self):
        """The customer has version 1, so their change is version 2."""
        result = self.h.ask_for_a_change()
        self.assertEqual(2, result["version"])
        self.assertEqual(1, result["previous_version"])

    def test_a_failed_change_does_not_consume_a_version(self):
        """The next change is still version 2, not version 3.

        On the old code the version was the number of snapshot folders
        plus one, and the failed attempt left its snapshot behind -- so
        the customer was told their next change produced version 3.
        """
        result = self.h.ask_for_a_change()
        self.h.fail_the_revision(result)
        self.assertEqual(1, current_version(self.h.cid, self.h.task.id),
                         "a failed change must not count as a delivery")
        again = self.h.ask_for_a_change()
        self.assertEqual(2, again["version"],
                         "the customer must be told the version they have, "
                         "not the number of attempts")

    def test_a_failed_change_does_not_leave_a_snapshot_behind(self):
        """The snapshot of a failed attempt was a duplicate, not a version."""
        result = self.h.ask_for_a_change()
        snap = self.h.folder / ".versions" / "v1"
        self.assertTrue(snap.is_dir(), "the snapshot must be taken first")
        self.h.fail_the_revision(result)
        self.assertFalse(snap.exists(),
                         "the snapshot of a failed attempt must be released")

    def test_a_failed_change_leaves_the_customer_with_their_version(self):
        """The delivered files are live again."""
        result = self.h.ask_for_a_change()
        self.h.fail_the_revision(result)
        self.assertEqual(APPROVED,
                         (self.h.folder / "index.html").read_text(
                             encoding="utf-8"))
        self.assertEqual(TaskState.DELIVERED,
                         self.h.store.get(self.h.task.id).state)

    def test_the_request_is_recorded_as_failed(self):
        """So the customer can see what happened and ask again."""
        result = self.h.ask_for_a_change()
        self.h.fail_the_revision(result)
        crs = ChangeRequestStore(store_path(self.h.cid))
        cr = crs.get(str(result["change_request"]["id"]))
        self.assertIsNotNone(cr)
        self.assertEqual(STATUS_FAILED, cr.status)

    def test_a_shipped_change_does_produce_the_next_version(self):
        """The old case still works: a delivery increments the version."""
        result = self.h.ask_for_a_change()
        self.h.ship_the_revision(result)
        # The request closes when its version ships.
        crs = ChangeRequestStore(store_path(self.h.cid))
        cr = crs.get(str(result["change_request"]["id"]))
        self.assertIsNotNone(cr)
        self.assertEqual("done", cr.status)
        self.assertEqual(2, current_version(self.h.cid, self.h.task.id),
                         "a shipped change IS a delivery")
        # And the snapshot of the version they had is kept: it is the
        # version they received.
        self.assertTrue((self.h.folder / ".versions" / "v1").is_dir(),
                        "the version the customer received stays downloadable")


class TestARequestThatNeverReachedTheWorker(unittest.TestCase):
    """The zombie the %-format crash left behind."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self._tmp.cleanup()

    def _make_a_zombie(self) -> None:
        """A request that was recorded but never dispatched."""
        crs = ChangeRequestStore(store_path(self.h.cid))
        from agentkernel.changes import ChangeRequest
        cr = ChangeRequest(id="zombie01", task_id=self.h.task.id,
                           kind="change", text="add width: 100% to .hero",
                           requested_by="OWNER", created_at=1.0,
                           status=STATUS_WORKING, version=4)
        crs.add(cr)
        # And the snapshot it took.
        snap = self.h.folder / ".versions" / "v4"
        snap.mkdir(parents=True, exist_ok=True)
        (snap / "index.html").write_text(APPROVED, encoding="utf-8")

    def _reconcile(self) -> dict:
        # Imported here, not at the top, so this file still IMPORTS on
        # the old code -- where the function does not exist. The point of
        # the old-code check is to watch the meaningful assertions fail,
        # not to watch an ImportError.
        from agentkernel.changes import reconcile_versions
        return reconcile_versions(self.h.cid, self.h.task.id)

    def test_a_zombie_request_is_closed(self):
        """A request with no work behind it is not work in progress."""
        self._make_a_zombie()
        rec = self._reconcile()
        self.assertIn("zombie01", rec["closed_requests"])
        crs = ChangeRequestStore(store_path(self.h.cid))
        self.assertEqual(STATUS_FAILED, crs.get("zombie01").status)

    def test_a_zombie_request_does_not_consume_a_version(self):
        """It does not make the customer's next change version 5."""
        self._make_a_zombie()
        self._reconcile()
        self.assertEqual(1, current_version(self.h.cid, self.h.task.id))
        result = self.h.ask_for_a_change()
        self.assertEqual(2, result["version"])

    def test_the_snapshot_of_a_zombie_is_removed(self):
        """It was a duplicate of the live folder."""
        self._make_a_zombie()
        rec = self._reconcile()
        self.assertIn("v4", rec["removed_snapshots"])
        self.assertFalse((self.h.folder / ".versions" / "v4").exists())

    def test_the_reconcile_leaves_the_delivered_version_alone(self):
        """It repairs the bookkeeping, not the customer's files."""
        self._make_a_zombie()
        self._reconcile()
        self.assertEqual(APPROVED,
                         (self.h.folder / "index.html").read_text(
                             encoding="utf-8"))


class TestTheOldCountingRule(unittest.TestCase):
    """The rule this file replaces, shown to be wrong."""

    def test_the_old_rule_counted_attempts(self):
        """Three snapshot folders, one delivered version, version 5."""
        import tempfile as _tempfile
        with _tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root / ".versions"
            for n in (1, 2, 3):
                (base / ("v%d" % n)).mkdir(parents=True, exist_ok=True)
            old_rule = len(list(base.glob("v*"))) + 1
            self.assertEqual(4, old_rule,
                             "the old rule counts three failed attempts")
            self.assertNotEqual(1, old_rule,
                                "the old rule is not the delivered version")


if __name__ == "__main__":
    unittest.main()
