"""A CHANGE REQUEST IS A NEW ATTEMPT (v2.2.388).

Found LIVE, 2026-12-01, on the operator's own Northwind Labs job
(``48f3ba8f``), round 3, measured on the deployed v2.2.387 build.

THE DEFECT
----------

A job that spends its re-plan cap is FAILED with the truth -- that is
the whole point of the cap (v2.2.290). The customer then asks for a
change, the job comes back to life, and the crew does the work again.

But the RE-PLAN COUNTER was still spent. The counter belongs to the
ATTEMPT (v2.2.299), and a change request IS a new attempt -- yet
``open_change_request`` never reset it. So the NEXT failure of a piece
produced NO ask at all: the gate found the count past the cap, so it
asked nothing and failed nothing.

Live proof, from the company's own log, 2026-12-01:

    09:51:58  asked the COO to re-plan it (ask 1 of 3)
    09:57:00  asked the COO to re-plan it (ask 2 of 3)
    10:02:02  asked the COO to re-plan it (ask 3 of 3)

and after the change request brought the job back to life there was no
fourth ask -- and no fourth failure either. The job was ALIVE and MUTE:
it could not ship (the piece was still owed) and it could not be asked
about (the count was past the cap).

THE RULE
--------

1. **A CHANGE REQUEST IS A NEW ATTEMPT.** It starts the re-plan counter
   from zero again, exactly as the customer's resume does.
2. **A SPENT COUNTER MUST NOT MAKE A LIVE JOB MUTE.** A job that is
   alive, quiet, and still owes a failed piece ENDS IN A STATE -- with
   the truth in a note -- instead of sitting there for ever.
3. **THE MARKERS ARE WORDS.** "nothing" is not "not", so the key the
   customer was telling the crew to USE is not a key the customer
   forbade.

These tests fail on the old tree on the ASSERTION.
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

#: The customer's brief, verbatim from the live job.
STOCK_BRIEF = (
    "Build a stock dashboard web app. It must have: a Python data layer "
    "(data/fetcher.py) that pulls quotes from the Yahoo Finance API; a "
    "FastAPI server (server/main.py) that serves them; a browser front end "
    "(frontend/index.html) that draws a price chart; a static stylesheet "
    "(frontend/styles.css); a test suite (tests/test_fetcher.py) that checks "
    "the fetcher against recorded fixtures; and a packaging script "
    "(packaging/build.py) that produces the release archive."
)

#: The customer's change, in the words the customer used.
CUSTOMER_TEXT = (
    "data/fetcher.py is still wrong. GET /api/quote/AAPL must answer 200 "
    "with a real price, and right now it answers 422 with \"no valid "
    "quote\".\n\n"
    "Yahoo puts the price where the chart endpoint puts it: the response "
    "is {\"chart\": {\"result\": [{\"meta\": {\"regularMarketPrice\": ...}}]}}. "
    "The price is at chart.result[0].meta.regularMarketPrice. Do not look "
    "for \"quoteResponse\" anywhere in the data layer, and do not look for "
    "\"quoteSummary\" either."
)

#: THE LIVE WORDS. The first sentence TELLS the crew which key to use.
#: The second one FORBIDS the key the old code was reading.
THE_LIVE_TEXT = (
    "Reading chart.result[0].regularMarketPrice finds nothing, because the "
    "number is one level deeper, under the \"meta\" key. Do not look for "
    "\"quoteResponse\" anywhere in the data layer."
)

#: A requirement the customer did NOT contradict. It must survive.
KEPT_REQUIREMENT = (
    "Must-have 2: every entry returned by fetch_quotes includes a "
    "\"symbol\" key."
)


class _CompanyCase(unittest.TestCase):
    """A company with a job, a store and a bus."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.addCleanup(self._restore_env)
        self.cid = "co-v2388"
        self.base = self.root / "companies" / self.cid
        self.base.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(self.base / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.bus.set_task_store(self.store)

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        self.tmp.cleanup()

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _a_job(self, state: TaskState = TaskState.DELIVERED) -> Task:
        task = Task.new(
            "Create a stock dashboard using yahoo finance data",
            spec={"brief": STOCK_BRIEF}, created_by="OWNER")
        self.store.save(task)
        task.transition(TaskState.IN_PROGRESS, by="CEO")
        task.transition(state, by="CEO")
        self.store.save(task)
        return task

    def _a_piece(self, task: Task, state: SubtaskState,
                 path: str = "data/fetcher.py") -> Subtask:
        piece = Subtask.new(
            parent_id=task.id, assigned_to="Engineer",
            title="write %s" % path,
            spec={"brief": STOCK_BRIEF,
                  "output_path": "jobs/%s/%s" % (task.id, path),
                  "requirements": [KEPT_REQUIREMENT]})
        piece.deliverable_path = "jobs/%s/%s" % (task.id, path)
        piece.state = state
        self.store.save_subtask(piece)
        return piece


class TestAChangeRequestIsANewAttempt(_CompanyCase):
    """THE CUSTOMER ASKED FOR THE WORK TO BE DONE AGAIN."""

    def setUp(self) -> None:
        super().setUp()
        self.task = self._a_job(TaskState.DELIVERED)
        self._a_piece(self.task, SubtaskState.PASSED)

    def _open(self, text: str = CUSTOMER_TEXT, target: str = "data/fetcher.py"):
        from agentkernel.changes import open_change_request
        inbox = self.bus.subscribe("Engineer")
        result = asyncio.run(open_change_request(
            company_id=self.cid, task_id=self.task.id, text=text,
            target=target, tasks=self.store, bus=self.bus))
        while True:
            try:
                inbox.get_nowait()
            except Exception:  # noqa: BLE001
                break
        return result

    def test_the_replan_asks_start_again(self) -> None:
        """THE LIVE CASE. The cap was spent; the customer asked for a
        change; the job is alive again -- so the asks are counted from
        zero again."""
        self.bus._replan_asked[self.task.id] = 99
        result = self._open()
        self.assertNotIn("error", result, result)
        self.assertEqual(
            0, int(self.bus._replan_asked.get(self.task.id, -1)),
            "a change request IS a new attempt: the re-plan asks of the NEW "
            "attempt are counted from zero again, and not from the count "
            "the dead attempt spent: %r" % (self.bus._replan_asked,))

    def test_the_job_is_alive_and_the_change_is_on_its_way(self) -> None:
        """THE KEPT INVARIANT. The change still reaches the crew."""
        result = self._open()
        self.assertNotIn("error", result, result)
        task = self.store.get(self.task.id)
        self.assertNotIn(
            task.state, TaskState.terminal(),
            "the customer asked for a change, so the job is alive again: %r"
            % (task.state,))

    def test_another_jobs_count_is_untouched(self) -> None:
        """THE NARROW. The reset is the JOB's own."""
        self.bus._replan_asked[self.task.id] = 99
        self.bus._replan_asked["some-other-job"] = 2
        self._open()
        self.assertEqual(
            2, int(self.bus._replan_asked.get("some-other-job", -1)),
            "one job's new attempt must not spend another job's count: %r"
            % (self.bus._replan_asked,))

    def test_a_change_request_clears_the_give_up(self) -> None:
        """THE ATTEMPT OWNS THE GIVE-UP (v2.2.299).

        The kernel gives up on a job once per attempt. A change request
        is a new attempt, so the customer gets to try again.
        """
        self.assertTrue(
            hasattr(self.bus, "_replan_give_up"),
            "the kernel needs ONE marker of the give-up, so a job is not "
            "given up on for ever")
        self.bus._replan_asked[self.task.id] = 99
        self.bus._replan_give_up[self.task.id] = True
        self._open()
        self.assertFalse(
            self.bus._replan_give_up.get(self.task.id, False),
            "a change request IS a new attempt, so the give-up is cleared "
            "with it: %r" % (self.bus._replan_give_up,))


class TestASpentCounterMakesNoLiveJobMute(_CompanyCase):
    """A LIVE JOB WITH A SPENT COUNTER MUST END IN A STATE."""

    def setUp(self) -> None:
        super().setUp()
        self.task = self._a_job(TaskState.IN_PROGRESS)
        self.piece = self._a_piece(self.task, SubtaskState.FAILED)

    def _ask(self) -> None:
        asyncio.run(
            self.bus._request_a_replan_for_failed_pieces(self.task.id))

    def test_the_job_ends_in_a_state(self) -> None:
        """THE LIVE CASE. The count is past the cap, the job is alive, it
        is quiet, and it still owes a failed piece. It must END."""
        self.bus._replan_asked[self.task.id] = 99
        self._ask()
        task = self.store.get(self.task.id)
        self.assertIn(
            task.state, TaskState.terminal(),
            "a job that is alive, quiet and still owes a failed piece must "
            "END IN A STATE -- with the truth in a note -- and not sit "
            "there mute for ever: %r" % (task.state,))

    def test_a_job_with_nothing_failed_is_left_alone(self) -> None:
        """THE NARROW. A working job is not given up on."""
        self.piece.state = SubtaskState.PASSED
        self.store.save_subtask(self.piece)
        self.bus._replan_asked[self.task.id] = 99
        self._ask()
        task = self.store.get(self.task.id)
        self.assertNotIn(
            task.state, TaskState.terminal(),
            "a job with nothing failed is a working job: %r" % (task.state,))

    def test_a_job_with_a_worker_still_working_is_left_alone(self) -> None:
        """THE NARROW. The ask waits for the job to be QUIET, and so does
        the giving-up."""
        running = self._a_piece(self.task, SubtaskState.RUNNING,
                                path="server/main.py")
        self.bus._replan_asked[self.task.id] = 99
        self._ask()
        task = self.store.get(self.task.id)
        self.assertNotIn(
            task.state, TaskState.terminal(),
            "a job whose worker is still writing is not a job to be given up "
            "on: %r" % (task.state,))
        self.assertIsNotNone(running)

    def test_a_job_already_given_up_on_is_not_given_up_on_again(self) -> None:
        """THE KEPT INVARIANT (v2.2.290). The cap ends a job ONCE."""
        gave_up: list = []

        async def _capture(task_id):
            gave_up.append(task_id)

        self.bus._fail_a_job_that_cannot_be_replanned = _capture
        self.bus._replan_asked[self.task.id] = 99
        self.assertTrue(
            hasattr(self.bus, "_replan_give_up"),
            "the kernel needs ONE marker of the give-up, so a job is not "
            "given up on for ever")
        self.bus._replan_give_up[self.task.id] = True
        self._ask()
        self.assertEqual(
            [], gave_up,
            "a job the kernel has already given up on must not be given up "
            "on for ever: %r" % (gave_up,))

    def test_a_new_attempt_clears_the_give_up(self) -> None:
        """THE ATTEMPT OWNS THE GIVE-UP (v2.2.299)."""
        from agentkernel.bus import _start_a_new_attempt
        self.bus._replan_asked[self.task.id] = 99
        self.assertTrue(
            hasattr(self.bus, "_replan_give_up"),
            "the kernel needs ONE marker of the give-up, so a job is not "
            "given up on for ever")
        self.bus._replan_give_up[self.task.id] = True
        _start_a_new_attempt(self.bus, self.task.id)
        self.assertFalse(
            self.bus._replan_give_up.get(self.task.id, False),
            "a new attempt clears the give-up, so the customer gets to try "
            "again: %r" % (self.bus._replan_give_up,))
        self.assertEqual(
            0, int(self.bus._replan_asked.get(self.task.id, -1)),
            "and the asks are counted from zero again: %r"
            % (self.bus._replan_asked,))


class TestTheMarkersAreWords(unittest.TestCase):
    """NOTHING IS NOT "NOT"."""

    def setUp(self) -> None:
        from agentkernel import changes as change_contract
        self.changes = change_contract

    def test_a_word_that_contains_a_marker_is_not_a_marker(self) -> None:
        """THE LIVE CASE. The customer TOLD the crew which key to use."""
        terms = self.changes.the_terms_the_customer_forbids(THE_LIVE_TEXT)
        self.assertNotIn(
            "meta", terms,
            "the customer told the crew to USE the \"meta\" key, and "
            "\"nothing\" is not \"not\": %r" % (terms,))
        self.assertIn(
            "quoteResponse", terms,
            "the customer really did forbid that one: %r" % (terms,))

    def test_a_contraction_is_a_marker(self) -> None:
        """THE NARROW, WIDENED. "cannot" negates."""
        terms = self.changes.the_terms_the_customer_forbids(
            'The data layer cannot read "quoteResponse" any more.')
        self.assertIn(
            "quoteResponse", terms,
            "\"cannot\" is a negation: %r" % (terms,))

    def test_a_real_negation_is_still_a_negation(self) -> None:
        """THE KEPT INVARIANT."""
        terms = self.changes.the_terms_the_customer_forbids(
            'Do not look for "quoteSummary" anywhere.')
        self.assertIn(
            "quoteSummary", terms,
            "the customer said not to: %r" % (terms,))

    def test_a_path_in_prose_is_not_a_forbidden_thing(self) -> None:
        """THE KEPT INVARIANT."""
        terms = self.changes.the_terms_the_customer_forbids(
            "data/fetcher.py is wrong. The endpoint /api/quote/{symbol} "
            "answers 422.")
        self.assertEqual([], terms,
                         "a path in prose and a file name are not things the "
                         "customer forbade: %r" % (terms,))


if __name__ == "__main__":
    unittest.main()
