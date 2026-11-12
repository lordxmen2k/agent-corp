"""A STALE PARK MARKER IS NOT A MARKER. (v2.2.288)

Live proof -- the customer's own job, the LumiGreet job (``8d350c8a``).

Its task record carried::

    state           = qc_review
    parked_provider = minimax
    parked_at       = 1793...

Two facts that cannot both be true. The job was not parked: it was
waiting for a verdict on a file. And the marker was never cleared,
because the watchdog only ever looked at jobs whose state **is**
``parked`` -- so a job that MOVED ON kept the marker the park left on
it for ever.

And the marker is what the dashboard reads. So the customer saw a job
that says it is waiting for MiniMax, on a job that is waiting for a
reviewer, and the two answers disagree.

**A MARKER IS A FACT ABOUT A JOB THAT IS PARKED.** It is only true
while the job is parked. So a job that is not parked and still carries
the marker has the marker taken off it.

The watchdog is exercised through the REAL company module -- loaded from
its file the way the container loads it -- and the REAL task store, the
same way ``test_v2145_parked_resume.py`` does it.

These checks fail on the old tree, on the ASSERTION and not on an
import.
"""
from __future__ import annotations

import asyncio
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "agentkernel"))

from agentkernel.model_client import DEAD_PROVIDERS  # noqa: E402
from agentkernel.task import TaskState  # noqa: E402
from agentkernel.task_store import Task, TaskStore  # noqa: E402


def _load_company():
    """The company container's module, loaded the way the container runs it."""
    path = REPO_ROOT / "company-image" / "app" / "main.py"
    spec = importlib.util.spec_from_file_location("company_image_main", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _StubBus:
    """A bus that records what was published."""

    def __init__(self) -> None:
        self.published: list[object] = []

    async def publish(self, message) -> None:
        self.published.append(message)


class _StubState:
    """The slice of the company state the watchdog touches."""

    def __init__(self, tasks: TaskStore, bus: _StubBus) -> None:
        self.tasks = tasks
        self.bus = bus


class TestAStaleParkMarkerIsNotAMarker(unittest.TestCase):
    """A job that moved on must not still say it is parked."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.company = _load_company()
        self.store = TaskStore(Path(self.tmp.name) / "tasks.json")
        self.bus = _StubBus()
        self.state = _StubState(self.store, self.bus)
        DEAD_PROVIDERS.clear()
        self.addCleanup(DEAD_PROVIDERS.clear)

    def _job_that_moved_on(self) -> Task:
        """The live job: in qc_review, still wearing the park marker."""
        task = Task.new("the LumiGreet app", spec={"text": "build it"},
                        created_by="OWNER")
        task.id = "8d350c8a"
        task.transition(TaskState.IN_PROGRESS, by="kernel", force=True)
        task.transition(TaskState.QC_REVIEW, by="kernel", force=True)
        task.parked_provider = "minimax"
        task.parked_reason = "the minimax account is out of quota for now"
        task.parked_at = 1_793_266_335.0
        self.store.save(task)
        return task

    def test_the_marker_is_off_a_job_that_is_not_parked(self) -> None:
        """The record must not contradict itself."""
        self._job_that_moved_on()
        asyncio.run(self.company._resume_parked_jobs(self.state, 1_793_266_400.0))
        after = self.store.get("8d350c8a")
        self.assertEqual(
            "", after.parked_provider,
            "the job is in %s and still claims to be waiting for a provider: "
            "the marker is a fact about a job that is PARKED, and this job "
            "is not parked" % after.state.value)
        self.assertEqual("", after.parked_reason,
                         "the stale reason must go with the stale marker")
        self.assertEqual(0.0, float(after.parked_at or 0.0),
                         "the stale timestamp must go with the stale marker")

    def test_the_job_itself_is_left_alone(self) -> None:
        """Only the MARKER is touched. The job keeps its state."""
        self._job_that_moved_on()
        asyncio.run(self.company._resume_parked_jobs(self.state, 1_793_266_400.0))
        after = self.store.get("8d350c8a")
        self.assertEqual(
            TaskState.QC_REVIEW, after.state,
            "the watchdog changed a job that was not parked: %s"
            % after.state.value)
        self.assertEqual(
            0, len(self.bus.published),
            "the watchdog woke a job that was not parked")

    def test_a_job_with_no_marker_is_not_touched(self) -> None:
        """The old case must keep working: a clean job stays clean."""
        task = Task.new("a clean job", spec={}, created_by="OWNER")
        task.id = "clean"
        task.transition(TaskState.IN_PROGRESS, by="kernel", force=True)
        self.store.save(task)
        asyncio.run(self.company._resume_parked_jobs(self.state, 1_793_266_400.0))
        after = self.store.get("clean")
        self.assertEqual(TaskState.IN_PROGRESS, after.state)
        self.assertEqual("", after.parked_provider)
        self.assertEqual(0, len(self.bus.published))


if __name__ == "__main__":
    unittest.main()
