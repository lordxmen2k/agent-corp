"""Regression tests: a job can be checkpointed, and rewound to one.

v2.2.133. The kernel checkpoints a job so a CRASHED run resumes
(``task_store``).  It could not go BACKWARDS: there was no way to put a
job back the way it looked before the QC verdict, and run it again with
a different brief.

The rules these tests pin down:

* a checkpoint CAPTURES the job -- its task record, its subtasks, the
  agents' kernel state and their histories -- and survives a restart of
  the store (reopen it and read it back);
* a rewind restores an EARLIER state;
* the present state is KEPT: a rewind writes a checkpoint of its own
  first, so the operator can go back;
* a rewind with DIFFERENT input changes what is re-run;
* a rewind goes BACKWARDS only -- a checkpoint that is newer than the
  job's current state is refused;
* a job that is still in the LIVE QUEUE is not rewound;
* the restore is ATOMIC -- a crash in the middle leaves the job whole,
  and the pending swap is finished on the next load.
"""
import json
import tempfile
import unittest
from pathlib import Path

from agentkernel import rewind
from agentkernel.task import Subtask, SubtaskState, Task, TaskState
from agentkernel.task_store import TaskStore


class _FakeAgent:
    """Stand-in for a live agent: the kernel state and the history."""

    def __init__(self, role: str, history=None):
        self.role = role
        self.state = {"last_note": ""}
        self.history = list(history or [])
        self._task_state = {}
        self.current_task_id = None
        self.current_subtask_id = None
        self.last_action = ""
        self.last_active_at = 0.0


def _task(tid: str = "t-1") -> Task:
    return Task(id=tid, title=f"job {tid}",
                spec={"brief": "the original brief", "output_path": "out.md"},
                state=TaskState.IN_PROGRESS,
                created_at=1000.0, updated_at=1000.0, created_by="owner")


