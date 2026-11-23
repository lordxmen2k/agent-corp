"""A DEAD BRANCH must not strand the job.

v2.2.103.

THE LIVE DEFECT
---------------
The Tico Coffee Roasters landing page (job ``fd52ea79``, company
``cd08aa95e7e7``) is DEADLOCKED. The customer received version 1 and
then asked for changes; the job is still ``in_progress`` and cannot
move:

* the auto-deliver watchdog logged, every 15 seconds, for ever::

      auto-deliver: task fd52ea79 has FAILED subtask; skipping

  The FAILED subtask was ``e94f366c`` -- the revision the customer
  asked for, which failed and was rolled back. It is a DEAD BRANCH: the
  change did not go through, the delivered version stands, and nobody
  is working on that piece any more. It blocked the job for ever.

* the customer could not ask for another change either: the Changes
  area refuses a change while a job is running, and the job was stuck
  ``in_progress`` because the rollback never ran.

Three things had to be true for that to happen, and all three were
true:

1. the delivery gate treated a FAILED piece as a blocker for ever,
   with no way to tell a dead branch from a live failure;
2. the boot recovery only looked at the change requests that were
   still OPEN -- the request behind the failed revision had already
   been marked failed, so the recovery skipped the job;
3. the STALL path -- the way this revision actually died ("no progress:
   Programmer never produced the file after 3 re-asks") -- had no
   rollback at all: it failed the JOB.

THE RULES
---------
1. **A failed revision is a rollback, not a failed job.** The
   customer's DELIVERY stands: the delivered version is restored, the
   request is recorded as failed so the customer can see it, and the
   job goes back to ``delivered`` so the customer can ask again.
2. **A dead branch does not block the delivery.** A failed revision
   whose change request is CLOSED is excluded from the gate, exactly
   like a SUPERSEDED piece.
3. **A genuine failure still blocks.** A failed piece with no change
   request behind it is the job's own work failing, and a failed
   revision whose request is still open is a change that is still
   expected. Neither may ship.
4. **A job with a LIVE revision is not stranded.** Another
   change-request piece that is running or in_qc means the job is in
   progress, and the rollback must not throw that work away.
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
from agentkernel.changes import (  # noqa: E402
    STATUS_FAILED, STATUS_WORKING, ChangeRequest, ChangeRequestStore,
    job_folder, store_path, version_dir,
)
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


class _Harness:
    """The live Tico Coffee job, in miniature.

    A DELIVERED job (version 1 on disk), a change request the customer
    opened against it, and the revision piece that request created.
    """

    def __init__(self, tmp: str,
                 request_status: str = STATUS_WORKING,
                 revision_state: SubtaskState = SubtaskState.FAILED,
                 task_state: TaskState = TaskState.IN_PROGRESS):
        self.root = Path(tmp)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus.set_company_id_resolver(lambda _tid: self.cid)
        self.bus._company_id = self.cid

        self.task = Task.new("job", spec={"brief": "Build the page."},
                              created_by="OWNER")
        self.task.state = TaskState.DELIVERED
        self.store.save(self.task)

        # The piece the customer received.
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
        # The DELIVERED version: version 1.
        self.v1 = version_dir(self.cid, self.task.id, 1)
        self.v1.mkdir(parents=True, exist_ok=True)
        (self.v1 / "index.html").write_text("<html>APPROVED PAGE</html>",
                                            encoding="utf-8")
        (self.v1 / "styles.css").write_text(".wrap{color:#111}",
                                             encoding="utf-8")
        # The bytes the customer received, kept for the byte-for-byte
        # comparison: the snapshot is released by the rollback.
        self.approved_html = (self.v1 / "index.html").read_bytes()
        self.approved_css = (self.v1 / "styles.css").read_bytes()
        # The live files are the FAILED attempt: a rewrite plus a stray
        # archive.
        (self.folder / "index.html").write_text("<html>REWRITTEN PAGE</html>",
                                                encoding="utf-8")
        (self.folder / "styles.css").write_text(".other{color:#999}",
                                                 encoding="utf-8")
        (self.folder / "index.zip").write_bytes(b"PK\x03\x04stray")

        # The change request, and the revision piece it created.
        self.crs = ChangeRequestStore(store_path(self.cid))
        self.cr = ChangeRequest(id="cr1", task_id=self.task.id, kind="change",
                                text="centre the hero image",
                                requested_by="OWNER", created_at=1.0,
                                status=request_status, version=2)
        self.crs.add(self.cr)
        self.rev = Subtask.new(parent_id=self.task.id,
                               assigned_to="Programmer",
                               title="Build the landing page (customer change)",
                               final=True,
                               spec={"output_path":
                                     f"jobs/{self.task.id}/index.html",
                                     "revision_of": self.sub.id,
                                     "change_request": self.cr.id})
        self.rev.state = revision_state
        self.rev.deliverable_path = f"jobs/{self.task.id}/index.html"
        self.store.save_subtask(self.rev)
        self.cr.subtask_id = self.rev.id
        self.crs.save(self.cr)

        # The job is open again: the customer asked for a change.
        task = self.store.get(self.task.id)
        task.state = task_state
        self.store.save(task)

    def add_live_revision(self) -> Subtask:
        """Another change request, being worked on RIGHT NOW."""
        cr = ChangeRequest(id="cr2", task_id=self.task.id, kind="change",
                           text="make the hero image larger",
                           requested_by="OWNER", created_at=2.0,
                           status=STATUS_WORKING, version=3)
        self.crs.add(cr)
        rev = Subtask.new(parent_id=self.task.id,
                          assigned_to="Programmer",
                          title="Build the landing page (customer change)",
                          final=True,
                          spec={"output_path":
                                f"jobs/{self.task.id}/index.html",
                                "revision_of": self.sub.id,
                                "change_request": cr.id})
        rev.state = SubtaskState.RUNNING
        rev.deliverable_path = f"jobs/{self.task.id}/index.html"
        self.store.save_subtask(rev)
        cr.subtask_id = rev.id
        self.crs.save(cr)
        return rev

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def parent_pieces(self) -> list[dict]:
        """The pieces the watchdog collects for this job.

        Built the way ``bus._auto_deliver_watchdog`` builds them: from
        the SINGLE WRITER (the task store), with the SUPERSEDED filter
        applied.
        """
        subs = self.store.all_subtasks(self.task.id)
        parent_subs = [
            {
                "id": s.id,
                "state": s.state.value,
                "deliverable_path": s.deliverable_path,
                "spec": s.spec or {},
                "title": s.title,
            }
            for s in subs
        ]
        # The watchdog's own SUPERSEDED filter.
        parent_subs = [
            s for s in parent_subs
            if str(s.get("state") or "") != SubtaskState.SUPERSEDED.value
        ]
        return parent_subs

    def gate_pieces(self) -> list[dict]:
        """The pieces the DELIVERY GATE checks, the way the watchdog does.

        The watchdog is a 15-second loop that needs a live company, so
        the gate is exercised through the ONE helper it uses to decide
        which failed pieces are dead branches -- and through the same
        two filters the watchdog applies around it.
        """
        parent_subs = self.parent_pieces()
        # And the v2.2.103 dead-branch filter.
        dead = self.bus._dead_branch_revisions(self.task.id, parent_subs,
                                               company_id=self.cid)
        return [s for s in parent_subs
                if str(s.get("id") or "") not in dead]


class TestTheStrandedJobIsRecovered(unittest.TestCase):
    """The live job: the request is ALREADY failed and the job is stuck."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name, request_status=STATUS_FAILED)

    def tearDown(self):
        self.h.close()
        self._tmp.cleanup()

    def test_the_job_is_rolled_back(self):
        from agentkernel.changes import recover_stranded_jobs
        out = recover_stranded_jobs(self.h.cid, self.h.store)
        self.assertEqual(1, len(out), "the stranded job must be recovered")
        self.assertEqual(self.h.task.id, out[0]["task_id"])
        self.assertEqual(self.h.cr.id, out[0]["change_request_id"])

    def test_the_delivered_file_is_live_again_byte_for_byte(self):
        from agentkernel.changes import recover_stranded_jobs
        recover_stranded_jobs(self.h.cid, self.h.store)
        self.assertEqual(self.h.approved_html,
                         (self.h.folder / "index.html").read_bytes())
        self.assertEqual(self.h.approved_css,
                         (self.h.folder / "styles.css").read_bytes())

    def test_the_failed_attempts_own_files_are_removed(self):
        from agentkernel.changes import recover_stranded_jobs
        recover_stranded_jobs(self.h.cid, self.h.store)
        self.assertFalse((self.h.folder / "index.zip").exists(),
                         "a file the failed attempt added must not be "
                         "delivered")

    def test_the_job_goes_back_to_delivered(self):
        """So the customer can ask for the change again."""
        from agentkernel.changes import recover_stranded_jobs
        recover_stranded_jobs(self.h.cid, self.h.store)
        self.assertEqual(TaskState.DELIVERED,
                         self.h.store.get(self.h.task.id).state)

    def test_the_request_is_recorded_as_failed(self):
        from agentkernel.changes import recover_stranded_jobs
        recover_stranded_jobs(self.h.cid, self.h.store)
        cr = self.h.crs.get("cr1")
        self.assertEqual(STATUS_FAILED, cr.status)


