"""Regression tests: a finished task has no open subtasks.

v2.2.39. A subtask that was still ``running`` when its task reached a
terminal state used to stay that way forever. The live company had
accumulated 31 of them: work that will never be reviewed, still
claiming a worker's attention, and a task record that contradicts
itself -- one delivered task reported a final subtask that had been
``running`` for hours.

The rules these tests pin down:

* a task that reaches a terminal state closes its open subtasks as
  ``superseded`` -- not ``failed``, because they were not rejected;
* the closure happens on EVERY terminal path (delivered, declined,
  retired, failed), because the invariant is enforced in one place
  rather than at each call site;
* a subtask of a task that is still OPEN is left alone;
* the invariant is self-healing: a store written by an older kernel is
  cleaned up on load, not just on the next save.
"""
import json
import tempfile
import unittest
from pathlib import Path

from agentkernel.task import Subtask, SubtaskState, Task, TaskState
from agentkernel.task_store import TaskStore


def _task(tid: str, state: TaskState) -> Task:
    return Task(id=tid, title=f"job {tid}", spec={}, state=state,
                created_at=0.0, updated_at=0.0, created_by="owner")


class TestTheInvariant(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "tasks.json"

    def _store_with(self, task_state: TaskState, sub_state: SubtaskState) -> TaskStore:
        store = TaskStore(self.path)
        t = _task("t-1", task_state)
        store.save(t)
        s = Subtask.new("t-1", "Copywriter", "the work", {}, final=True)
        s.state = sub_state
        store._subtasks[s.id] = s
        store._save_subtasks()
        return store

    def test_a_delivered_task_closes_its_open_subtasks(self) -> None:
        store = self._store_with(TaskState.IN_PROGRESS, SubtaskState.RUNNING)
        t = store.get("t-1")
        t.transition(TaskState.DELIVERED, by="CEO", note="shipped")
        store.save(t)
        subs = store.all_subtasks("t-1")
        self.assertEqual(len(subs), 1)
        self.assertEqual(subs[0].state, SubtaskState.SUPERSEDED)

    def test_a_retired_task_closes_its_open_subtasks(self) -> None:
        store = self._store_with(TaskState.IN_PROGRESS, SubtaskState.IN_QC)
        store.retire("t-1")
        self.assertEqual(store.all_subtasks("t-1")[0].state,
                         SubtaskState.SUPERSEDED)

    def test_a_declined_task_closes_its_open_subtasks(self) -> None:
        store = self._store_with(TaskState.QUOTED, SubtaskState.READY)
        t = store.get("t-1")
        t.transition(TaskState.DECLINED, by="kernel", note="no")
        store.save(t)
        self.assertEqual(store.all_subtasks("t-1")[0].state,
                         SubtaskState.SUPERSEDED)

    def test_an_open_task_leaves_its_subtasks_alone(self) -> None:
        store = self._store_with(TaskState.IN_PROGRESS, SubtaskState.RUNNING)
        t = store.get("t-1")
        t.transition(TaskState.QC_REVIEW, by="Copywriter", note="draft")
        store.save(t)
        self.assertEqual(store.all_subtasks("t-1")[0].state,
                         SubtaskState.RUNNING)

    def test_a_passed_subtask_is_not_disturbed(self) -> None:
        store = self._store_with(TaskState.IN_PROGRESS, SubtaskState.PASSED)
        t = store.get("t-1")
        t.transition(TaskState.DELIVERED, by="CEO", note="shipped")
        store.save(t)
        sub = store.all_subtasks("t-1")[0]
        self.assertEqual(sub.state, SubtaskState.PASSED)
        self.assertEqual(sub.last_verdict if hasattr(sub, "last_verdict") else "", "")

    def test_the_closure_is_persisted(self) -> None:
        store = self._store_with(TaskState.IN_PROGRESS, SubtaskState.RUNNING)
        t = store.get("t-1")
        t.transition(TaskState.DELIVERED, by="CEO", note="shipped")
        store.save(t)
        on_disk = json.loads(
            (Path(self.tmp.name) / "subtasks.json").read_text(encoding="utf-8"))
        self.assertEqual(on_disk["subtasks"][0]["state"], "superseded")

    def test_the_closure_explains_itself(self) -> None:
        store = self._store_with(TaskState.IN_PROGRESS, SubtaskState.RUNNING)
        t = store.get("t-1")
        t.transition(TaskState.DELIVERED, by="CEO", note="shipped")
        store.save(t)
        sub = store.all_subtasks("t-1")[0]
        self.assertTrue(sub.history)
        self.assertIn("will not be reviewed", sub.history[-1]["note"])


class TestTheStoreCleansUpOnLoad(unittest.TestCase):
    """A store written by an older kernel is reconciled on load."""

    def test_a_leaked_subtask_is_closed_when_the_store_is_loaded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tasks.json"
            t = _task("t-1", TaskState.DELIVERED)
            path.write_text(json.dumps({"tasks": [{
                "id": t.id, "title": t.title, "spec": {}, "state": "delivered",
                "created_at": 0.0, "updated_at": 0.0, "created_by": "owner",
            }]}), encoding="utf-8")
            s = Subtask.new("t-1", "Copywriter", "the work", {}, final=True)
            s.state = SubtaskState.RUNNING
            (Path(tmp) / "subtasks.json").write_text(
                json.dumps({"subtasks": [s.to_dict()]}), encoding="utf-8")

            store = TaskStore(path)
            self.assertEqual(store.all_subtasks("t-1")[0].state,
                             SubtaskState.SUPERSEDED)


if __name__ == "__main__":
    unittest.main()
