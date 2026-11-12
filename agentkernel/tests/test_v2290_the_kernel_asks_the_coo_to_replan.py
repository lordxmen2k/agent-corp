"""v2.2.290 -- THE KERNEL PROMISES, AND NOW IT ASKS.

THE LIVE DEFECT
---------------
The customer's LumiGreet job (8d350c8a) could not ship for nine hours.

The kernel fails a piece "so the COO can re-plan it". That sentence
appears in the company log FOUR times. The COO was asked to re-plan:
ZERO times. The ship gate logged "auto-deliver: task 8d350c8a has
FAILED subtask; skipping" NINETY-ONE times -- every fifteen seconds --
and each time it found the job blocked by a failed piece and asked
NOBODY.

So the job could neither ship nor fail. The piece that failed owned a
file nobody else owned, the plan was locked, and the COO sat idle in
"waiting for event" while the log grew to 416,606 lines.

WHAT THIS TEST PROVES
---------------------
1. The gate that finds a job blocked by a failed piece ASKS the COO to
   re-plan it.
2. It asks ONCE per window -- not every fifteen seconds.
3. The count is DURABLE: it survives the bus being recreated.
4. The cap ends in a STATE: the job FAILS with the truth, and nobody
   is asked for ever.
5. The request names the file each replacement must write, and carries
   the plan items ready to be copied into the next submit_plan call.

WHY IT MATTERS
--------------
A job that cannot ship must not spin for ever. "A failed piece is a
piece the COO re-plans" is a contract, and a contract nobody discharges
is a job nobody is steering.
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
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


class _Rig:
    """A bus, a real store, a job and one failed piece."""

    def __init__(self, tmp: str, failed: bool = True) -> None:
        self.root = Path(tmp)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.store = TaskStore(self.root / "tasks.json")
        self.bus.set_task_store(self.store)
        self.bus._task_lookup_fn = self.store.get
        self.task = Task.new("LumiGreet: the working web app",
                             spec={"text": "Build the working web app."},
                             created_by="owner")
        self.task.state = TaskState.QUOTED
        self.store.save(self.task)
        self.published: list = []
        self.bus.publish = _capture(self.published)
        path = "jobs/%s/backend/migrations/001_initial.sql" % self.task.id
        self.sub = Subtask.new(self.task.id, "Programmer", "the migration",
                                spec={"output_path": path,
                                      "brief": "Write the initial migration."})
        self.sub.deliverable_path = path
        self.sub.state = (SubtaskState.FAILED if failed
                          else SubtaskState.RUNNING)
        self.sub.last_notes = "the worker did not redo the work the QC asked for"
        self.store.save_subtask(self.sub)

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass


class TestTheGateAsksTheCOO(unittest.TestCase):
    """THE ASK THAT WAS NEVER MADE."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.rig = _Rig(self._tmp.name)
        # LIFO: the bus closes BEFORE the folder is removed, because the
        # bus holds the message log open.
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(self.rig.close)

    def test_a_job_blocked_by_a_failed_piece_asks_the_coo_to_replan(self) -> None:
        """THE FIX. The gate is the thing that KNOWS -- so it asks."""
        self.assertTrue(
            hasattr(self.rig.bus, "_request_a_replan_for_failed_pieces"),
            "the kernel must be able to ASK the COO to re-plan a job")
        asked = asyncio.run(
            self.rig.bus._request_a_replan_for_failed_pieces(self.rig.task.id))

        self.assertTrue(asked, "the COO must be asked to re-plan the job")
        self.assertEqual(1, len(self.rig.published),
                         "exactly one request, to the COO")
        msg = self.rig.published[0]
        self.assertEqual("COO", msg.to_role)
        self.assertEqual(self.rig.task.id, msg.task_id)
        self.assertTrue(msg.body.get("is_revision"),
                        "the request must say it is a revision")
        self.assertIn(self.rig.sub.id,
                      msg.body.get("failed_subtask_ids") or [],
                      "the request must name the piece that failed")

    def test_the_request_names_the_file_the_replacement_must_write(self) -> None:
        """A request that does not say WHICH file is a dead end.

        Live: the Tico Coffee brew calculator (job db281b55) -- the COO
        reported it could not work out the path, gave up, and the job
        sat in qc_review until the eval gave up on it.
        """
        self.assertTrue(
            hasattr(self.rig.bus, "_request_a_replan_for_failed_pieces"),
            "the kernel must be able to ASK the COO to re-plan a job")
        asyncio.run(
            self.rig.bus._request_a_replan_for_failed_pieces(self.rig.task.id))

        body = self.rig.published[0].body
        paths = body.get("output_paths") or {}
        self.assertIn(self.rig.sub.id, paths,
                      "the request must say which file to write")
        self.assertTrue(str(paths.get(self.rig.sub.id) or "").endswith(
            "001_initial.sql"),
            "the path must be the piece's own file: %r" % paths)
        self.assertTrue(body.get("subtasks"),
                        "the request must carry the plan items")

    def test_the_gate_does_not_ask_every_fifteen_seconds(self) -> None:
        """THE FIX. One ask per window, not one per tick."""
        self.assertTrue(
            hasattr(self.rig.bus, "_request_a_replan_for_failed_pieces"),
            "the kernel must be able to ASK the COO to re-plan a job")
        async def ask_three_times() -> list[bool]:
            out = []
            for _ in range(3):
                out.append(await self.rig.bus._request_a_replan_for_failed_pieces(
                    self.rig.task.id))
            return out

        results = asyncio.run(ask_three_times())

        self.assertTrue(results[0], "the first ask must go out")
        self.assertFalse(results[1],
                         "the second ask must wait for the backoff")
        self.assertFalse(results[2],
                         "the third ask must wait for the backoff")
        self.assertEqual(1, len(self.rig.published),
                         "one message, not three")

    def test_the_count_survives_the_bus_being_recreated(self) -> None:
        """THE FIX. A cap that resets on a restart is not a cap.

        The bus is recreated every time a company starts. The count of
        the asks has to be DURABLE, or the kernel asks for ever.
        """
        self.assertTrue(
            hasattr(self.rig.bus, "_request_a_replan_for_failed_pieces"),
            "the kernel must be able to ASK the COO to re-plan a job")
        asyncio.run(
            self.rig.bus._request_a_replan_for_failed_pieces(self.rig.task.id))
        self.assertEqual(1, self.rig.bus._replan_asked.get(self.rig.task.id))

        # The bus is recreated -- the company restarts -- and it reads
        # its state back off disk.
        again = MessageBus(self.rig.root / "messages.jsonl")
        self.addCleanup(again.close)
        again._load_state()

        self.assertEqual(1, again._replan_asked.get(self.rig.task.id),
                         "the count of the asks must survive a restart")

    def test_the_cap_ends_in_a_state(self) -> None:
        """THE FIX. The cap must end in a STATE, not in another ask.

        The customer must not be left waiting for a delivery that is
        never coming. At the cap the job FAILS, with the truth.
        """
        self.assertTrue(
            hasattr(self.rig.bus, "_request_a_replan_for_failed_pieces"),
            "the kernel must be able to ASK the COO to re-plan a job")
        os.environ["AGENT_REPLAN_MAX"] = "2"
        os.environ["AGENT_REPLAN_BACKOFF_SECONDS"] = "0"
        try:
            failed: list = []
            self.rig.bus._fail_stalled_task = _capture_fail(failed)

            async def ask_four_times() -> None:
                for _ in range(4):
                    await self.rig.bus._request_a_replan_for_failed_pieces(
                        self.rig.task.id)

            asyncio.run(ask_four_times())

            self.assertEqual(2, len(self.rig.published),
                             "the asks stop at the cap: %d" % len(self.rig.published))
            self.assertEqual(1, len(failed),
                             "the cap must end the job, not ask again")
            self.assertEqual(self.rig.task.id, failed[0][0],
                             "the job that cannot ship must be the one ended")
            self.assertIn("failed", failed[0][1],
                          "the reason must say the piece failed")
        finally:
            os.environ.pop("AGENT_REPLAN_MAX", None)
            os.environ.pop("AGENT_REPLAN_BACKOFF_SECONDS", None)


