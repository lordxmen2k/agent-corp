"""v2.2.21: a revision must actually be plannable.

Live symptom: task ``5f811c3b`` (MiraTent translation) had its QC rule
NINE times on one unchanged file -- fail, passed, fail, fail ... The
revision loop could not run at all:

* the plan lock was never released after a QC fail, so the COO's
  revision ``submit_plan`` always came back "already_submitted" and no
  replacement subtask was ever created;
* even if it had got through, the create-subtask dedupe would have
  found the old failed subtask (same role, same title) and reused it,
  so the revision would have silently done nothing.

A QC that is asked again about the same bytes can only give the same
answer, so the job looped. The fix makes the revision a real,
distinct subtask and supersedes the original.
"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


class _StubState:
    def __init__(self) -> None:
        self.calls: list = []


class TestRevisionIsPlannable(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("job", spec={"brief": "translate the manual"},
                             created_by="test")
        self.store.save(self.task)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.ctx = ToolContext(
            role="COO", company_id="c1", bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=None,
        )

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    def _plan(self, subtasks: list[dict]) -> dict:
        from agentkernel.tools import _submit_plan
        return asyncio.new_event_loop().run_until_complete(
            _submit_plan.fn({"task_id": self.task.id, "subtasks": subtasks},
                            self.ctx)
        )

    def _first_plan(self) -> dict:
        return self._plan([{
            "title": "Translate the manual excerpt",
            "assigned_to": "Copywriter",
            "depends_on": [],
            "final": True,
            "spec": {
                "brief": "translate the manual excerpt",
                "assignment": "Translate the manual excerpt to Spanish.",
                "output_path": f"jobs/{self.task.id}/miratent-translation.md",
                "revision_of": None,
                "qc_feedback": None,
            },
        }])

    def test_the_first_plan_locks(self) -> None:
        out = self._first_plan()
        self.assertFalse(out.get("already_submitted"))
        self.assertTrue(self.bus.is_plan_locked(self.task.id))

    def test_a_second_identical_plan_is_refused(self) -> None:
        self._first_plan()
        out = self._first_plan()
        self.assertTrue(out.get("already_submitted"))

    def test_a_revision_plan_is_allowed_despite_the_lock(self) -> None:
        first = self._first_plan()
        old_id = first["subtask_ids"][0]

        # QC fails the subtask.
        old = self.store.get_subtask(old_id)
        old.transition(SubtaskState.FAILED, by="QC", note="the term is wrong")
        old.last_verdict = "fail"
        old.last_notes = "the term is wrong"
        self.store.save_subtask(old)

        out = self._plan([{
            "title": "Translate the manual excerpt",
            "assigned_to": "Copywriter",
            "depends_on": [],
            "final": True,
            "spec": {
                "brief": "translate the manual excerpt",
                "assignment": "Translate the manual excerpt to Spanish.",
                "output_path": f"jobs/{self.task.id}/miratent-translation.md",
                "revision_of": old_id,
                "qc_feedback": "the term is wrong",
            },
        }])
        self.assertFalse(out.get("already_submitted"),
                         "a revision must not be refused by the plan lock")
        self.assertNotIn(old_id, out["subtask_ids"],
                         "the revision must be a NEW subtask, not the old one")

    def test_the_revision_supersedes_the_old_subtask(self) -> None:
        first = self._first_plan()
        old_id = first["subtask_ids"][0]
        old = self.store.get_subtask(old_id)
        old.transition(SubtaskState.FAILED, by="QC", note="the term is wrong")
        old.last_verdict = "fail"
        self.store.save_subtask(old)

        out = self._plan([{
            "title": "Translate the manual excerpt",
            "assigned_to": "Copywriter",
            "depends_on": [],
            "final": True,
            "spec": {
                "brief": "b", "assignment": "a",
                "output_path": f"jobs/{self.task.id}/miratent-translation.md",
                "revision_of": old_id,
                "qc_feedback": "the term is wrong",
            },
        }])
        new_id = out["subtask_ids"][0]
        self.assertEqual(self.store.get_subtask(old_id).state,
                         SubtaskState.SUPERSEDED)
        new_sub = self.store.get_subtask(new_id)
        self.assertEqual(new_sub.supersedes, old_id)
        self.assertEqual(new_sub.spec.get("qc_feedback"), "the term is wrong")

    def test_the_revision_carries_the_qc_feedback_to_the_worker(self) -> None:
        """The worker must SEE why its deliverable was rejected."""
        first = self._first_plan()
        old_id = first["subtask_ids"][0]
        old = self.store.get_subtask(old_id)
        old.transition(SubtaskState.FAILED, by="QC", note="the term is wrong")
        old.last_verdict = "fail"
        self.store.save_subtask(old)

        out = self._plan([{
            "title": "Translate the manual excerpt",
            "assigned_to": "Copywriter",
            "depends_on": [],
            "final": True,
            "spec": {
                "brief": "b", "assignment": "a",
                "output_path": f"jobs/{self.task.id}/miratent-translation.md",
                "revision_of": old_id,
                "qc_feedback": "the term is wrong",
            },
        }])
        new_sub = self.store.get_subtask(out["subtask_ids"][0])
        self.assertTrue(new_sub.spec.get("qc_feedback"))
        self.assertEqual(new_sub.spec.get("revision_of"), old_id)

    def test_a_revision_is_inferred_when_the_model_forgets_revision_of(self) -> None:
        """v2.2.24: the kernel must not depend on the model remembering
        a field.

        Live symptom: task e0674fb2 (Tico logo). The COO planned a
        revision but left spec.revision_of empty, so the plan lock
        refused the plan, no replacement subtask was created, and the
        job sat in qc_review with a failed subtask.

        The signal is the output_path: a replacement subtask must
        target the same file as the subtask it replaces.
        """
        first = self._first_plan()
        old_id = first["subtask_ids"][0]
        old = self.store.get_subtask(old_id)
        old.transition(SubtaskState.FAILED, by="QC", note="fix the licence")
        old.last_verdict = "fail"
        old.last_notes = "fix the licence"
        self.store.save_subtask(old)

        out = self._plan([{
            "title": "Translate the manual excerpt",
            "assigned_to": "Copywriter",
            "depends_on": [],
            "final": True,
            "spec": {
                "brief": "b", "assignment": "a",
                "output_path": f"jobs/{self.task.id}/miratent-translation.md",
                # the model forgot revision_of and qc_feedback
                "revision_of": None,
                "qc_feedback": None,
            },
        }])
        self.assertFalse(out.get("already_submitted"),
                         "the revision must not be refused by the plan lock")
        self.assertNotIn(old_id, out["subtask_ids"])
        new_sub = self.store.get_subtask(out["subtask_ids"][0])
        self.assertEqual(new_sub.supersedes, old_id)
        self.assertEqual(new_sub.spec.get("qc_feedback"), "fix the licence")
        self.assertEqual(self.store.get_subtask(old_id).state,
                         SubtaskState.SUPERSEDED)


if __name__ == "__main__":
    unittest.main()
