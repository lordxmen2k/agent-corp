"""Regression tests: a deadline must not kill a job that is nearly done (v2.2.16).

Live failure on the six-job verification run, 2026-10-21.

Task 1ebf26ea (the FlowSync landing page) ran the whole chain: the
Copywright wrote the file, the QC reviewed it, the CEO sent it to the
OWNER ("Delivered: the FlowSync landing page is written and QC-passed").
Then the deadline watchdog declined it:

    qc_review -> declined  by=deadline-watchdog
                note=deadline reached at 1792546804 (now=1792547197)

The default deadline was 1800s (30 min). A real job runs CEO -> Sales
+ CFO -> COO -> worker -> QC -> CEO, and with several jobs queued each
model call is 40-110s, so 30 minutes was routinely not enough -- the
job spent it queued behind other jobs' QC reviews.

The task ended "declined" with a finished, QC-passed deliverable on
disk. Two fixes:

* The default deadline is 14400s (4 h), not 1800s.
* A task that has progress is never declined: it is in a late phase,
  or one of its subtasks has a deliverable on record, or a subtask has
  passed QC. The deadline only applies to a job that never got going.
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import task_flow  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


class TestHasProgress(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = TaskStore(Path(self.tmp.name) / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_a_fresh_task_has_no_progress(self) -> None:
        self.assertFalse(task_flow.has_progress(self.store, self.task.id))

    def test_a_qc_review_task_has_progress(self) -> None:
        self.task.transition(TaskState.QC_REVIEW, by="kernel")
        self.store.save(self.task)
        self.assertTrue(task_flow.has_progress(self.store, self.task.id))

    def test_a_ceo_review_task_has_progress(self) -> None:
        self.task.transition(TaskState.CEO_REVIEW, by="kernel")
        self.store.save(self.task)
        self.assertTrue(task_flow.has_progress(self.store, self.task.id))

    def test_a_subtask_with_a_deliverable_has_progress(self) -> None:
        sub = Subtask.new(parent_id=self.task.id, assigned_to="Copywriter",
                          title="copy", spec={}, final=True)
        sub.deliverable_path = "jobs/T/copy.md"
        self.store.save_subtask(sub)
        self.assertTrue(task_flow.has_progress(self.store, self.task.id))

    def test_a_passed_subtask_has_progress(self) -> None:
        sub = Subtask.new(parent_id=self.task.id, assigned_to="Copywriter",
                          title="copy", spec={}, final=True)
        sub.transition(SubtaskState.PASSED, by="QC")
        self.store.save_subtask(sub)
        self.assertTrue(task_flow.has_progress(self.store, self.task.id))

    def test_a_running_subtask_without_a_file_has_no_progress(self) -> None:
        sub = Subtask.new(parent_id=self.task.id, assigned_to="Copywriter",
                          title="copy", spec={}, final=True)
        sub.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(sub)
        self.assertFalse(task_flow.has_progress(self.store, self.task.id))

    def test_an_unknown_task_has_no_progress(self) -> None:
        self.assertFalse(task_flow.has_progress(self.store, "nope"))


class TestDefaultDeadline(unittest.TestCase):
    def test_the_default_deadline_is_generous(self) -> None:
        """The company image must not default to 30 minutes."""
        src = (Path(__file__).resolve().parents[2]
               / "company-image" / "app" / "main.py").read_text(encoding="utf-8")
        self.assertIn("else 14400", src)
        self.assertNotIn("else 1800", src)


if __name__ == "__main__":
    unittest.main()
