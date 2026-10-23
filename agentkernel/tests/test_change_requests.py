"""A shipped job can be changed, and the old version stays downloadable.

v2.2.78.

The customer's job:

    "We need an area inside each job where, even after it is finished,
     we can make suggestions or changes or updates -- maybe the image it
     generated is not centred correctly -- without having to create a
     brand new job from scratch."

The rule this module exists to enforce:

    **A shipped job is final -- until the CUSTOMER asks for a change.**

v2.2.71 made a shipped job final: the manifest, the archive and the
files on disk must agree, and no worker may write into a shipped job.
That rule is right. A change request is therefore an EXPLICIT, VERSIONED
reopening, and it must not silently rewrite what the customer already
received.

These tests fail on the old code (the module does not exist there).
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


class TestTheChangesArea(unittest.TestCase):
    def setUp(self):
        from agentkernel import changes  # noqa: F401
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.task = Task.new("job", spec={"brief": "Build the page."},
                             created_by="OWNER")
        self.store.save(self.task)
        self.page = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="the page", final=True,
            spec={"brief": "Build the page.",
                  "output_path": f"jobs/{self.task.id}/index.html"},
        )
        self.page.state = SubtaskState.PASSED
        self.page.deliverable_path = f"jobs/{self.task.id}/index.html"
        self.store.save_subtask(self.page)

    def tearDown(self):
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self._tmp.cleanup()

    # -- helpers ---------------------------------------------------------

    def _folder(self) -> Path:
        return (Path(self.root) / "companies" / self.cid / "workspace"
                / "jobs" / self.task.id)

    def _deliver(self) -> None:
        """The job ships: version 1 is on disk."""
        folder = self._folder()
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "index.html").write_text(
            "<html><body><h1>Fourteen farms, one roast</h1></body></html>",
            encoding="utf-8")
        self.task.transition(TaskState.IN_PROGRESS, by="CEO")
        self.task.transition(TaskState.DELIVERED, by="CEO")
        self.store.save(self.task)

    def _open(self, text: str = "the image is not centred", **kw):
        import asyncio
        from agentkernel.changes import open_change_request
        return asyncio.run(open_change_request(
            company_id=self.cid, task_id=self.task.id, text=text,
            tasks=self.store, bus=self.bus, **kw))

    # -- the feature -----------------------------------------------------

    def test_a_change_request_on_a_shipped_job_produces_the_next_version(self):
        self._deliver()
        result = self._open()
        self.assertNotIn("error", result, result)
        self.assertEqual(2, result["version"],
                         "the change must produce the next version")
        self.assertEqual(1, result["previous_version"])

    def test_the_version_the_customer_already_has_stays_downloadable(self):
        self._deliver()
        self._open()
        snap = self._folder() / ".versions" / "v1"
        self.assertTrue(snap.is_dir(),
                        "the delivered version was not snapshotted")
        self.assertTrue((snap / "index.html").is_file(),
                        "the delivered file is not in the snapshot")

    def test_the_job_re_opens_and_the_worker_is_dispatched(self):
        self._deliver()
        result = self._open()
        self.assertEqual(TaskState.IN_PROGRESS, self.task.state,
                         "the job did not re-open for the change")
        subs = self.store.all_subtasks(parent_id=self.task.id)
        revisions = [s for s in subs if s.id != self.page.id]
        self.assertEqual(1, len(revisions), "no revision subtask was created")
        rev = revisions[0]
        self.assertEqual("Programmer", rev.assigned_to)
        self.assertEqual(self.page.id, rev.spec.get("revision_of"))
        self.assertIn("not centred", str(rev.spec.get("qc_feedback") or ""))
        self.assertEqual(rev.id, result["subtask_id"])

    def test_the_worker_is_woken_with_the_previous_draft(self):
        self._deliver()
        # Subscribe BEFORE the request: the bus fans out to the
        # subscribers that exist when the message is published.
        inbox = self.bus.subscribe("Programmer")
        self._open()
        # The worker must not have to read a file to find its own
        # previous draft.
        msgs = []
        while True:
            try:
                msgs.append(inbox.get_nowait())
            except Exception:  # noqa: BLE001
                break
        self.assertTrue(msgs, "the worker was never dispatched")
        body = msgs[-1].body or {}
        self.assertIn("previous_draft", body)
        self.assertIn("Fourteen farms", str(body.get("previous_draft")))

    def test_a_change_request_on_a_running_job_is_refused(self):
        """The kernel must not reopen a job that is still working."""
        self.task.transition(TaskState.IN_PROGRESS, by="CEO")
        self.store.save(self.task)
        result = self._open()
        self.assertIn("error", result)
        self.assertNotIn("change_request", result,
                         "a refusal must not look like a delivery")
        self.assertEqual(TaskState.IN_PROGRESS, self.task.state)

    def test_an_empty_request_is_refused(self):
        self._deliver()
        result = self._open("   ")
        self.assertIn("error", result)

    def test_a_question_does_not_reopen_the_job(self):
        self._deliver()
        result = self._open("which font did you use?", kind="question")
        self.assertNotIn("error", result, result)
        self.assertEqual(TaskState.DELIVERED, self.task.state,
                         "a question must not touch the deliverable")
        self.assertEqual(0, result["version"])

    def test_a_question_is_answered_and_recorded(self):
        self._deliver()
        self._open("which font did you use?", kind="question")
        from agentkernel.changes import record_answer
        cr = record_answer(self.cid, self.task.id, "Fraunces, a serif face.")
        self.assertIsNotNone(cr, "the answer was not recorded")
        self.assertEqual("done", cr.status)
        self.assertIn("Fraunces", cr.answer)

    def test_the_request_is_closed_when_its_version_ships(self):
        self._deliver()
        result = self._open()
        from agentkernel.changes import close_shipped_version, store_for
        close_shipped_version(self.cid, self.task.id, result["version"])
        cr = store_for(self.cid).all(self.task.id)[-1]
        self.assertEqual("done", cr.status)

    def test_the_versions_are_listed_oldest_first(self):
        self._deliver()
        self._open()
        from agentkernel.changes import list_versions
        versions = list_versions(self.cid, self.task.id)
        self.assertEqual(2, len(versions), versions)
        self.assertEqual(1, versions[0]["version"])
        self.assertFalse(versions[0]["live"])
        self.assertEqual(2, versions[1]["version"])
        self.assertTrue(versions[1]["live"])

    def test_the_revision_subtask_starts_running(self):
        """The revision must be a RUNNING subtask, not a READY one.

        The first version of the dispatch published a message of its
        own and forgot the rest of the kernel's dispatch. The subtask
        stayed READY, and the auto-deliver watchdog -- which skips a
        job that has a READY or BLOCKED subtask -- skipped the job.
        """
        self._deliver()
        result = self._open()
        sub = self.store.get_subtask(result["subtask_id"])
        self.assertIsNotNone(sub)
        self.assertEqual(SubtaskState.RUNNING, sub.state,
                         "the revision subtask is %s, not RUNNING -- the "
                         "auto-deliver watchdog skips the job" % sub.state)

    def test_the_assignment_carries_what_the_worker_needs(self):
        """The kernel's own dispatch, not a copy of it.

        The worker gets the previous draft and the sections its role
        card requires. A check the worker cannot know about can never
        pass.
        """
        self._deliver()
        inbox = self.bus.subscribe("Programmer")
        self._open()
        msgs = []
        while True:
            try:
                msgs.append(inbox.get_nowait())
            except Exception:  # noqa: BLE001
                break
        self.assertTrue(msgs, "the worker was never dispatched")
        body = msgs[-1].body or {}
        self.assertIn("previous_draft", body)
        self.assertIn("Fourteen farms", str(body.get("previous_draft")))
        self.assertIn("subtask_id", body)
        # The change request's text is in the assignment: the worker
        # must know WHAT it is being asked to change.
        spec = body.get("spec") or {}
        self.assertIn("not centred", str(spec.get("qc_feedback") or ""))

    def test_the_requests_are_listed_in_the_area(self):
        self._deliver()
        self._open("centre the image")
        self._open("which font?", kind="question")
        from agentkernel.changes import store_for
        items = store_for(self.cid).all(self.task.id)
        self.assertEqual(2, len(items))
        self.assertEqual(["change", "question"], [c.kind for c in items])


if __name__ == "__main__":
    unittest.main()
