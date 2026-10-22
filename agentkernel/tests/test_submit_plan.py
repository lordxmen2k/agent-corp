"""Tests for v3 submit_plan and create_subtask idempotency."""
import asyncio
import json
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from agentkernel.bus import MessageBus
from agentkernel.message import Message, MessageKind
from agentkernel.tools import _submit_plan, _create_subtask, ToolContext
from agentkernel.task_store import TaskStore
from agentkernel.task import Task, TaskState


def make_ctx(bus, tasks):
    return ToolContext(
        role="COO",
        company_id="c1",
        bus=bus,
        tasks=tasks,
        state={},
        meter=None,
    )


class TestSubmitPlan(unittest.TestCase):
    _counter = 0

    def setUp(self):
        # Clean any prior shared files that the old test version left
        for f in [
            "/tmp/agent-corp-test-plan-tasks.json",
            "/tmp/agent-corp-test-cs-tasks.json",
        ]:
            p = Path(f)
            if p.exists():
                p.unlink()
        TestSubmitPlan._counter += 1
        i = TestSubmitPlan._counter
        # Use a unique parent dir per test so subtasks.json is isolated
        td = Path(f"/tmp/agent-corp-test-plan-{i}")
        if td.exists():
            import shutil
            shutil.rmtree(td)
        td.mkdir(exist_ok=True)
        self.bus = MessageBus(td / "messages.jsonl")
        self.tasks = TaskStore(td / "tasks.json")
        # Subtasks live in td/subtasks.json automatically
        self.task = Task.new(
            title="t", spec={"brief": "b"}, created_by="OWNER",
        )
        self.task.id = "task-1"
        self.tasks._cache[self.task.id] = self.task
        self.tasks.save(self.task)
        self.ctx = make_ctx(self.bus, self.tasks)

    def _run(self, fn):
        return asyncio.run(fn(self.ctx))

    def test_submit_plan_creates_atomic(self):
        """submit_plan creates all subtasks in one call and locks the plan."""
        result = self._run(lambda ctx: _submit_plan.fn({
            "task_id": "task-1",
            "subtasks": [
                {"title": "Draft A", "spec": {"x": 1}, "assigned_to": "Copywriter"},
                {"title": "Draft B", "spec": {"x": 2}, "assigned_to": "Designer"},
                {"title": "Final", "spec": {"x": 3}, "assigned_to": "Integrator",
                 "depends_on_titles": ["Draft A", "Draft B"], "final": True},
            ],
        }, ctx))
        self.assertTrue(result["submitted"])
        self.assertEqual(result["subtask_count"], 3)
        self.assertEqual(len(result["subtask_ids"]), 3)
        self.assertEqual(len(result["dispatched"]), 2)  # A and B are no-dep
        self.assertEqual(len(result["deferred"]), 1)   # Final waits on A,B
        self.assertTrue(self.bus.is_plan_locked("task-1"))
        plan = self.bus.get_existing_plan("task-1")
        self.assertEqual(len(plan), 3)

    def test_submit_plan_idempotent(self):
        """Second submit_plan returns the existing plan without creating."""
        first = self._run(lambda ctx: _submit_plan.fn({
            "task_id": "task-1",
            "subtasks": [
                {"title": "A", "spec": {"x": 1}, "assigned_to": "Copywriter"},
            ],
        }, ctx))
        self.assertTrue(first["submitted"])

        second = self._run(lambda ctx: _submit_plan.fn({
            "task_id": "task-1",
            "subtasks": [
                {"title": "B", "spec": {"x": 2}, "assigned_to": "Copywriter"},
                {"title": "C", "spec": {"x": 3}, "assigned_to": "Copywriter"},
            ],
        }, ctx))
        self.assertTrue(second["already_submitted"])
        # No new subtasks created
        self.assertEqual(len(self.tasks.all_subtasks(parent_id="task-1")), 1)
        self.assertEqual(second["subtask_ids"], first["subtask_ids"])

    def test_submit_plan_rejects_duplicate_titles(self):
        """Same title (case-insensitive) twice in one plan is rejected."""
        result = self._run(lambda ctx: _submit_plan.fn({
            "task_id": "task-1",
            "subtasks": [
                {"title": "Write Subjects", "spec": {"x": 1}, "assigned_to": "Copywriter"},
                {"title": "write subjects", "spec": {"x": 2}, "assigned_to": "Copywriter"},
            ],
        }, ctx))
        self.assertIn("error", result)
        self.assertIn("duplicate", result["error"])

    def test_submit_plan_rejects_unknown_dep(self):
        """depends_on_titles references a title not in the plan.

        v2.2.56: the plan is now ROLLED BACK rather than half-created.
        The old behaviour failed one subtask and left the others
        created and never dispatched, which stranded the job.
        """
        result = self._run(lambda ctx: _submit_plan.fn({
            "task_id": "task-1",
            "subtasks": [
                {"title": "Final", "spec": {"x": 1}, "assigned_to": "Copywriter",
                 "depends_on_titles": ["NotInPlan"], "final": True},
            ],
        }, ctx))
        self.assertIn("error", result)
        self.assertIn("does not match any piece", result["error"])
        # Nothing is left behind: no subtask is left running, and none
        # was marked failed -- a failed piece is what strands the job.
        from agentkernel.task import SubtaskState
        for sub in self.tasks.all_subtasks(parent_id="task-1"):
            self.assertNotEqual(sub.state, SubtaskState.FAILED)
            self.assertEqual(sub.state, SubtaskState.SUPERSEDED)

    def test_submit_plan_requires_non_empty(self):
        result = self._run(lambda ctx: _submit_plan.fn({
            "task_id": "task-1", "subtasks": [],
        }, ctx))
        self.assertIn("error", result)


