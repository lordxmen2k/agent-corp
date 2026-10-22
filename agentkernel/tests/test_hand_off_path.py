"""Regression tests: the hand-off must see the file the worker DECLARED (v2.2.51).

Live symptom: the BlueWave job (d1772d56) sat in ``qc_review`` for
hours with a 23 KB deliverable on disk that no reviewer was ever told
about.

The v2.2.48 rule was right about the case -- a subtask that is still
RUNNING and has a file means the worker wrote the deliverable and
never handed it over -- but it keyed on ``deliverable_path``, the path
the worker REPORTED. The worker that wrote the file and never reported
it is precisely the case the rule exists for, so the rule was blind to
its own case: ``deliverable_path`` was empty, the branch never fired,
and the job sat there until the eval runner gave up on it.

So the file counts whether the kernel KNOWS about it or not. The
declared ``spec.output_path`` is what the worker said it would write,
and the bus checks it on disk before it asks anybody for a hand-off --
because asking a worker to hand over a file that was never written
starts a turn that cannot end.
"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.stall import stalled_tasks  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


def _task(state: str, at: float = 1000.0) -> dict:
    return {
        "id": "t1", "state": state, "phase_changed_at": at,
        "updated_at": at, "history": [],
    }


class TestTheHandOffSeesTheDeclaredFile(unittest.TestCase):
    """The DETECTION: a running subtask with a declared output counts."""

    def test_a_declared_output_counts_as_a_file(self) -> None:
        tasks = [_task("qc_review", at=1000.0)]
        subs = [{"id": "s1", "parent_id": "t1", "state": "running",
                 "assigned_to": "Report Writer",
                 "deliverable_path": "", "final": True,
                 "spec": {"output_path": "jobs/t1/x.md"}}]
        out = stalled_tasks(tasks, subs, now=1000.0 + 900, stall_seconds=420)
        self.assertEqual(len(out), 1,
                         "the worker wrote the file and never handed it over")
        self.assertTrue(out[0].get("redispatch_with_file"))
        self.assertEqual(out[0]["role"], "Report Writer")

    def test_a_reported_path_still_counts(self) -> None:
        tasks = [_task("qc_review", at=1000.0)]
        subs = [{"id": "s1", "parent_id": "t1", "state": "running",
                 "assigned_to": "Report Writer",
                 "deliverable_path": "jobs/t1/x.md", "final": True}]
        out = stalled_tasks(tasks, subs, now=1000.0 + 900, stall_seconds=420)
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0].get("redispatch_with_file"))

    def test_a_running_subtask_with_no_path_at_all_is_left_alone(self) -> None:
        """A worker that has declared nothing is still working."""
        tasks = [_task("qc_review", at=1000.0)]
        subs = [{"id": "s1", "parent_id": "t1", "state": "running",
                 "assigned_to": "Report Writer",
                 "deliverable_path": "", "final": True, "spec": {}}]
        out = stalled_tasks(tasks, subs, now=1000.0 + 900, stall_seconds=420)
        self.assertEqual(out, [])

    def test_the_old_rule_was_blind_to_its_own_case(self) -> None:
        """The old behaviour, kept as the proof that this was the bug."""
        subs = [{"id": "s1", "parent_id": "t1", "state": "running",
                 "assigned_to": "Report Writer",
                 "deliverable_path": "", "final": True,
                 "spec": {"output_path": "jobs/t1/x.md"}}]
        old = [s for s in subs
               if str(s.get("state")) == "running" and s.get("deliverable_path")]
        self.assertEqual(old, [])


class TestTheHandOffCarriesThePath(unittest.TestCase):
    """The ACTION: the worker is told WHERE the file is, and only if it
    is really there."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Report Writer",
            title="Write the doc", final=True,
            spec={"output_path": f"jobs/{self.task.id}/doc.md"},
        )
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(self.sub)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = "c1"
        self.inbox = self.bus.subscribe("Report Writer")

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env
        self.tmp.cleanup()

    def _write_the_file(self) -> None:
        ws = (self.root / "companies" / "c1" / "workspace"
              / "jobs" / self.task.id)
        ws.mkdir(parents=True, exist_ok=True)
        (ws / "doc.md").write_text("the deliverable body\n", encoding="utf-8")

    def _hand_off(self) -> list[dict]:
        asyncio.new_event_loop().run_until_complete(
            self.bus._publish_stall_recovery(
                self.task.id, "Report Writer",
                "the worker never handed the file to the QC",
                redispatch=True, with_file=True))
        bodies = []
        while not self.inbox.empty():
            msg = self.inbox.get_nowait()
            if isinstance(msg.body, dict):
                bodies.append(msg.body)
        return bodies

    def test_the_declared_path_is_handed_over(self) -> None:
        self._write_the_file()
        bodies = self._hand_off()
        self.assertEqual(len(bodies), 1, "the hand-off was never asked for")
        self.assertEqual(bodies[0]["deliverable_path"],
                         f"jobs/{self.task.id}/doc.md")
        self.assertIn("already written", bodies[0]["note"])

    def test_no_hand_off_is_asked_for_when_the_file_is_not_there(self) -> None:
        """Asking a worker to hand over a file that was never written
        starts a turn that cannot end."""
        bodies = self._hand_off()
        self.assertEqual(bodies, [],
                         "the file was never written, so there is nothing "
                         "to hand over")

    def test_the_old_action_handed_over_nothing(self) -> None:
        """The old behaviour, kept as the proof that this was the bug."""
        self._write_the_file()
        sub = self.store.get_subtask(self.sub.id)
        body = {}
        if sub.deliverable_path:          # the old condition
            body["deliverable_path"] = sub.deliverable_path
        self.assertEqual(body, {},
                         "the kernel had no path to hand over, so the "
                         "worker was told to start over")


if __name__ == "__main__":
    unittest.main()