class TestTheOldBehaviourStillWorks(unittest.TestCase):
    """A change that widens a feature must prove the old case still works."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.rig = _Rig(self._tmp.name, failed=False)
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(self.rig.close)

    def test_a_job_with_no_failed_piece_is_not_asked(self) -> None:
        """The ask is for a FAILED piece. Nothing failed, nothing to ask.

        This case worked before the fix and must work after it: the ask
        is for a job that OWES a revision, and a job with no failed
        piece owes no revision.
        """
        asked = _ask(self.rig.bus, self.rig.task.id)

        self.assertFalse(asked,
                         "a job with no failed piece owes no revision")
        self.assertEqual([], self.rig.published)

    def test_a_job_with_no_pieces_at_all_is_not_asked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bus = MessageBus(Path(tmp) / "messages.jsonl")
            try:
                published: list = []
                bus.publish = _capture(published)
                asked = _ask(bus, "job-nothing")
                self.assertFalse(asked)
                self.assertEqual([], published)
            finally:
                try:
                    bus.close()
                except Exception:  # noqa: BLE001
                    pass


def _ask(bus, task_id: str) -> bool:
    """Ask the COO to re-plan, if the kernel CAN ask.

    A kernel that cannot ask at all publishes nothing -- which is what
    the old tree did, and what this case has always meant.
    """
    method = getattr(bus, "_request_a_replan_for_failed_pieces", None)
    if method is None:
        return False
    return asyncio.run(method(task_id))


def _capture(sink: list):
    async def _publish(msg):
        sink.append(msg)
        return None
    return _publish


def _capture_fail(sink: list):
    async def _fail(task_id, role, tries, because=""):
        sink.append((task_id, because))
    return _fail


if __name__ == "__main__":
    unittest.main()