class TestCreateSubtaskIdempotent(unittest.TestCase):
    _counter = 0

    def setUp(self):
        for f in [
            "/tmp/agent-corp-test-plan-tasks.json",
            "/tmp/agent-corp-test-cs-tasks.json",
        ]:
            p = Path(f)
            if p.exists():
                p.unlink()
        TestCreateSubtaskIdempotent._counter += 1
        i = TestCreateSubtaskIdempotent._counter
        td = Path(f"/tmp/agent-corp-test-cs-{i}")
        if td.exists():
            import shutil
            shutil.rmtree(td)
        td.mkdir(exist_ok=True)
        self.bus = MessageBus(td / "messages.jsonl")
        self.tasks = TaskStore(td / "tasks.json")
        self.task = Task.new(title="t", spec={"brief": "b"}, created_by="OWNER")
        self.task.id = "task-1"
        self.tasks._cache[self.task.id] = self.task
        self.tasks.save(self.task)
        self.ctx = make_ctx(self.bus, self.tasks)

    def _run(self, fn):
        return asyncio.run(fn(self.ctx))

    def test_create_subtask_idempotent_same_title(self):
        """A second create_subtask with the same (parent, role, title)
        returns the existing id without creating a duplicate."""
        first = self._run(lambda ctx: _create_subtask.fn({
            "parent_id": "task-1",
            "title": "Write Subjects",
            "spec": {"x": 1},
            "assigned_to": "Copywriter",
        }, ctx))
        self.assertNotIn("already_exists", first)

        second = self._run(lambda ctx: _create_subtask.fn({
            "parent_id": "task-1",
            "title": "Write Subjects",
            "spec": {"x": 999},
            "assigned_to": "Copywriter",
        }, ctx))
        self.assertTrue(second.get("already_exists"))
        self.assertEqual(second["subtask_id"], first["subtask_id"])
        # No duplicate
        self.assertEqual(len(self.tasks.all_subtasks(parent_id="task-1")), 1)

    def test_create_subtask_idempotent_case_insensitive(self):
        first = self._run(lambda ctx: _create_subtask.fn({
            "parent_id": "task-1",
            "title": "Write Subjects",
            "spec": {"x": 1},
            "assigned_to": "Copywriter",
        }, ctx))
        second = self._run(lambda ctx: _create_subtask.fn({
            "parent_id": "task-1",
            "title": "write subjects",
            "spec": {"x": 2},
            "assigned_to": "Copywriter",
        }, ctx))
        self.assertTrue(second.get("already_exists"))
        self.assertEqual(second["subtask_id"], first["subtask_id"])

    def test_create_subtask_different_role_not_idempotent(self):
        """Same title but different role = different subtask."""
        first = self._run(lambda ctx: _create_subtask.fn({
            "parent_id": "task-1",
            "title": "Build site",
            "spec": {"x": 1},
            "assigned_to": "Designer",
        }, ctx))
        second = self._run(lambda ctx: _create_subtask.fn({
            "parent_id": "task-1",
            "title": "Build site",
            "spec": {"x": 2},
            "assigned_to": "Copywriter",
        }, ctx))
        self.assertNotIn("already_exists", first)
        self.assertNotIn("already_exists", second)
        self.assertEqual(len(self.tasks.all_subtasks(parent_id="task-1")), 2)

    def test_create_subtask_idempotent_keyword_overlap(self):
        """Same intent, different wording — keyword overlap >= 50%
        should still dedupe. This catches the 'model rewrote the same
        plan with slight wording changes' failure mode."""
        first = self._run(lambda ctx: _create_subtask.fn({
            "parent_id": "task-1",
            "title": "Write 3 SaaS free trial email subject lines",
            "spec": {"x": 1},
            "assigned_to": "Copywriter",
        }, ctx))
        self.assertNotIn("already_exists", first)
        # Model rewords: adds hyphen, slight reordering
        second = self._run(lambda ctx: _create_subtask.fn({
            "parent_id": "task-1",
            "title": "Write 3 SaaS free-trial subject lines (email)",
            "spec": {"x": 2},
            "assigned_to": "Copywriter",
        }, ctx))
        self.assertTrue(second.get("already_exists"),
                        f"Expected dedupe, got: {second}")
        self.assertEqual(second["subtask_id"], first["subtask_id"])
        # No duplicate
        self.assertEqual(len(self.tasks.all_subtasks(parent_id="task-1")), 1)

    def test_create_subtask_not_idempotent_different_topic(self):
        """Truly different titles should NOT dedupe."""
        first = self._run(lambda ctx: _create_subtask.fn({
            "parent_id": "task-1",
            "title": "Write 3 email subject lines",
            "spec": {"x": 1},
            "assigned_to": "Copywriter",
        }, ctx))
        second = self._run(lambda ctx: _create_subtask.fn({
            "parent_id": "task-1",
            "title": "Design landing page mockup",
            "spec": {"x": 2},
            "assigned_to": "Copywriter",
        }, ctx))
        self.assertNotIn("already_exists", first)
        self.assertNotIn("already_exists", second)
        self.assertEqual(len(self.tasks.all_subtasks(parent_id="task-1")), 2)


if __name__ == "__main__":
    unittest.main()