class TestACheckpoint(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.tasks = TaskStore(self.root / "tasks.json")
        self.task = _task()
        self.tasks.save(self.task)
        self.sub = Subtask.new(self.task.id, "Copywriter", "the work",
                               {"brief": "write it"}, final=True)
        self.sub.state = SubtaskState.RUNNING
        self.tasks.save_subtask(self.sub)
        self.agents = {
            "CEO": _FakeAgent("CEO", [{"role": "user", "content": "hi"}]),
            "QC": _FakeAgent("QC", []),
        }
        self.store = rewind.CheckpointStore(self.root / "checkpoints")

    def _take(self, label: str = "qc_verdict"):
        return rewind.take_checkpoint(
            self.tasks, self.task.id, label=label, reason="QC ruled",
            agents=self.agents, store=self.store)

    def test_a_checkpoint_captures_the_job(self) -> None:
        cp = self._take()
        self.assertEqual(cp.task_id, self.task.id)
        self.assertEqual(cp.label, "qc_verdict")
        self.assertEqual(cp.task["state"], "in_progress")
        self.assertEqual(cp.task["spec"]["brief"], "the original brief")
        self.assertEqual(len(cp.subtasks), 1)
        self.assertEqual(cp.subtasks[0]["parent_id"], self.task.id)
        self.assertIn("CEO", cp.agents)
        self.assertEqual(cp.agents["CEO"]["history"],
                         [{"role": "user", "content": "hi"}])
        self.assertGreater(cp.seq, 0)
        self.assertGreater(cp.created_at, 0)

    def test_a_checkpoint_survives_a_restart(self) -> None:
        cp = self._take()
        # A brand new store over the same disk: this is what a restart
        # of the kernel sees.
        reopened = rewind.CheckpointStore(self.root / "checkpoints")
        again = reopened.get(self.task.id, cp.id)
        self.assertIsNotNone(again)
        self.assertEqual(again.task["id"], self.task.id)
        self.assertEqual(again.task["spec"]["brief"], "the original brief")
        self.assertEqual(again.agents["CEO"]["history"],
                         [{"role": "user", "content": "hi"}])
        self.assertEqual(len(again.subtasks), 1)

    def test_the_sequence_number_is_monotonic(self) -> None:
        first = self._take("qc_verdict")
        second = self._take("shipped")
        self.assertGreater(second.seq, first.seq)
        ids = [c.id for c in self.store.list(self.task.id)]
        self.assertEqual(ids, sorted(ids))
        self.assertEqual(len(ids), 2)


class TestARewind(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.tasks = TaskStore(self.root / "tasks.json")
        self.task = _task()
        self.tasks.save(self.task)
        self.sub = Subtask.new(self.task.id, "Copywriter", "the work",
                               {"brief": "write it"}, final=True)
        self.sub.state = SubtaskState.RUNNING
        self.tasks.save_subtask(self.sub)
        self.agents = {"CEO": _FakeAgent("CEO", [{"role": "user",
                                                  "content": "hi"}])}
        self.store = rewind.CheckpointStore(self.root / "checkpoints")

        # The checkpoint: the job at QC review.
        t = self.tasks.get(self.task.id)
        t.transition(TaskState.QC_REVIEW, by="Copywriter", note="draft")
        self.tasks.save(t)
        self.cp = rewind.take_checkpoint(
            self.tasks, self.task.id, label="qc_verdict", reason="QC ruled",
            agents=self.agents, store=self.store)

        # And then the job moved on and shipped.
        t = self.tasks.get(self.task.id)
        t.transition(TaskState.DELIVERED, by="CEO", note="shipped")
        self.tasks.save(t)

    def test_a_rewind_restores_an_earlier_state(self) -> None:
        result = rewind.rewind_job(self.store, self.tasks, self.task.id,
                                   self.cp.id)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.tasks.get(self.task.id).state,
                         TaskState.QC_REVIEW)
        # and the state is on disk, not only in memory
        on_disk = json.loads(
            (self.root / "tasks.json").read_text(encoding="utf-8"))
        record = [r for r in on_disk["tasks"] if r["id"] == self.task.id][0]
        self.assertEqual(record["state"], "qc_review")

    def test_a_rewind_restores_the_subtasks(self) -> None:
        # Shipping closed the subtask as superseded; the rewind puts it
        # back the way the checkpoint held it.
        self.assertEqual(self.tasks.all_subtasks(self.task.id)[0].state,
                         SubtaskState.SUPERSEDED)
        rewind.rewind_job(self.store, self.tasks, self.task.id, self.cp.id)
        self.assertEqual(self.tasks.all_subtasks(self.task.id)[0].state,
                         SubtaskState.RUNNING)

    def test_a_rewind_restores_the_agent_state(self) -> None:
        rewind.rewind_job(self.store, self.tasks, self.task.id, self.cp.id)
        restored = json.loads(
            (self.root / "agents" / "CEO.json").read_text(encoding="utf-8"))
        self.assertEqual(restored["role"], "CEO")
        self.assertEqual(restored["history"],
                         [{"role": "user", "content": "hi"}])

    def test_a_rewind_keeps_the_present_state(self) -> None:
        result = rewind.rewind_job(self.store, self.tasks, self.task.id,
                                   self.cp.id)
        self.assertTrue(result.ok, result.message)
        self.assertTrue(result.pre_rewind_checkpoint)
        pre = self.store.get(self.task.id, result.pre_rewind_checkpoint)
        self.assertIsNotNone(pre)
        self.assertEqual(pre.label, "pre_rewind")
        # The state that was there BEFORE the rewind is in it.
        self.assertEqual(pre.task["state"], "delivered")
        # So the operator can go back.
        back = rewind.rewind_job(self.store, self.tasks, self.task.id,
                                 result.pre_rewind_checkpoint)
        self.assertTrue(back.ok, back.message)
        self.assertEqual(self.tasks.get(self.task.id).state,
                         TaskState.DELIVERED)

    def test_a_rewind_with_different_input_changes_what_is_rerun(self) -> None:
        seen = {}

        def runner(task, spec):
            seen["title"] = task.title
            seen["spec"] = spec
            return "re-ran"

        result = rewind.rewind_job(self.store, self.tasks, self.task.id,
                                   self.cp.id, new_input="a new brief",
                                   runner=runner)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(seen["spec"]["brief"], "a new brief")
        self.assertEqual(seen["title"], self.task.title)
        self.assertEqual(result.rerun, "re-ran")
        # The restored job carries the new input too.
        self.assertEqual(self.tasks.get(self.task.id).spec["brief"],
                         "a new brief")
        # and the OLD brief is still in the checkpoint.
        self.assertEqual(self.cp.task["spec"]["brief"], "the original brief")

    def test_a_rewind_with_a_changed_spec_changes_what_is_rerun(self) -> None:
        result = rewind.rewind_job(self.store, self.tasks, self.task.id,
                                   self.cp.id,
                                   new_input={"brief": "a changed brief",
                                              "output_path": "other.md"})
        self.assertTrue(result.ok, result.message)
        spec = self.tasks.get(self.task.id).spec
        self.assertEqual(spec["brief"], "a changed brief")
        self.assertEqual(spec["output_path"], "other.md")

    def test_a_rewind_refuses_a_checkpoint_newer_than_the_job(self) -> None:
        # A checkpoint of the DELIVERED job, while the job is back at
        # QC review: that is a replay, not a rewind.
        later = rewind.take_checkpoint(self.tasks, self.task.id,
                                       label="shipped", agents=self.agents,
                                       store=self.store)
        self.tasks.get(self.task.id).transition(TaskState.QC_REVIEW,
                                                by="operator", force=True)
        self.tasks.save(self.tasks.get(self.task.id))
        result = rewind.rewind_job(self.store, self.tasks, self.task.id,
                                   later.id)
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "not_a_rewind")

    def test_a_live_job_is_not_rewound(self) -> None:
        result = rewind.rewind_job(self.store, self.tasks, self.task.id,
                                   self.cp.id, live=True)
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "job_is_live")
        # The job was NOT touched.
        self.assertEqual(self.tasks.get(self.task.id).state,
                         TaskState.DELIVERED)

    def test_a_rewind_of_an_unknown_checkpoint_is_refused(self) -> None:
        result = rewind.rewind_job(self.store, self.tasks, self.task.id,
                                   "cp-999999")
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "unknown_checkpoint")

    def test_a_rewind_explains_itself_in_the_history(self) -> None:
        rewind.rewind_job(self.store, self.tasks, self.task.id, self.cp.id)
        history = self.tasks.get(self.task.id).history
        self.assertTrue(history)
        self.assertIn("rewound to checkpoint", history[-1]["note"])
        self.assertEqual(history[-1]["from"], "delivered")
        self.assertEqual(history[-1]["to"], "qc_review")