class TestALiveRevisionIsNotStranded(unittest.TestCase):
    """A job that is being worked on RIGHT NOW is not stranded."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name, request_status=STATUS_FAILED)
        self.live = self.h.add_live_revision()

    def tearDown(self):
        self.h.close()
        self._tmp.cleanup()

    def test_the_job_is_left_alone(self):
        from agentkernel.changes import recover_stranded_jobs
        out = recover_stranded_jobs(self.h.cid, self.h.store)
        self.assertEqual([], out,
                         "a job with a live revision must not be rolled back")

    def test_the_task_stays_in_progress(self):
        from agentkernel.changes import recover_stranded_jobs
        recover_stranded_jobs(self.h.cid, self.h.store)
        self.assertEqual(TaskState.IN_PROGRESS,
                         self.h.store.get(self.h.task.id).state)

    def test_the_work_in_flight_is_not_destroyed(self):
        from agentkernel.changes import recover_stranded_jobs
        recover_stranded_jobs(self.h.cid, self.h.store)
        self.assertEqual(SubtaskState.RUNNING,
                         self.h.store.get_subtask(self.live.id).state)


class TestTheDeliveryGateIgnoresADeadBranch(unittest.TestCase):
    """The gate must not skip the job for ever because of a dead branch."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name, request_status=STATUS_FAILED)

    def tearDown(self):
        self.h.close()
        self._tmp.cleanup()

    def test_the_failed_revision_is_a_dead_branch(self):
        dead = self.h.bus._dead_branch_revisions(
            self.h.task.id, self.h.parent_pieces(), company_id=self.h.cid)
        self.assertEqual({self.h.rev.id: self.h.cr.id}, dead)

    def test_the_dead_branch_is_excluded_from_the_gate(self):
        checked = self.h.gate_pieces()
        self.assertNotIn(self.h.rev.id, [s["id"] for s in checked])
        self.assertFalse(
            any(s.get("state") == SubtaskState.FAILED.value
                for s in checked),
            "a dead branch must not make the gate skip the job")

    def test_the_gate_still_blocks_on_a_genuine_failure(self):
        """A failed piece with NO change request behind it still blocks."""
        self.h.sub.state = SubtaskState.FAILED
        self.h.store.save_subtask(self.h.sub)
        dead = self.h.bus._dead_branch_revisions(
            self.h.task.id, self.h.parent_pieces(), company_id=self.h.cid)
        self.assertNotIn(self.h.sub.id, dead,
                         "a failed piece with no change request behind it "
                         "is not a dead branch")
        checked = self.h.gate_pieces()
        self.assertTrue(
            any(s.get("state") == SubtaskState.FAILED.value
                for s in checked),
            "the job's own failed work must still block the delivery")

    def test_the_gate_still_blocks_on_a_failed_revision_that_is_open(self):
        """A change that is still expected must still block the delivery."""
        cr = self.h.crs.get("cr1")
        cr.status = STATUS_WORKING
        self.h.crs.save(cr)
        dead = self.h.bus._dead_branch_revisions(
            self.h.task.id, self.h.parent_pieces(), company_id=self.h.cid)
        self.assertEqual({}, dead)
        checked = self.h.gate_pieces()
        self.assertTrue(
            any(s.get("state") == SubtaskState.FAILED.value
                for s in checked),
            "a failed revision whose request is still open must block")


