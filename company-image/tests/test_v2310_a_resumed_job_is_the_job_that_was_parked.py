"""v2.2.310: A RESUMED JOB IS THE JOB THAT WAS PARKED, NOT A NEW JOB.

Live proof -- the customer's own LumiGreet job (44c4247c), measured on
the deployed v2.2.308 build, 2026-11-21:

    2026-11-22 00:21:42 parked-resume: task 44c4247c resumed -- the
                 provider answered again
    2026-11-22 00:23:34 auto-deliver: task 44c4247c is still submitted --
                 the plan has not been submitted, so nothing in the job
                 folder is a deliverable yet; skipping

The provider's window had closed with the job IN PROGRESS and twenty
pieces running. The resume put the job back to "submitted" -- the state
of a job that has never started -- and woke the CEO with the brief. So:

* the delivery gate skipped the job for the rest of its life ("the plan
  has not been submitted"), and the job could never ship;
* the twenty pieces that were running were never re-dispatched, so
  nobody worked them: every agent sat in "inbox timeout (qsize=0)"
  while the job held fifteen of its twenty-eight files;
* the CEO, woken every ninety seconds by the submitted-job watchdog,
  tried to plan the job again and could not: the plan was locked.

The job could neither ship nor finish. That is the defect this file
proves the fix for.

THE RULE

    A park is a PAUSE, not a restart. The job comes back to the state
    the park interrupted, and the work that was in flight is re-notified
    -- the same re-notify a boot does.

Three things are proved here:

* the job comes back to the state the park interrupted (the kernel
  records it: ``Task.parked_from_state``);
* the pieces that were in flight are re-notified -- the workers get
  their assignments back and the QC gets its requests back;
* the CEO is NOT woken into a SECOND plan for a job that already has
  one.

And the case that must not change: a job parked with NO work in flight
was waiting for the CEO, so it still goes back to "submitted" and the
CEO is still woken with the brief. That is v2.2.145's promise, and it
is proved here too.

The watchdog is exercised through the REAL company module -- loaded
from its file the way the container loads it -- and the REAL task
store. Nothing above the bus is faked.
"""
from __future__ import annotations

import asyncio
import importlib.util
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "agentkernel"))

from agentkernel.model_client import DEAD_PROVIDERS  # noqa: E402
from agentkernel.task import SubtaskState, TaskState  # noqa: E402
from agentkernel.task_store import Subtask, Task, TaskStore  # noqa: E402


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
        self.crutch_counters: dict[str, int] = {}

    async def publish(self, message) -> None:
        self.published.append(message)


class _StubState:
    """The slice of the company state the watchdog touches."""

    def __init__(self, tasks: TaskStore, bus: _StubBus) -> None:
        self.tasks = tasks
        self.bus = bus