class TestTheRestoreIsAtomic(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.tasks = TaskStore(self.root / "tasks.json")
        self.task = _task()
        self.tasks.save(self.task)
        self.store = rewind.CheckpointStore(self.root / "checkpoints")

    def test_a_crash_in_the_middle_of_a_restore_is_finished_on_load(self) -> None:
        # What a crash looks like: the journal is on disk, one file is
        # already swapped in and one is still staged.
        target = self.root / "tasks.json"
        stage = target.with_name(target.name + rewind.STAGE_SUFFIX)
        stage.write_bytes(b'{"tasks": []}')
        journal = self.store.journal_path
        journal.write_text(json.dumps(
            {"files": [[str(stage), str(target)]]}), encoding="utf-8")

        # The next load finishes the swap.
        reopened = rewind.CheckpointStore(self.root / "checkpoints")
        self.assertFalse(journal.exists())
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")),
                         {"tasks": []})

    def test_a_restore_leaves_a_whole_job_on_disk(self) -> None:
        cp = rewind.take_checkpoint(self.tasks, self.task.id,
                                    label="qc_verdict", store=self.store)
        self.tasks.get(self.task.id).transition(TaskState.DELIVERED,
                                                by="CEO", force=True)
        self.tasks.save(self.tasks.get(self.task.id))
        rewind.rewind_job(self.store, self.tasks, self.task.id, cp.id)
        on_disk = json.loads(
            (self.root / "tasks.json").read_text(encoding="utf-8"))
        self.assertIn("tasks", on_disk)
        self.assertEqual(len(on_disk["tasks"]), 1)
        self.assertEqual(on_disk["tasks"][0]["state"], "in_progress")
        # No staging file was left behind.
        self.assertEqual(list(self.root.glob("*.rewind-stage")), [])


class TestTheRestoreSurvivesTheRuntime(unittest.TestCase):
    """The runtime must not silently undo a restore.

    The restore is written straight to disk (that is what makes it
    atomic).  The runtime holds the job in memory and writes the WHOLE
    file on every save -- so a runtime that still had the old state
    would put it back and the rewind would be gone, with nothing to
    show for it.
    """

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.tasks = TaskStore(self.root / "tasks.json")
        self.task = _task()
        self.tasks.save(self.task)

    def test_a_save_does_not_overwrite_another_writers_work(self) -> None:
        # The control plane rewinds the job with its OWN store: the
        # restored state is written straight to disk.
        cp = rewind.take_checkpoint(self.tasks, self.task.id,
                                    label="qc_verdict",
                                    store=rewind.CheckpointStore(
                                        self.root / "checkpoints"))
        t = self.tasks.get(self.task.id)
        t.transition(TaskState.DELIVERED, by="CEO", force=True)
        self.tasks.save(t)
        control_plane = TaskStore(self.root / "tasks.json")
        result = rewind.rewind_job(
            rewind.CheckpointStore(self.root / "checkpoints"), control_plane,
            self.task.id, cp.id)
        self.assertTrue(result.ok, result.message)

        # The runtime -- which still holds the OLD state in memory --
        # saves another job.  It writes the WHOLE file.  The restore
        # must survive that.
        self.tasks.save(_task("t-2"))

        on_disk = json.loads(
            (self.root / "tasks.json").read_text(encoding="utf-8"))
        states = {r["id"]: r["state"] for r in on_disk["tasks"]}
        self.assertEqual(states["t-1"], "in_progress")
        self.assertIn("t-2", states)


if __name__ == "__main__":
    unittest.main()
