"""v2.2.145: a job parked on a provider limit resumes BY ITSELF.

The kernel half of this version is in ``agentkernel/tests/
test_v2145_periodic_limit.py``: a periodic refusal (HTTP 402, "The
Token Plan usage limit has been reached") PARKS the job instead of
ending it, because the owner's rule is that such a limit resets on its
own:

    "some providers have daily weekly and monthly limits so when
     requests are made if an api key comes back on its own then it
     should be fine to keep going keep that in mind."

Parking is only half the promise. The other half is this file: the
company runtime has to WAKE the job when the provider answers again,
and it has to END the job if the limit outlasts the work. A job that
is parked for ever is the exact defect v2.2.144 fixed for the
permanent case -- the customer would be left with a job that never
ends and never delivers.

So the watchdog has three jobs, and each one is proved here:

* while the provider is still blocked, the job stays parked and NO
  request goes on the wire;
* when the provider answers again, the job goes back to 'submitted'
  and the CEO is woken with the brief, so the work continues;
* when the job's DEADLINE passes while it is parked, the job ends with
  the reason.

The watchdog is exercised through the REAL company module -- loaded
from its file the way the container loads it -- and the REAL task
store. Nothing above the bus is faked.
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
from agentkernel.task_store import Task, TaskStore  # noqa: E402
from agentkernel.task import TaskState  # noqa: E402

#: The park state. v2.2.145 added it. On the pre-v2.2.145 tree this is
#: None and every check that needs it fails loudly -- which is the
#: point: the old tree has no way to park a job at all.
PARKED = getattr(TaskState, "PARKED", None)


def _load_company():
    """The company container's module, loaded the way the container runs it.

    It is loaded from its FILE, not as a package: the control plane's
    package is also called ``app``, and the company image's own ``app``
    package has no ``bot_models`` in it.
    """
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


class TestTheParkedJobResumes(unittest.TestCase):
    """The company runtime's half of v2.2.145."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.company = _load_company()
        self.store = TaskStore(Path(self.tmp.name) / "tasks.json")
        self.bus = _StubBus()
        self.state = _StubState(self.store, self.bus)
        DEAD_PROVIDERS.clear()
        self.addCleanup(DEAD_PROVIDERS.clear)

    def _parked_job(self, deadline_in: float = 3600.0) -> Task:
        """A job parked on a provider limit, with a live deadline."""
        task = Task.new("the press kit", spec={"text": "write it"},
                        created_by="OWNER")
        task.id = "t1"
        task.deadline_at = 1_000_000.0 + deadline_in
        task.transition(PARKED, by="kernel", note="out of quota")
        task.parked_provider = "minimax"
        task.parked_reason = "the minimax account is out of quota for now"
        task.parked_at = 1_000_000.0
        self.store.save(task)
        return task

    def _block_the_provider(self) -> None:
        """The provider is out of quota: the registry blocks it."""
        DEAD_PROVIDERS.mark("minimax", "MiniMax-M3", "out of quota", 402,
                            verdict="periodic")

    def test_a_parked_job_waits_while_the_provider_is_blocked(self) -> None:
        """The window is still closed. The job waits, and nothing is sent.

        This is the "stop forcing requests" half of the rule: while the
        provider is blocked, the job must not be woken, because waking
        it would put a request on the wire for an account that has
        already refused.
        """
        self._parked_job()
        self._block_the_provider()
        asyncio.run(self.company._resume_parked_jobs(self.state, 1_000_060.0))
        task = self.store.get("t1")
        self.assertEqual(
            task.state, PARKED,
            f"the job was woken while the provider was still blocked: "
            f"{task.state}",
        )
        self.assertEqual(
            len(self.bus.published), 0,
            "the job was woken while the provider was still blocked",
        )

    def test_a_parked_job_resumes_when_the_provider_answers_again(self) -> None:
        """The window reset. The job carries on.

        The signal is the provider really answering -- the registry
        drops the episode -- and not a timer. A timer is not evidence.
        """
        self._parked_job()
        self._block_the_provider()
        # The provider answers: the registry drops the episode.
        DEAD_PROVIDERS.resolve("minimax")
        asyncio.run(self.company._resume_parked_jobs(self.state, 1_000_060.0))
        task = self.store.get("t1")
        self.assertEqual(
            task.state, TaskState.SUBMITTED,
            f"the job did not resume: {task.state}",
        )
        self.assertEqual(
            task.parked_provider, "",
            "the job resumed but still claims to be waiting for a provider",
        )
        self.assertEqual(len(self.bus.published), 1,
                         "the CEO was not woken for the resumed job")
        wake = self.bus.published[0]
        self.assertEqual(getattr(wake, "to_role", ""), "CEO",
                         "the wake-up went to the wrong role")
        body = getattr(wake, "body", {}) or {}
        self.assertEqual(body.get("task_id"), "t1",
                         "the wake-up does not name the job")
        self.assertTrue(body.get("resumed_from_park"),
                        "the wake-up does not say the job was resumed")

    def test_a_parked_job_ends_when_its_deadline_passes(self) -> None:
        """A parked job is BOUNDED. It cannot live for ever.

        The limit outlasting the work ends the job, with the reason --
        a customer must never be left with a job that never ends.
        """
        task = self._parked_job()
        task.deadline_at = 1_000_000.0  # already past
        self.store.save(task)
        self._block_the_provider()
        asyncio.run(self.company._resume_parked_jobs(self.state, 1_000_060.0))
        ended = self.store.get("t1")
        self.assertEqual(
            ended.state, TaskState.FAILED,
            f"the job did not end when its deadline passed: {ended.state}",
        )
        notes = " ".join(str(n.get("text") or n) for n in (ended.notes or []))
        self.assertIn("deadline", notes.lower(),
                      f"the job did not say why it ended: {notes}")
        self.assertEqual(
            len(self.bus.published), 0,
            "a job that ended was also woken",
        )

    def test_a_job_that_is_not_parked_is_left_alone(self) -> None:
        """The watchdog only touches PARKED jobs.

        Every other state is somebody else's business: a job waiting
        for a customer, a job in progress, a job that shipped.
        """
        for state in (TaskState.SUBMITTED, TaskState.IN_PROGRESS,
                      TaskState.AWAITING_USER_APPROVAL, TaskState.DELIVERED):
            task = Task.new(f"job {state.value}", spec={}, created_by="OWNER")
            task.id = f"t-{state.value}"
            task.transition(state, by="kernel", note="x", force=True)
            task.parked_provider = "minimax"
            self.store.save(task)
        self._block_the_provider()
        asyncio.run(self.company._resume_parked_jobs(self.state, 1_000_060.0))
        self.assertEqual(
            len(self.bus.published), 0,
            "the watchdog woke a job that was not parked",
        )
        for state in (TaskState.SUBMITTED, TaskState.IN_PROGRESS,
                      TaskState.AWAITING_USER_APPROVAL, TaskState.DELIVERED):
            self.assertEqual(
                self.store.get(f"t-{state.value}").state, state,
                f"the watchdog changed a {state.value} job",
            )


if __name__ == "__main__":
    unittest.main()
