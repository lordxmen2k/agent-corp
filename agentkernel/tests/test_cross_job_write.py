"""Regression tests: a job's file must never be written by another job.

v2.2.44. The live 20-brief eval run found this, and it is the worst
kind of bug: the product looked healthy and the artifact was wrong.

What happened
-------------
The Copywriter finished the FlowSync brief (subtask ``0df0dde5``) and
then picked up the Bolt brief (subtask ``0e06a70f``). One agent
instance serves every task in the company, so it was the same
``Copywriter`` object -- and the subtask id it remembered was still
FlowSync's, because the Bolt event carried no ``subtask_id`` and the
old code kept the previous value::

    self.current_subtask_id = event.body.get("subtask_id") or self.current_subtask_id

The deliverable contract then did exactly what it was built to do: it
pinned the worker's path to the subtask's ``output_path``. The pinned
path belonged to the OTHER job, so the kernel rewrote the Bolt
worker's correct path into the FlowSync job's folder and wrote there.
The kernel even said so, in the tool result the model received::

    "You asked for jobs/<bolt>/bolt-brand-voice.md, but this subtask's
     deliverable must be jobs/<flowsync>/flowsync-landing-page.md. It
     was written there."

The result on disk: the already shipped FlowSync landing page was
replaced by the Bolt brand voice guide, and the FlowSync task still
said ``delivered``. Nothing in the QC or the auto-deliver watchdog
noticed -- a job that already shipped was silently corrupted.

The three layers, and what each one is for
------------------------------------------
1. ``agentkernel.agent.resolve_turn_scope`` -- the source. A subtask id
   must not survive a task switch.
2. ``agentkernel.tools._pinned_output_path`` -- the enforcement point.
   A pin whose subtask belongs to another task is not a contract; it
   must not be enforced.
3. ``agentkernel.tools._write_file`` -- the last guard. A turn may not
   write into another job's folder at all.

Each layer is tested on its own, and the end-to-end corruption is
tested as it happened.
"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:  # v2.2.44 and later
    from agentkernel.agent import resolve_turn_scope
except ImportError:  # pragma: no cover - the pre-fix kernel
    resolve_turn_scope = None
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState  # noqa: E402
from agentkernel.tools import ToolContext, _pinned_output_path  # noqa: E402

class _StubTasks:
    def __init__(self, subs=None):
        self._subs = {s.id: s for s in (subs or [])}

    def get_subtask(self, sid):
        return self._subs.get(sid)

    def all_subtasks(self, parent_id=None):
        subs = list(self._subs.values())
        if parent_id is not None:
            subs = [s for s in subs if s.parent_id == parent_id]
        return subs


class _StubState:
    def __init__(self) -> None:
        self.calls: list = []


class _StubEvent:
    """The minimum an event must look like for the scope resolver."""

    def __init__(self, task_id="", body=None):
        self.task_id = task_id
        self.body = body if body is not None else {}


class TestTurnScope(unittest.TestCase):
    """Layer 1: the source of the stale pointer."""

    def _resolve(self, task, sub, event):
        self.assertIsNotNone(
            resolve_turn_scope,
            "resolve_turn_scope is the v2.2.44 fix; this kernel predates it")
        return resolve_turn_scope(task, sub, event)

    def test_a_new_task_drops_the_previous_subtask(self) -> None:
        """The regression: the Bolt turn must not stay pinned to FlowSync."""
        task, sub, switched = self._resolve(
            "flowsync-task", "flowsync-sub", _StubEvent("bolt-task", {}))
        self.assertEqual(task, "bolt-task")
        self.assertIsNone(sub, "a subtask id must not survive a task switch")
        self.assertTrue(switched)

    def test_a_new_task_with_its_own_subtask_adopts_it(self) -> None:
        task, sub, switched = self._resolve(
            "flowsync-task", "flowsync-sub",
            _StubEvent("bolt-task", {"subtask_id": "bolt-sub"}))
        self.assertEqual(task, "bolt-task")
        self.assertEqual(sub, "bolt-sub")
        self.assertTrue(switched)

    def test_the_same_task_keeps_the_subtask(self) -> None:
        """A wake-up barrier carries no subtask id; the turn is the same."""
        task, sub, switched = self._resolve(
            "t-1", "sub-1", _StubEvent("t-1", {}))
        self.assertEqual(task, "t-1")
        self.assertEqual(sub, "sub-1")
        self.assertFalse(switched)

    def test_the_first_turn_adopts_the_task(self) -> None:
        task, sub, switched = self._resolve(
            None, None, _StubEvent("t-1", {"subtask_id": "sub-1"}))
        self.assertEqual(task, "t-1")
        self.assertEqual(sub, "sub-1")
        self.assertTrue(switched)

    def test_the_task_may_travel_in_the_body(self) -> None:
        task, sub, _ = self._resolve(
            "old", "old-sub", _StubEvent("", {"task_id": "new"}))
        self.assertEqual(task, "new")
        self.assertIsNone(sub)


class _WriteBase(unittest.TestCase):
    def setUp(self) -> None:
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["AGENT_CORP_DATA"] = self.tmp.name
        self.base = Path(self.tmp.name) / "companies" / "c1" / "workspace"
        self.bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")
        self.written: set = set()

    def tearDown(self) -> None:
        self.bus.close()
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

    def _ctx(self, task_id, subtask_id):
        return ToolContext(
            role="Copywriter",
            company_id="c1",
            bus=self.bus,
            tasks=self.tasks,
            state=_StubState(),
            meter=None,
            current_task_id=task_id,
            current_subtask_id=subtask_id,
            turn_written_paths=self.written,
        )

    def _write(self, ctx, path, content):
        from agentkernel.tools import _write_file
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                _write_file.fn({"path": path, "content": content}, ctx))
        finally:
            loop.close()


class TestPinnedOutputPath(_WriteBase):
    """Layer 2: the enforcement point."""

    def _two_jobs(self):
        flowsync = Subtask.new(
            "flowsync-task", "Copywriter", "landing page",
            {"output_path": "jobs/flowsync-task/flowsync-landing-page.md"})
        bolt = Subtask.new(
            "bolt-task", "Copywriter", "brand voice",
            {"output_path": "jobs/bolt-task/bolt-brand-voice.md"})
        self.tasks = _StubTasks([flowsync, bolt])
        return flowsync, bolt

    def test_a_pin_from_another_job_is_not_enforced(self) -> None:
        flowsync, _ = self._two_jobs()
        ctx = self._ctx("bolt-task", flowsync.id)
        self.assertEqual(_pinned_output_path(ctx), "")

    def test_a_pin_from_this_job_is_enforced(self) -> None:
        _, bolt = self._two_jobs()
        ctx = self._ctx("bolt-task", bolt.id)
        self.assertEqual(
            _pinned_output_path(ctx),
            "jobs/bolt-task/bolt-brand-voice.md")

    def test_a_passed_subtask_is_not_a_contract(self) -> None:
        """A shipped file may not be written again through a stale pin."""
        flowsync, _ = self._two_jobs()
        flowsync.state = SubtaskState.PASSED
        ctx = self._ctx("flowsync-task", flowsync.id)
        self.assertEqual(
            _pinned_output_path(ctx), "",
            "a passed subtask's file has already shipped")


class TestCrossJobWrite(_WriteBase):
    """Layer 3, and the corruption itself."""

    def _two_jobs(self):
        flowsync = Subtask.new(
            "flowsync-task", "Copywriter", "landing page",
            {"output_path": "jobs/flowsync-task/flowsync-landing-page.md"})
        flowsync.deliverable_path = (
            "jobs/flowsync-task/flowsync-landing-page.md")
        flowsync.state = SubtaskState.PASSED
        bolt = Subtask.new(
            "bolt-task", "Copywriter", "brand voice",
            {"output_path": "jobs/bolt-task/bolt-brand-voice.md"})
        self.tasks = _StubTasks([flowsync, bolt])
        return flowsync, bolt

    def test_the_worker_path_is_not_rewritten_into_another_job(self) -> None:
        """THE regression: the Bolt worker asked for its own path."""
        flowsync, bolt = self._two_jobs()
        # The stale context: the agent still remembers the FlowSync subtask.
        ctx = self._ctx("bolt-task", flowsync.id)
        out = self._write(
            ctx, "jobs/bolt-task/bolt-brand-voice.md", "# Bolt brand voice\n")
        self.assertNotIn("flowsync", str(out.get("path", "")))
        bolt_file = self.base / "jobs" / "bolt-task" / "bolt-brand-voice.md"
        self.assertTrue(bolt_file.exists(), "the Bolt file must be written")
        self.assertIn("Bolt", bolt_file.read_text(encoding="utf-8"))

    def test_a_shipped_job_is_not_overwritten_by_another_job(self) -> None:
        """The corruption, in full: the shipped file must survive."""
        flowsync, _ = self._two_jobs()
        shipped = (self.base / "jobs" / "flowsync-task"
                   / "flowsync-landing-page.md")
        shipped.parent.mkdir(parents=True, exist_ok=True)
        shipped.write_text("# FlowSync landing page\n", encoding="utf-8")
        ctx = self._ctx("bolt-task", flowsync.id)
        out = self._write(
            ctx, "jobs/bolt-task/bolt-brand-voice.md", "# Bolt brand voice\n")
        # Whatever the kernel decided, the OTHER job's file is intact.
        self.assertEqual(
            shipped.read_text(encoding="utf-8"),
            "# FlowSync landing page\n",
            "another job overwrote a shipped deliverable")
        self.assertIn("bolt-task", str(out.get("path", "")))

    def test_a_write_into_another_job_is_refused(self) -> None:
        flowsync, _ = self._two_jobs()
        ctx = self._ctx("bolt-task", flowsync.id)
        out = self._write(
            ctx, "jobs/flowsync-task/flowsync-landing-page.md", "# Nope\n")
        self.assertTrue(
            out.get("refused") == "cross_job_path" or out.get("error"),
            f"the write should have been refused, got {out}")
        target = (self.base / "jobs" / "flowsync-task"
                  / "flowsync-landing-page.md")
        self.assertFalse(target.exists(), "nothing may be written")

    def test_a_passed_jobs_file_is_not_writable(self) -> None:
        """The shipped file of a finished job stays untouched."""
        flowsync, _ = self._two_jobs()
        flowsync.state = SubtaskState.PASSED
        shipped = (self.base / "jobs" / "flowsync-task"
                   / "flowsync-landing-page.md")
        shipped.parent.mkdir(parents=True, exist_ok=True)
        shipped.write_text("# FlowSync landing page\n", encoding="utf-8")
        ctx = self._ctx("flowsync-task", flowsync.id)
        self._write(
            ctx, "jobs/flowsync-task/flowsync-landing-page.md", "# Nope\n")
        self.assertEqual(
            shipped.read_text(encoding="utf-8"),
            "# FlowSync landing page\n",
            "a passed job's deliverable was overwritten")

    def test_a_revision_may_replace_a_rejected_file(self) -> None:
        """The revision loop must still work.

        A rejected subtask's file is NOT final -- the revision subtask
        writes to the same path. Only a PASSED subtask settles a file.
        """
        rejected = Subtask.new(
            "bolt-task", "Copywriter", "brand voice",
            {"output_path": "jobs/bolt-task/bolt-brand-voice.md"})
        rejected.state = SubtaskState.FAILED
        revision = Subtask.new(
            "bolt-task", "Copywriter", "brand voice, revised",
            {"output_path": "jobs/bolt-task/bolt-brand-voice.md"})
        self.tasks = _StubTasks([rejected, revision])
        ctx = self._ctx("bolt-task", revision.id)
        out = self._write(
            ctx, "jobs/bolt-task/bolt-brand-voice.md", "# Bolt, revised\n")
        self.assertNotIn("error", out, f"the revision was refused: {out}")
        written = (self.base / "jobs" / "bolt-task" / "bolt-brand-voice.md")
        self.assertTrue(written.exists())
        self.assertIn("revised", written.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