class TestTheStallPathRollsBackTheChange(unittest.TestCase):
    """A revision that dies on the STALL path must not fail the JOB."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name, request_status=STATUS_WORKING,
                          revision_state=SubtaskState.RUNNING)

    def tearDown(self):
        self.h.close()
        self._tmp.cleanup()

    def _fail_stalled(self) -> None:
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(
                self.h.bus._fail_stalled_task(self.h.task.id, "Programmer", 3))
        finally:
            loop.close()

    def test_the_job_is_delivered_and_not_failed(self):
        self._fail_stalled()
        self.assertEqual(TaskState.DELIVERED,
                         self.h.store.get(self.h.task.id).state)

    def test_the_delivered_file_is_restored(self):
        self._fail_stalled()
        self.assertEqual(self.h.approved_html,
                         (self.h.folder / "index.html").read_bytes())

    def test_the_request_is_recorded_as_failed(self):
        self._fail_stalled()
        cr = self.h.crs.get("cr1")
        self.assertEqual(STATUS_FAILED, cr.status)
        self.assertIn("no progress", cr.notes)

    def test_the_revision_piece_is_failed(self):
        self._fail_stalled()
        self.assertEqual(SubtaskState.FAILED,
                         self.h.store.get_subtask(self.h.rev.id).state)


class TestTheStallPathStillFailsAnOrdinaryJob(unittest.TestCase):
    """A failed piece that is NOT a change is the job's own business.

    v2.2.259. THE JOB RESUMES IN PLACE, AND THIS TEST SAYS WHY.

    This test used to require the job to FAIL. It was written against
    v2.2.187, whose rule was "a resume that dispatches nothing is not a
    resume": the rescue plan named a piece that had ALREADY PASSED, the
    READY transition was refused ("the piece is passed and may not start
    again"), the plan dispatched nothing, and the job failed instead of
    hanging.

    But the cause was the DEDUPE, not the stall. A plan that asks for
    work to be done AGAIN has to create a NEW piece, and it did not: it
    reused the piece that was over. So the job failed for the wrong
    reason, and "the job failed" is not the same as "the job is done" --
    and the customer asked for a job that is DONE.

    v2.2.180 says what should happen: "the failed pieces get
    replacements that carry the reviewer's notes, and the crew does the
    work it was asked to do". So the rescue dispatches a replacement and
    the job carries on.

    The guarantee that matters is KEPT, and is now its own test: the job
    must never HANG. When the rescue really cannot dispatch anything,
    the job still fails.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name, request_status=STATUS_WORKING,
                          revision_state=SubtaskState.RUNNING)
        # The piece that stalls has NO change request behind it.
        self.h.rev.spec = {"output_path": f"jobs/{self.h.task.id}/index.html"}
        self.h.store.save_subtask(self.h.rev)
        # v2.2.337. THE WORKER NEVER PRODUCED THE FILE.
        #
        # The reader that decides what the job OWES reads the bytes now: a
        # file that is whole on disk and that nobody has rejected is
        # DELIVERED, so the stall path has nothing to replace and the job
        # would fail instead of resuming.
        #
        # That is the right answer for a file that is DELIVERED. This
        # piece is not that case: the worker died before writing anything
        # ("no progress: Programmer never produced the file after 3
        # re-asks"), so the file is NOT on disk, so the job still owes it
        # and the rescue must dispatch a new piece for it.
        try:
            (self.h.folder / "index.html").unlink()
        except FileNotFoundError:
            pass

    def tearDown(self):
        self.h.close()
        self._tmp.cleanup()

    def _fail_stalled(self) -> None:
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(
                self.h.bus._fail_stalled_task(self.h.task.id, "Programmer", 3))
        finally:
            loop.close()

    def test_the_job_resumes_in_place(self):
        """THE FIX. The rescue dispatches the replacement, so the job goes on."""
        self._fail_stalled()
        self.assertEqual(TaskState.IN_PROGRESS,
                         self.h.store.get(self.h.task.id).state)

    def test_a_new_piece_carries_the_work(self):
        """THE FIX. A new attempt, not the piece that was over."""
        before = {s.id for s in self.h.store.all_subtasks(
            parent_id=self.h.task.id)}
        self._fail_stalled()
        after = [s for s in self.h.store.all_subtasks(parent_id=self.h.task.id)
                 if s.id not in before]
        self.assertTrue(after, "no piece was dispatched for the work")
        self.assertIn(after[0].state, (SubtaskState.READY,
                                       SubtaskState.RUNNING),
                      "the replacement did not start")

    def test_a_job_the_rescue_cannot_move_still_fails(self):
        """THE GUARANTEE. The job never HANGS."""
        import agentkernel.agent as agent_module
        original = agent_module._replacement_rescue_plan
        agent_module._replacement_rescue_plan = lambda *a, **k: []
        self.addCleanup(setattr, agent_module, "_replacement_rescue_plan",
                        original)
        self._fail_stalled()
        self.assertEqual(TaskState.FAILED,
                         self.h.store.get(self.h.task.id).state)


