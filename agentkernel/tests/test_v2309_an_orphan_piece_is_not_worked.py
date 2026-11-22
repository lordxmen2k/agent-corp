"""v2.2.309: A PIECE WHOSE JOB IS GONE IS NOT WORKED, AND IT IS RETIRED.

Found LIVE, on the customer's own company, on the build that ships.

ELEVEN LIVE PIECES WITH NO JOB.

The customer's company (b0882d0f5ac3) carried eleven pieces that were
still ``running`` or ``blocked`` whose parent job was NOT in the task
store at all. The parent ids were not job ids:

    'PENDING'
    'neuragreet-web-app'
    'jobs/8d350c8a-39b8-4680-9aeb-1727c11b4fe'
    'ac61d3c1'
    '962d3cea-ba1d-4391-967b-2b3f7f91b87d'

A placeholder, a slug, a PATH and two ids whose job row is gone. They
had been alive for weeks (created 2026-06-24 and 2026-07-27), and one
of them still had a worker asking for the old job's ``compose.yaml``.

WHY IT MATTERS.

1. A piece is work FOR A JOB. If the job is gone, nothing can review
   it and nothing can ship it.
2. The store closed a piece whose job was FINISHED, but a piece whose
   job was never there -- or was pruned -- was invisible to it: the
   reconcile walked the JOBS it knew about and never visited the
   orphans.
3. Every path that lists pieces could hand one to a worker, and the
   "which file is owed" ask -- whose cap is stored ON THE JOB -- could
   never write its cap for an orphan, so it repeated for ever.

THE RULES.

1. ONE READER: ``TaskStore.parent_job_is_live``. It fails CLOSED.
2. THE ORPHANS ARE RETIRED when the store opens.
3. AN ORPHAN IS NEVER DISPATCHED, NEVER RELEASED, NEVER ASKED FOR A
   FILE.

THE OLD CASES MUST KEEP WORKING.

* A piece of a LIVE job is still dispatched, released and asked for its
  missing files.
* A piece of a FINISHED job is still retired when the store opens.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import tools as tools_mod  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import (  # noqa: E402
    Subtask, SubtaskState, Task, TaskState,
)
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402

CID = "co-orphan"
TASK_ID = "job-live"
OLD = 7200.0   # two hours ago -- older than any grace period
ORPHANS = ["PENDING", "neuragreet-web-app",
           "jobs/8d350c8a-39b8-4680-9aeb-1727c11b4fe", "ac61d3c1"]


class _Meter:
    def record(self, *a, **kw):
        pass

    def snapshot(self):
        return ""

    def is_over_budget(self):
        return False

    def summary(self):
        return {}


class _V2309Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.base = self.root / "companies" / CID
        self.job_dir = self.base / "workspace" / "jobs" / TASK_ID
        self.job_dir.mkdir(parents=True, exist_ok=True)
        self.tasks_path = self.base / "tasks.json"

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self.tmp.cleanup()

    # -- helpers -------------------------------------------------------
    def _store(self) -> TaskStore:
        return TaskStore(self.tasks_path)

    def _live_task(self, store: TaskStore) -> Task:
        task = Task(id=TASK_ID, title="t",
                    spec={"deliverable_spec": {
                        "required_files": ["a.md", "b.md"],
                        "entry": "a.md"}},
                    state=TaskState.IN_PROGRESS, created_at=0.0,
                    updated_at=0.0, created_by="OWNER")
        store.save(task)
        return task

    def _piece(self, store: TaskStore, parent_id: str,
               age: float = OLD, state: str = "running") -> Subtask:
        sub = Subtask.new(parent_id=parent_id, assigned_to="Programmer",
                          title="Write a.md", final=True,
                          spec={"output_path": "jobs/%s/a.md" % parent_id,
                                # The piece carries the CONTRACT, so the
                                # declared set is readable even when the
                                # job row is gone -- which is what lets the
                                # ask reach an orphan at all.
                                "deliverable_spec": {
                                    "required_files": ["a.md", "b.md"],
                                    "entry": "a.md"}})
        sub.created_at = time.time() - age
        sub.updated_at = sub.created_at
        sub.state = SubtaskState(state)
        store.save_subtask(sub)
        return sub

    def _one_file_on_disk(self, parent_id: str) -> None:
        """One of the two declared files is on disk; one is missing."""
        folder = self.base / "workspace" / "jobs" / parent_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "a.md").write_text("the work\n", encoding="utf-8")

    def _bus(self) -> MessageBus:
        bus = MessageBus(self.base / "messages.jsonl")
        bus._company_id = CID
        bus.set_task_store(self._store())
        bus.set_task_lookup(self._store().get)
        return bus

    def _ctx(self, store: TaskStore, bus: MessageBus) -> ToolContext:
        return ToolContext(role="Programmer", company_id=CID, bus=bus,
                           tasks=store, state={}, meter=_Meter())

    def _published(self, bus: MessageBus) -> list[dict]:
        path = self.base / "messages.jsonl"
        if not path.exists():
            return []
        out = []
        for line in path.read_text(encoding="utf-8",
                                   errors="replace").splitlines():
            try:
                out.append(json.loads(line))
            except Exception:
                continue
        return out


class TestTheOneReader(_V2309Base):
    """Rule 1: ONE reader, and it fails CLOSED."""

    def test_the_reader_answers_for_a_live_job_and_for_a_gone_one(self):
        store = self._store()
        # ``getattr`` on purpose: this file must fail on ASSERTIONS on the
        # tree that predates the fix, not on an import.
        reader = getattr(store, "parent_job_is_live", None)
        self.assertIsNotNone(
            reader,
            "the store has no reader of 'is this piece still the work' -- "
            "TaskStore.parent_job_is_live is missing")
        self._live_task(store)
        self.assertTrue(reader(TASK_ID),
                        "a job that is still open IS live work")
        self.assertFalse(reader("PENDING"),
                         "a job that is not in the store is NOT live work")
        self.assertFalse(reader(""),
                         "a piece with no parent is NOT live work")
        self.assertFalse(reader(None),
                         "a piece with no parent is NOT live work")

    def test_a_finished_job_is_not_live_work(self):
        store = self._store()
        task = self._live_task(store)
        task.transition(TaskState.DELIVERED, by="QC", force=True)
        store.save(task)
        reader = getattr(store, "parent_job_is_live", None)
        self.assertIsNotNone(reader, "the reader is missing")
        self.assertFalse(reader(TASK_ID),
                         "a delivered job's pieces are over")


class TestTheOrphansAreRetired(_V2309Base):
    """Rule 2: the orphans are retired when the store opens."""

    def test_a_piece_whose_job_is_gone_is_retired(self):
        store = self._store()
        self._piece(store, "PENDING")
        # The store is opened AGAIN: the reconcile runs on construction.
        again = self._store()
        orphan = again.get_subtask(
            [s.id for s in again.all_subtasks()][0])
        self.assertIsNotNone(orphan, "the piece is gone from the store")
        self.assertEqual(
            SubtaskState.SUPERSEDED, orphan.state,
            "a piece whose job is not in the store must be retired: it can "
            "never be reviewed and it must never be worked")

    def test_a_piece_whose_job_is_gone_is_retired_whatever_the_parent_is(self):
        store = self._store()
        for parent in ORPHANS:
            self._piece(store, parent)
        again = self._store()
        states = [s.state for s in again.all_subtasks()]
        self.assertTrue(
            states and all(s == SubtaskState.SUPERSEDED for s in states),
            "every orphan must be retired, whatever its parent id says: %s"
            % states)

    def test_a_young_piece_is_left_alone(self):
        """The grace period: a piece can be written a moment BEFORE its
        job row."""
        store = self._store()
        self._piece(store, "PENDING", age=1.0)
        again = self._store()
        young = again.get_subtask([s.id for s in again.all_subtasks()][0])
        self.assertEqual(
            SubtaskState.RUNNING, young.state,
            "a piece that has just been created may still be waiting for "
            "its job row; it must not be retired on sight")

    def test_the_piece_of_a_finished_job_is_still_retired(self):
        """THE OLD CASE."""
        store = self._store()
        task = self._live_task(store)
        self._piece(store, TASK_ID)
        task.transition(TaskState.DELIVERED, by="QC", force=True)
        store.save(task)
        again = self._store()
        piece = again.get_subtask([s.id for s in again.all_subtasks()][0])
        self.assertEqual(
            SubtaskState.SUPERSEDED, piece.state,
            "a piece whose job finished must still be retired")


class TestAnOrphanIsNeverWorked(_V2309Base):
    """Rule 3: an orphan is never dispatched, released or asked for."""

    def test_an_orphan_piece_is_not_dispatched(self):
        store = self._store()
        sub = self._piece(store, "PENDING", state="ready")
        bus = self._bus()
        ctx = self._ctx(store, bus)
        asyncio.run(tools_mod._dispatch(sub, ctx))
        sent = [m for m in self._published(bus)
                if str(m.get("body", {}).get("subtask_id") or "") == sub.id]
        self.assertEqual(
            [], sent,
            "a piece whose job is not in the store must never be handed to "
            "a worker: no worker can finish work that can never ship")

    def test_the_piece_of_a_live_job_is_still_dispatched(self):
        """THE OLD CASE."""
        store = self._store()
        self._live_task(store)
        sub = self._piece(store, TASK_ID, state="ready")
        bus = self._bus()
        ctx = self._ctx(store, bus)
        asyncio.run(tools_mod._dispatch(sub, ctx))
        sent = [m for m in self._published(bus)
                if str(m.get("body", {}).get("subtask_id") or "") == sub.id]
        self.assertTrue(
            sent, "the piece of a live job must still be dispatched")

    def test_no_piece_of_a_gone_job_is_released(self):
        store = self._store()
        sub = self._piece(store, "PENDING", state="blocked")
        bus = self._bus()
        ctx = self._ctx(store, bus)
        released = asyncio.run(
            tools_mod._release_ready_dependents(ctx, "PENDING"))
        self.assertEqual(
            [], released,
            "the pieces of a job that is not in the store are orphans and "
            "must never be released")

    def test_an_orphan_piece_is_not_asked_for_its_missing_files(self):
        """The ask's cap lives ON THE JOB, so for an orphan it can never
        bind -- and the ask repeats for ever."""
        store = self._store()
        self._one_file_on_disk("PENDING")
        sub = self._piece(store, "PENDING")
        bus = self._bus()
        asked = asyncio.run(
            bus.request_incomplete_set("PENDING", sub, ["b.md"]))
        self.assertFalse(
            asked, "an orphan piece must never be asked for a file")
        sent = [m for m in self._published(bus)
                if m.get("kind") == "request"
                and "b.md" in json.dumps(m.get("body") or {}, default=str)]
        self.assertEqual(
            [], sent, "no ask may be published for an orphan piece")

    def test_the_piece_of_a_live_job_is_still_asked_for_its_missing_files(self):
        """THE OLD CASE: the ask still goes out for a piece whose job is
        open."""
        store = self._store()
        self._live_task(store)
        self._one_file_on_disk(TASK_ID)
        sub = self._piece(store, TASK_ID)
        bus = self._bus()
        asked = asyncio.run(
            bus.request_incomplete_set(TASK_ID, sub, ["b.md"]))
        self.assertTrue(
            asked, "the piece of a live job must still be asked for the "
                   "file it owes")
        sent = [m for m in self._published(bus)
                if m.get("kind") == "request"
                and "b.md" in json.dumps(m.get("body") or {}, default=str)]
        self.assertTrue(sent, "the ask must reach the worker")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