class TestTheResumedJobIsTheJobThatWasParked(unittest.TestCase):
    """The company runtime's half of v2.2.310."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.company = _load_company()
        self.store = TaskStore(Path(self.tmp.name) / "tasks.json")
        self.bus = _StubBus()
        self.state = _StubState(self.store, self.bus)
        DEAD_PROVIDERS.clear()
        self.addCleanup(DEAD_PROVIDERS.clear)

    # ---- the job and its pieces

    def _parked_job(self, pre_park_state: TaskState = TaskState.IN_PROGRESS,
                    deadline_in: float = 3600.0) -> Task:
        """A job parked on a provider limit, with a live deadline."""
        task = Task.new("the web app", spec={"text": "build it"},
                        created_by="OWNER")
        task.id = "t1"
        task.deadline_at = 1_000_000.0 + deadline_in
        task.transition(pre_park_state, by="kernel", note="working",
                        force=True)
        # v2.2.310. The kernel records where the park interrupted the
        # job. On the pre-v2.2.310 tree this attribute does not exist;
        # setting it is harmless (a dataclass without __slots__ takes
        # any attribute) and the checks below still fail on ASSERTIONS.
        task.parked_from_state = pre_park_state.value
        task.transition(TaskState.PARKED, by="kernel", note="out of quota")
        task.parked_provider = "minimax"
        task.parked_reason = "the minimax account is out of quota for now"
        task.parked_at = 1_000_000.0
        self.store.save(task)
        return task

    def _piece(self, state: SubtaskState, file: str = "backend/src/db.ts",
               role: str = "Programmer") -> Subtask:
        now = time.time()
        sub = Subtask(
            id=f"p-{file}-{state.value}",
            parent_id="t1",
            assigned_to=role,
            title=f"write {file}",
            spec={"output_path": f"jobs/t1/{file}",
                  "assignment": f"write {file}"},
            state=state,
            created_at=now,
            updated_at=now,
            deliverable_path=f"jobs/t1/{file}",
        )
        self.store.save_subtask(sub)
        return sub

    def _the_provider_answers_again(self) -> None:
        """The provider's window reset. The registry drops the episode."""
        DEAD_PROVIDERS.mark("minimax", "MiniMax-M3", "out of quota", 402,
                            verdict="periodic")
        DEAD_PROVIDERS.resolve("minimax")

    def _resume(self) -> None:
        asyncio.run(self.company._resume_parked_jobs(self.state, 1_000_060.0))

    def _messages_to(self, role: str) -> list:
        return [m for m in self.bus.published
                if str(getattr(m, "to_role", "")) == role]

    # ---- the fix

    def test_the_job_comes_back_to_the_state_the_park_interrupted(self) -> None:
        """THE PARK IS A PAUSE.

        The job was in QC when the provider's window closed. It comes
        back to QC -- not to "submitted", which is the state of a job
        that has never started and a state the delivery gate skips for
        ever.
        """
        self._parked_job(TaskState.QC_REVIEW)
        self._piece(SubtaskState.RUNNING)
        self._the_provider_answers_again()
        self._resume()
        task = self.store.get("t1")
        self.assertEqual(
            task.state, TaskState.QC_REVIEW,
            f"the job did not come back to the state the park interrupted: "
            f"{task.state}",
        )

    def test_the_work_that_was_in_flight_is_re_dispatched(self) -> None:
        """The worker gets its assignment back.

        The piece was RUNNING when the provider refused, so the worker
        was left holding a job nobody would ever pick up again: the
        deliverable is not on disk, the piece is not READY (so the
        harness does not dispatch it), and the QC has no request.
        """
        self._parked_job(TaskState.IN_PROGRESS)
        piece = self._piece(SubtaskState.RUNNING, file="backend/src/worker.ts")
        self._the_provider_answers_again()
        self._resume()
        to_worker = self._messages_to("Programmer")
        self.assertEqual(
            len(to_worker), 1,
            f"the worker was not given its work back: "
            f"{len(to_worker)} message(s)",
        )
        body = getattr(to_worker[0], "body", {}) or {}
        self.assertEqual(
            body.get("subtask_id"), piece.id,
            "the message the worker got is not about its piece",
        )

    def test_the_qc_gets_its_request_back(self) -> None:
        """A piece in QC was waiting for a verdict that could not come.

        The QC's inbox is in memory, so the park (and any restart) lost
        the request. The piece waited for ever.
        """
        self._parked_job(TaskState.IN_PROGRESS)
        self._piece(SubtaskState.IN_QC, file="backend/src/scheduler.ts")
        self._the_provider_answers_again()
        self._resume()
        to_qc = self._messages_to("QC")
        self.assertEqual(
            len(to_qc), 1,
            f"the QC was not given its request back: {len(to_qc)} message(s)",
        )

    def test_the_ceo_is_not_woken_into_a_second_plan(self) -> None:
        """THE JOB IS NOT A NEW JOB.

        The CEO starts a job that has no plan. This job HAS a plan, and
        it is fifteen files deep. Waking the CEO starts a second plan
        for it -- and the CEO cannot do it, because the plan is locked.
        The work is then done twice.
        """
        self._parked_job(TaskState.IN_PROGRESS)
        self._piece(SubtaskState.RUNNING)
        self._the_provider_answers_again()
        self._resume()
        self.assertEqual(
            len(self._messages_to("CEO")), 0,
            "the CEO was woken for a job that already has a plan",
        )

    def test_a_job_with_work_in_flight_is_not_woken_as_a_new_job(self) -> None:
        """The boot case: the state says "never started", the pieces say
        otherwise.

        The state is the label; the pieces are the truth. A job whose
        pieces are in flight is IN PROGRESS, and it is not woken as a
        brand-new job.
        """
        job = Task.new("the web app", spec={"text": "build it"},
                       created_by="OWNER")
        job.id = "t1"
        job.deadline_at = 1_000_000.0 + 3600.0
        self.store.save(job)
        self._piece(SubtaskState.RUNNING)
        healed = asyncio.run(
            self.company._heal_a_job_with_work_in_flight(self.state))
        self.assertEqual(
            healed, 1,
            f"the stranded job was not healed: {healed} job(s)",
        )
        task = self.store.get("t1")
        self.assertEqual(
            task.state, TaskState.IN_PROGRESS,
            f"a job with work in flight is still {task.state}",
        )

    # ---- the old case, which must NOT change

    def test_a_parked_job_with_no_plan_still_wakes_the_ceo(self) -> None:
        """v2.2.145's promise, unchanged.

        A job with NO plan was waiting for the CEO: it never started,
        so the CEO is the one who starts it. It goes back to "submitted"
        and the CEO is woken with the brief.
        """
        self._parked_job(TaskState.SUBMITTED)
        self._the_provider_answers_again()
        self._resume()
        task = self.store.get("t1")
        self.assertEqual(
            task.state, TaskState.SUBMITTED,
            f"the job did not go back to submitted: {task.state}",
        )
        self.assertEqual(
            len(self._messages_to("CEO")), 1,
            "the CEO was not woken for the resumed job",
        )
        body = getattr(self.bus.published[0], "body", {}) or {}
        self.assertTrue(body.get("resumed_from_park"),
                        "the wake-up does not say the job was resumed")

    def test_a_job_with_a_plan_is_not_woken_into_a_second_plan(self) -> None:
        """The job HAS a plan, so the CEO is not needed.

        Every piece of this job is done, and none of them is in flight:
        the delivery gate and the QC take it from here. Waking the CEO
        would start a second plan for a job that already has one.
        """
        self._parked_job(TaskState.IN_PROGRESS)
        self._piece(SubtaskState.PASSED, file="backend/src/db.ts")
        self._the_provider_answers_again()
        self._resume()
        task = self.store.get("t1")
        self.assertEqual(
            task.state, TaskState.IN_PROGRESS,
            f"the job did not come back to the state the park interrupted: "
            f"{task.state}",
        )
        self.assertEqual(
            len(self._messages_to("CEO")), 0,
            "the CEO was woken for a job that already has a plan",
        )

    def test_a_parked_job_waits_while_the_provider_is_blocked(self) -> None:
        """The window is still closed. The job waits, and nothing is sent.

        This is the "stop forcing requests" half of the rule: while the
        provider is blocked, the job must not be woken, because waking
        it would put a request on the wire for an account that has
        already refused.
        """
        self._parked_job(TaskState.IN_PROGRESS)
        self._piece(SubtaskState.RUNNING)
        DEAD_PROVIDERS.mark("minimax", "MiniMax-M3", "out of quota", 402,
                            verdict="periodic")
        self._resume()
        task = self.store.get("t1")
        self.assertEqual(
            task.state, TaskState.PARKED,
            f"the job was woken while the provider was still blocked: "
            f"{task.state}",
        )
        self.assertEqual(
            len(self.bus.published), 0,
            "the job was woken while the provider was still blocked",
        )


if __name__ == "__main__":
    unittest.main()