class TestRollbackFailedChange(unittest.TestCase):
    """The ONE rollback implementation."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name, request_status=STATUS_WORKING)

    def tearDown(self):
        self.h.close()
        self._tmp.cleanup()

    def test_it_returns_none_for_a_piece_that_is_not_a_change(self):
        """An ordinary failed piece is not a failed CHANGE REQUEST."""
        from agentkernel.changes import rollback_failed_change
        out = rollback_failed_change(self.h.cid, self.h.task.id,
                                     self.h.sub.id, "the page is broken",
                                     tasks=self.h.store)
        self.assertIsNone(out)

    def test_it_returns_the_rollback_for_a_change_request(self):
        from agentkernel.changes import rollback_failed_change
        out = rollback_failed_change(self.h.cid, self.h.task.id,
                                     self.h.rev.id,
                                     "the change did not go through",
                                     tasks=self.h.store)
        self.assertIsNotNone(out)
        self.assertEqual(self.h.task.id, out["task_id"])
        self.assertEqual(self.h.cr.id, out["change_request_id"])
        self.assertEqual(1, out["version"])
        self.assertIn("index.html", out["restored"])

    def test_it_restores_the_delivered_version(self):
        from agentkernel.changes import rollback_failed_change
        rollback_failed_change(self.h.cid, self.h.task.id, self.h.rev.id,
                               "the change did not go through",
                               tasks=self.h.store)
        self.assertEqual(self.h.approved_html,
                         (self.h.folder / "index.html").read_bytes())

    def test_it_returns_the_job_to_delivered(self):
        from agentkernel.changes import rollback_failed_change
        rollback_failed_change(self.h.cid, self.h.task.id, self.h.rev.id,
                               "the change did not go through",
                               tasks=self.h.store)
        self.assertEqual(TaskState.DELIVERED,
                         self.h.store.get(self.h.task.id).state)

    def test_it_records_the_request_as_failed(self):
        from agentkernel.changes import rollback_failed_change
        rollback_failed_change(self.h.cid, self.h.task.id, self.h.rev.id,
                               "the change did not go through",
                               tasks=self.h.store)
        cr = self.h.crs.get("cr1")
        self.assertEqual(STATUS_FAILED, cr.status)
        self.assertIn("did not go through", cr.notes)


if __name__ == "__main__":
    unittest.main()
