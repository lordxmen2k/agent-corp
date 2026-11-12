"""Regression tests: the QC pool, and why it is safe to have one.

v2.2.34. ``company-image/app/main.py`` pinned every orchestrator -- QC
included -- to a single instance, with the reasoning that "the
CEO/Sales/CFO/COO/QC pipeline is naturally serial". That is true of the
CEO/Sales/CFO/COO chain and false of the QC: a review of file B does not
depend on a review of file A. With one QC, the review stage of every job
was the SUM of all its review times.

Turning the pool on is only safe if N QC instances cannot corrupt the
shared state. These tests pin down that:

* ``TaskStore`` writes are synchronous and atomic, and it hands out LIVE
  objects, so two instances acting on the same subtask cannot lose each
  other's update;
* the ``all_final_passed`` event fires once per set of passed finals, so
  two instances passing the last two finals cannot wake the CEO twice;
* a verdict is still single-shot, because it is tied to the content hash
  it judged.
"""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import pools  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


class _StubState:
    def __init__(self) -> None:
        self.calls: list = []


class _StubMeter:
    def record(self, *a, **k):
        pass

    def is_over_budget(self):
        return False

    def summary(self):
        return {}


class TestPoolSizing(unittest.TestCase):
    def setUp(self) -> None:
        self._env = {k: os.environ.get(k)
                     for k in ("WORKER_CONCURRENCY", "QC_CONCURRENCY")}

    def tearDown(self) -> None:
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_the_qc_gets_its_own_pool(self) -> None:
        os.environ.pop("WORKER_CONCURRENCY", None)
        os.environ.pop("QC_CONCURRENCY", None)
        self.assertEqual(pools.pool_size_for("QC"), 2)
        self.assertEqual(pools.pool_size_for("Copywriter"), 3)

    def test_the_pool_size_is_configurable(self) -> None:
        os.environ["QC_CONCURRENCY"] = "3"
        os.environ["WORKER_CONCURRENCY"] = "5"
        self.assertEqual(pools.pool_size_for("QC"), 3)
        self.assertEqual(pools.pool_size_for("Designer"), 5)

    def test_one_qc_is_still_possible(self) -> None:
        os.environ["QC_CONCURRENCY"] = "1"
        self.assertEqual(pools.pool_size_for("QC"), 1)

    def test_the_serial_orchestrators_stay_at_one(self) -> None:
        for role in ("CEO", "CFO", "Sales", "COO"):
            self.assertEqual(pools.pool_size_for(role), 1,
                             f"{role} must not be pooled")

    def test_a_bad_value_does_not_break_the_startup(self) -> None:
        os.environ["QC_CONCURRENCY"] = "not-a-number"
        self.assertEqual(pools.pool_size_for("QC"), 2)


