"""THE REVIEWER MUST BE ABLE TO RULE ON THE DELIVERABLE (v2.2.385).

Found LIVE, 2026-12-01, on the operator's own Northwind Labs job
(``48f3ba8f``), round 3, measured on the deployed v2.2.384 build.

THE DEFECT
----------

The crew wrote a CORRECT ``data/fetcher.py``: it read Yahoo's answer
where Yahoo puts it (``chart.result[0].meta``), and the kernel's own
endpoint check answered **200 with a real price**. The reviewer
REFUSED to rule on it, for two reasons, and neither was about the work:

    1. THE FILE ARRIVED CUT.  "Deliverable truncated: the request
       carried only 7245 of 16858 characters of data/fetcher.py (cut at
       the body of `_request_json`)".

       The review request is trimmed to the provider's window before it
       goes on the wire, and the window was computed with the kernel's
       own GUESS at how many characters a token is (2.0). The provider
       had said, in the same session, that 120,000 characters were
       24,056 tokens -- 5.0 characters a token -- and it reports the
       token count of every request it takes. The kernel did not
       listen.

    2. THE REVIEWER WAS GIVEN TWO CONTRACTS.  "_extract_quote reads
       from payload["chart"]["result"][0]["meta"], but requirement
       Must-have 1 requires nesting under
       .get("quoteResponse", {}).get("result")[0]["meta"]".

       The requirement was the CREW's own note about the bug the
       customer had just described. The reviewer failed the file for
       following the CUSTOMER.

THE RULE
--------

**The reviewer must be able to rule on the deliverable.**

* The room the reviewer has is the PROVIDER's room, and the provider
  counts its own tokens: the ratio is measured, not guessed.
* The customer's change is the contract for the file it names, and a
  requirement that names a thing the customer forbade is stale: it is
  not carried as a requirement.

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

#: The CREW's own requirement about the file -- the stale one.
STALE_REQUIREMENT = (
    "Must-have 1: `_extract_quote` reads from the documented Yahoo endpoint "
    "`/v8/finance/chart/{symbol}` and extracts the price with "
    "`.get(\"quoteResponse\", {}).get(\"result\")[0][\"meta\"]`."
)

#: A requirement the customer did NOT contradict. It must survive.
KEPT_REQUIREMENT = (
    "Must-have 2: every entry returned by fetch_quotes includes a "
    "\"symbol\" key."
)


class TestTheReaderOfWhatTheCustomerForbids(unittest.TestCase):
    """WHAT DID THE CUSTOMER SAY MUST NOT BE THERE?"""

    def setUp(self) -> None:
        try:
            from agentkernel import changes as change_contract
        except Exception:  # noqa: BLE001 -- the module does not exist yet
            change_contract = None
        self.changes = change_contract

    def _require(self):
        self.assertIsNotNone(
            self.changes,
            "the kernel needs ONE reader of what the customer forbade: "
            "without it a revision carries a requirement that says the "
            "opposite of the customer's own change")
        return self.changes

    def test_the_reader_finds_the_forbidden_term(self) -> None:
        """THE LIVE CASE."""
        changes = self._require()
        self.assertTrue(
            hasattr(changes, "the_terms_the_customer_forbids"),
            "the kernel needs ONE reader of what the customer forbade: "
            "without it a revision carries a requirement that says the "
            "opposite of the customer's own change")
        terms = changes.the_terms_the_customer_forbids(CUSTOMER_TEXT)
        self.assertIn("quoteResponse", terms,
                      "the customer said not to look for it: %r" % terms)
        self.assertIn("quoteSummary", terms,
                      "the customer said not to look for it either: %r"
                      % terms)

    def test_the_reader_ignores_a_path_in_prose(self) -> None:
        """THE NARROW. A path the customer names is not a forbidden thing."""
        changes = self._require()
        self.assertTrue(
            hasattr(changes, "the_terms_the_customer_forbids"),
            "the kernel needs ONE reader of what the customer forbade: "
            "without it a revision carries a requirement that says the "
            "opposite of the customer's own change")
        terms = changes.the_terms_the_customer_forbids(
            "data/fetcher.py is wrong. The endpoint /api/quote/{symbol} "
            "answers 422.")
        self.assertEqual([], terms,
                         "a path in prose and a file name are not things the "
                         "customer forbade: %r" % terms)


class TestTheRevisionCarriesOneContract(unittest.TestCase):
    """THE CUSTOMER'S CHANGE SUPERSEDES THE REQUIREMENT IT CONTRADICTS."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.addCleanup(self._restore_env)
        self.cid = "co-v2385"
        self.base = self.root / "companies" / self.cid
        self.base.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(self.base / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.bus.set_task_store(self.store)
        self.task = Task.new(
            "Create a stock dashboard using yahoo finance data",
            spec={"brief": STOCK_BRIEF}, created_by="OWNER")
        self.store.save(self.task)
        self.fetcher = Subtask.new(
            parent_id=self.task.id, assigned_to="Engineer",
            title="write data/fetcher.py",
            spec={"brief": STOCK_BRIEF,
                  "output_path": "jobs/%s/data/fetcher.py" % self.task.id,
                  "requirements": [STALE_REQUIREMENT, KEPT_REQUIREMENT]})
        self.fetcher.deliverable_path = "jobs/%s/data/fetcher.py" % self.task.id
        self.fetcher.state = SubtaskState.PASSED
        self.store.save_subtask(self.fetcher)
        # A change request is against a FINISHED job.
        self.task.transition(TaskState.IN_PROGRESS, by="CEO")
        self.task.transition(TaskState.DELIVERED, by="CEO")
        self.store.save(self.task)

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self.tmp.cleanup()

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _open(self, text: str = CUSTOMER_TEXT, target: str = "data/fetcher.py"):
        from agentkernel.changes import open_change_request
        inbox = self.bus.subscribe("Engineer")
        result = asyncio.run(open_change_request(
            company_id=self.cid, task_id=self.task.id, text=text,
            target=target, tasks=self.store, bus=self.bus))
        msgs = []
        while True:
            try:
                msgs.append(inbox.get_nowait())
            except Exception:  # noqa: BLE001
                break
        self.assertTrue(msgs, "the worker was never dispatched")
        return result

    def test_the_stale_requirement_is_not_carried(self) -> None:
        """THE LIVE CASE. The reviewer must not be given two contracts."""
        result = self._open()
        self.assertNotIn("error", result, result)
        rev = self.store.get_subtask(result["subtask_id"])
        requirements = rev.spec.get("requirements") or []
        joined = " ".join(str(r) for r in requirements)
        self.assertNotIn(
            "quoteResponse", joined,
            "the requirement that says to read quoteResponse is the crew's "
            "own note about the bug the customer just described, and the "
            "customer said not to do it: %r" % requirements)
        self.assertIn(
            "symbol", joined,
            "the requirements the customer did NOT contradict stay: %r"
            % requirements)

    def test_the_superseded_requirement_is_shown_as_stale(self) -> None:
        """NOT SILENTLY DROPPED. The reviewer is told what was set aside."""
        result = self._open()
        rev = self.store.get_subtask(result["subtask_id"])
        from agentkernel.changes import the_review_brief
        brief = the_review_brief(rev.spec)
        self.assertIn("SUPERSEDED", brief,
                      "the reviewer is told what was set aside: %r"
                      % brief[:400])
        self.assertIn("the customer's change above wins", brief.lower(),
                      "the reviewer is told which contract wins: %r"
                      % brief[:400])

    def test_a_change_that_forbids_nothing_drops_nothing(self) -> None:
        """THE KEPT INVARIANT."""
        result = self._open(
            text="server/main.py should answer GET /api/quote/AAPL with 200.",
            target="server/main.py")
        rev = self.store.get_subtask(result["subtask_id"])
        self.assertEqual(
            [], list(rev.spec.get("requirements_superseded_by_the_change")
                     or []),
            "nothing was set aside: the change forbade nothing")


class TestTheRoomIsTheProvidersRoom(unittest.TestCase):
    """THE PROVIDER COUNTS ITS OWN TOKENS. THE KERNEL LISTENS."""

    def setUp(self) -> None:
        from agentkernel import context_budget
        self.budget = context_budget
        self.model = "custom:ternary-bonsai-2.5-27b"
        self._old = os.environ.get("CUSTOM_CONTEXT_TOKENS")
        os.environ["CUSTOM_CONTEXT_TOKENS"] = "16384"
        self.addCleanup(self._restore)
        self.budget.forget_provider_window(self.model)

    def tearDown(self) -> None:
        self.budget.forget_provider_window(self.model)

    def _restore(self) -> None:
        if self._old is None:
            os.environ.pop("CUSTOM_CONTEXT_TOKENS", None)
        else:
            os.environ["CUSTOM_CONTEXT_TOKENS"] = self._old

    def test_the_learned_ratio_grows_the_room(self) -> None:
        """THE MEASUREMENT. The provider said 24,056 tokens for 120,000
        characters: 5.0 characters a token, not the kernel's guess of
        2.0."""
        before = self.budget.prompt_char_budget(self.model)
        self.assertTrue(
            hasattr(self.budget, "remember_provider_ratio"),
            "the kernel has to LEARN the ratio: the provider reports the "
            "token count of every request it takes, and the kernel's own "
            "guess costs half the window")
        self.budget.remember_provider_ratio(self.model, 120000, 24056)
        after = self.budget.prompt_char_budget(self.model)
        self.assertGreater(
            after, before,
            "the room the reviewer has must grow when the provider says how "
            "it counts: before %d, after %d" % (before, after))

    def test_the_densest_text_wins(self) -> None:
        """THE SAFE ESTIMATE. Fewer characters per token means MORE
        tokens for the same text."""
        self.assertTrue(
            hasattr(self.budget, "remember_provider_ratio"),
            "the kernel has to LEARN the ratio: the provider reports the "
            "token count of every request it takes, and the kernel's own "
            "guess costs half the window")
        self.budget.remember_provider_ratio(self.model, 120000, 24056)
        self.budget.remember_provider_ratio(self.model, 1000, 500)
        chars = self.budget.prompt_char_budget(self.model)
        self.assertLessEqual(
            chars, 16384 * 0.85 * 2.0,
            "the estimate must be the DENSEST text seen, or the provider "
            "refuses the request: %d" % chars)


if __name__ == "__main__":
    unittest.main()