class TestQCPoolDispatch(unittest.TestCase):
    """Two pending reviews go to two different reviewers."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()

    def test_two_reviews_go_to_two_different_qc_instances(self) -> None:
        async def go():
            q1 = self.bus.subscribe("QC")
            q2 = self.bus.subscribe("QC")
            for i in (1, 2):
                await self.bus.publish(Message.new(
                    from_role="harness", to_role="QC",
                    kind=MessageKind.REQUEST,
                    body={"text": f"review {i}", "subtask_id": f"s{i}"},
                ))
            return q1, q2

        q1, q2 = asyncio.run(go())
        self.assertEqual(q1.qsize(), 1)
        self.assertEqual(q2.qsize(), 1)


class TestParallelQCSafety(unittest.TestCase):
    """The state-level guarantees a QC pool depends on."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self.tmp.name
        self.bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")
        self.store = TaskStore(Path(self.tmp.name) / "tasks.json")
        self.company = "c-qc"
        self.task = Task.new("two finals", {"deliverable_filename": "out.md"},
                             "OWNER")
        self.task.state = TaskState.IN_PROGRESS
        self.store.save(self.task)
        self.a = Subtask.new(self.task.id, "Designer", "a",
                             {"output_path": f"jobs/{self.task.id}/a.md"},
                             final=True)
        self.b = Subtask.new(self.task.id, "Copywriter", "b",
                             {"output_path": f"jobs/{self.task.id}/b.md"},
                             final=True)
        for s in (self.a, self.b):
            s.state = SubtaskState.IN_QC
            self.store.save_subtask(s)
        # A real deliverable on disk, so the content hash is meaningful.
        ws = Path(self.tmp.name) / "companies" / self.company / "workspace"
        (ws / "jobs" / self.task.id).mkdir(parents=True, exist_ok=True)
        (ws / "jobs" / self.task.id / "a.md").write_text("# A\n" + "x " * 90,
                                                         encoding="utf-8")
        (ws / "jobs" / self.task.id / "b.md").write_text("# B\n" + "y " * 90,
                                                         encoding="utf-8")
        self.a.deliverable_path = f"jobs/{self.task.id}/a.md"
        self.b.deliverable_path = f"jobs/{self.task.id}/b.md"
        self.store.save_subtask(self.a)
        self.store.save_subtask(self.b)
        self.ctx = ToolContext(
            role="QC", company_id=self.company, bus=self.bus,
            tasks=self.store, state=_StubState(), meter=_StubMeter(),
            current_task_id=self.task.id,
        )

    def tearDown(self) -> None:
        self.bus.close()
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

    # -- the concurrency statement ---------------------------------------

    def test_the_store_hands_out_live_objects(self) -> None:
        """Two instances must not lose each other's update."""
        one = self.store.get_subtask(self.a.id)
        two = self.store.get_subtask(self.a.id)
        self.assertIs(one, two,
                      "the store must hand out the LIVE object, not a copy")

    def test_the_store_write_is_atomic(self) -> None:
        """A write must never leave a half-written file behind."""
        self.store.save_subtask(self.a)
        raw = (Path(self.tmp.name) / "tasks.json").parent / "subtasks.json"
        json.loads(raw.read_text(encoding="utf-8"))   # parses = whole file
        self.assertFalse(raw.with_suffix(".json.tmp").exists())

    def test_the_store_stays_consistent_under_parallel_writes(self) -> None:
        async def go():
            from agentkernel.tools import _record_qc_verdict
            await asyncio.gather(
                _record_qc_verdict(self.a, "pass", "the deliverable meets the brief",
                                    f"jobs/{self.task.id}/a.md", self.ctx),
                _record_qc_verdict(self.b, "pass", "the deliverable meets the brief",
                                    f"jobs/{self.task.id}/b.md", self.ctx),
            )

        asyncio.run(go())
        raw = Path(self.tmp.name) / "subtasks.json"
        data = json.loads(raw.read_text(encoding="utf-8"))
        ids = {d["id"] for d in data["subtasks"]}
        self.assertIn(self.a.id, ids)
        self.assertIn(self.b.id, ids)
        self.assertEqual(len(data["subtasks"]), 2)

    # -- the idempotency guards ------------------------------------------

    def test_the_ceo_is_woken_once_for_two_parallel_passes(self) -> None:
        """The double-wake-up race, reproduced deterministically.

        ``_record_qc_verdict`` saves the subtask and THEN awaits
        ``_release_dependents`` before it checks whether every final has
        passed. Patching that await to yield is what opens the window in
        which two QC instances both reach the check.
        """
        import agentkernel.tools as tools

        async def slow_release(*a, **k):
            await asyncio.sleep(0)

        with patch.object(tools, "_release_dependents", slow_release):
            async def go():
                await asyncio.gather(
                    tools._record_qc_verdict(
                        self.a, "pass", "the deliverable meets the brief",
                        f"jobs/{self.task.id}/a.md", self.ctx),
                    tools._record_qc_verdict(
                        self.b, "pass", "the deliverable meets the brief",
                        f"jobs/{self.task.id}/b.md", self.ctx),
                )

            asyncio.run(go())

        wakeups = self.bus.get_wakeup_queue("CEO")
        events = []
        while not wakeups.empty():
            events.append(wakeups.get_nowait())
        all_final = [e for e in events
                     if isinstance(e, dict) and e.get("event") == "all_final_passed"]
        self.assertEqual(len(all_final), 1,
                         f"the CEO was woken {len(all_final)} times for one task")
        self.assertEqual(
            self.bus.crutch_counters.get("all_final_passed_duplicate_blocked"),
            1)

    def test_a_second_verdict_on_the_same_bytes_is_refused(self) -> None:
        from agentkernel.tools import _record_qc_verdict

        async def go():
            first = await _record_qc_verdict(
                self.a, "pass", "the deliverable meets the brief", f"jobs/{self.task.id}/a.md", self.ctx)
            second = await _record_qc_verdict(
                self.a, "fail", "changed my mind",
                f"jobs/{self.task.id}/a.md", self.ctx)
            return first, second

        first, second = asyncio.run(go())
        self.assertTrue(first.get("recorded"))
        self.assertFalse(second.get("recorded"))
        self.assertTrue(second.get("already_ruled"))
        self.assertEqual(self.store.get_subtask(self.a.id).state,
                         SubtaskState.PASSED)

    def test_a_verdict_after_a_change_is_allowed(self) -> None:
        """The guard is about the CONTENT, not about the reviewer."""
        from agentkernel.tools import _record_qc_verdict
        ws = Path(self.tmp.name) / "companies" / self.company / "workspace"
        target = ws / "jobs" / self.task.id / "a.md"

        async def go():
            await _record_qc_verdict(self.a, "fail", "not good enough",
                                     f"jobs/{self.task.id}/a.md", self.ctx)
            target.write_text("# A revised\n" + "z " * 90, encoding="utf-8")
            return await _record_qc_verdict(
                self.a, "pass", "fixed", f"jobs/{self.task.id}/a.md", self.ctx)

        out = asyncio.run(go())
        self.assertTrue(out.get("recorded"))
        self.assertEqual(self.store.get_subtask(self.a.id).state,
                         SubtaskState.PASSED)

    def test_a_revision_re_announces_the_task(self) -> None:
        """After a revision the set of finals changes, so the event fires
        again -- the guard must not block a genuine re-emit."""
        from agentkernel.tools import _record_qc_verdict

        async def go():
            await _record_qc_verdict(self.a, "pass", "the deliverable meets the brief",
                                     f"jobs/{self.task.id}/a.md", self.ctx)
            await _record_qc_verdict(self.b, "pass", "the deliverable meets the brief",
                                     f"jobs/{self.task.id}/b.md", self.ctx)
            wakeups = self.bus.get_wakeup_queue("CEO")
            first = 0
            while not wakeups.empty():
                wakeups.get_nowait()
                first += 1
            # Now a revision: the old final is superseded, a new one is
            # created and passes.
            self.a.state = SubtaskState.SUPERSEDED
            self.store.save_subtask(self.a)
            rev = Subtask.new(self.task.id, "Designer", "revised a",
                              {"output_path": f"jobs/{self.task.id}/a.md"},
                              final=True)
            rev.state = SubtaskState.IN_QC
            rev.deliverable_path = f"jobs/{self.task.id}/a.md"
            self.store.save_subtask(rev)
            await _record_qc_verdict(rev, "pass", "the deliverable meets the brief",
                                     f"jobs/{self.task.id}/a.md", self.ctx)
            second = 0
            while not wakeups.empty():
                wakeups.get_nowait()
                second += 1
            return first, second

        first, second = asyncio.run(go())
        self.assertEqual(first, 1)
        self.assertEqual(second, 1,
                         "a revision must announce the task again")


if __name__ == "__main__":
    unittest.main()
