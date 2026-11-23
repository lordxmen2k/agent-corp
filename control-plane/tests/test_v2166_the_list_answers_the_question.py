"""THE LIST ANSWERS THE QUESTION (v2.2.166).

v2.2.164 made the job list PINNED FIRST, then NEWEST FIRST BY CREATION,
because the customer creates a job and looks for it at the top of the
list. That fixed the question the customer asked.

The customer then asked for two more things, and both are in this
release:

* **ALL the jobs, listed by default.** The list was a page of twenty
  with the rest behind an archive button. A job you created has to be
  FINDABLE, not one page away.
* **A toggle to sort to OLDEST.** "Most recent" is one of the two ends
  of a list, and a person looking for something old wants the other end.
* **A SEARCH.** The customer remembers what they ASKED FOR, not what
  they titled the job. So the search matches the title AND the brief.

These tests fail on the old tree on the ASSERTION: the old endpoint
answered a different question, and the failure has to say which order it
got and which jobs matched.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

AUTH_ENV_VARS = (
    "AGENT_CORP_API_KEY",
    "AGENT_CORP_API_KEY_FILE",
    "AGENT_CORP_SECRETS_FILE",
    "AGENT_CORP_SECRETS_HOST",
)

_APP = None


def _the_app():
    """The control plane's app, imported once.

    The app is imported HERE and not at the top of the file, because its
    boot-time secrets loader exports whatever keys it finds in
    config/secrets.env into the environment. The tests have to control
    the environment AFTER that loader has run -- not during it.
    """
    global _APP
    if _APP is None:
        from app.main import app
        _APP = app
        for name in AUTH_ENV_VARS:
            os.environ.pop(name, None)
    return _APP


class TestTheListAnswersTheQuestion(unittest.TestCase):
    """The real control plane, on a throwaway database."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.data = Path(self.tmp.name)
        self._saved = {k: os.environ.get(k) for k in
                       ("AGENT_CORP_DATA", "AGENT_CORP_BOT_DB",
                        *AUTH_ENV_VARS)}
        os.environ["AGENT_CORP_DATA"] = str(self.data)
        os.environ["AGENT_CORP_BOT_DB"] = str(self.data / "bot.sqlite")
        for name in AUTH_ENV_VARS:
            os.environ.pop(name, None)
        self._reset_engines()
        self.addCleanup(self._restore_env)
        self.addCleanup(self._reset_engines)
        self.addCleanup(self.tmp.cleanup)

    def _restore_env(self) -> None:
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def _reset_engines(self) -> None:
        import app.bot_models as bm
        import app.db as db
        for mod in (bm, db):
            engine = getattr(mod, "_engine", None)
            if engine is not None:
                engine.dispose()
            for attr in ("_engine", "_bot_engine"):
                setattr(mod, attr, None)
            for attr in ("_SessionLocal", "_bot_SessionLocal"):
                setattr(mod, attr, None)
        db._ScopedSession = None

    def _client(self):
        from fastapi.testclient import TestClient
        return TestClient(_the_app())

    def _make(self, tid: str, created: float, updated: float,
              pinned: bool = False, title: str = "", brief: str = "") -> None:
        from app.bot_models import Thread, get_bot_session
        with get_bot_session() as s:
            s.add(Thread(id=tid, title=title or f"job {tid}", brief=brief,
                         assigned_bots=[], state="open",
                         created_at=created, updated_at=updated,
                         pinned=pinned))
            s.commit()

    def _ids(self, qs: str = "") -> list[str]:
        r = self._client().get(f"/api/v2/threads?limit=0{qs}")
        self.assertEqual(200, r.status_code, r.text[:300])
        return [t["id"] for t in r.json()["threads"]]

    # -- the ORDER toggle ------------------------------------------------

    def test_the_oldest_order_puts_the_oldest_first(self) -> None:
        """THE ASK: a toggle to sort to oldest."""
        self._make("t-old", 1000.0, 1000.0)
        self._make("t-new", 3000.0, 3000.0)
        self._make("t-mid", 2000.0, 2000.0)
        ids = self._ids("&order=oldest")
        self.assertEqual(
            ids[0], "t-old",
            "the oldest job must be first in the oldest order; got %r"
            % (ids[:4],))

    def test_the_newest_order_is_still_the_default(self) -> None:
        """The OLD case: the newest job is first without being asked."""
        self._make("t-old", 1000.0, 1000.0)
        self._make("t-new", 3000.0, 3000.0)
        ids = self._ids()
        self.assertEqual(ids[0], "t-new",
                         "the newest job must be first: %r" % (ids[:4],))

    def test_the_pin_does_not_outrank_the_date_and_time_in_the_oldest_order(
            self) -> None:
        """v2.2.332. The oldest order is the same rule from the other end.

        The pin is a tie-break between two jobs created in the same
        second -- it is not a rule that puts a month-old job above an
        hour-old one, and that holds at BOTH ends of the list.
        """
        self._make("t-pinned", 5000.0, 5000.0, pinned=True)
        self._make("t-old", 1000.0, 1000.0)
        ids = self._ids("&order=oldest")
        self.assertEqual(
            ids[0], "t-old",
            "the oldest job comes first in the oldest order: %r"
            % (ids[:4],))
        self.assertEqual(
            ids[1], "t-pinned",
            "the pinned job is the NEWEST of the two, so it comes next: %r"
            % (ids[:4],))

    def test_an_unknown_order_is_refused(self) -> None:
        """An order nobody recognises is a REFUSAL, not a silent fallback.

        A list that quietly sorts itself differently from what was asked
        for is the defect this whole rule exists to stop.
        """
        r = self._client().get("/api/v2/threads?limit=0&order=sideways")
        self.assertEqual(
            400, r.status_code,
            "an unknown order must be refused, not answered with some other "
            f"order: {r.status_code} {r.text[:200]}")

    # -- the SEARCH ------------------------------------------------------

    def test_the_search_finds_a_job_by_its_title(self) -> None:
        self._make("t-1", 1000.0, 1000.0, title="Tico Coffee brew calculator")
        self._make("t-2", 2000.0, 2000.0, title="PawPal re-engagement emails")
        ids = self._ids("&q=brew")
        self.assertEqual(ids, ["t-1"],
                         "the search must find the job by its title: %r"
                         % (ids,))

    def test_the_search_finds_a_job_by_its_brief(self) -> None:
        """The customer remembers what they ASKED FOR.

        The title is short and the brief is long, and the words they
        remember are usually in the brief.
        """
        self._make("t-1", 1000.0, 1000.0, title="Build the page",
                   brief="A Neuragreet social protocol with a 15 second "
                         "stream and a ratio dial.")
        self._make("t-2", 2000.0, 2000.0, title="Something else",
                   brief="A logo for a coffee roaster.")
        ids = self._ids("&q=ratio dial")
        self.assertEqual(ids, ["t-1"],
                         "the search must find the job by its brief: %r"
                         % (ids,))

    def test_the_search_does_not_care_about_case(self) -> None:
        self._make("t-1", 1000.0, 1000.0, title="Tico Coffee Brew Calculator")
        ids = self._ids("&q=brew")
        self.assertEqual(ids, ["t-1"],
                         "the search must not care about case: %r" % (ids,))

    def test_a_search_that_matches_nothing_returns_nothing(self) -> None:
        self._make("t-1", 1000.0, 1000.0, title="Tico Coffee brew calculator")
        ids = self._ids("&q=zzzz-nothing-matches-this")
        self.assertEqual(ids, [],
                         "a search that matches nothing must match nothing: "
                         "%r" % (ids,))

    def test_the_count_is_the_count_of_what_matched(self) -> None:
        """So the client can say '3 of 351' and mean it."""
        self._make("t-1", 1000.0, 1000.0, title="Tico Coffee brew calculator")
        self._make("t-2", 2000.0, 2000.0, title="Tico Coffee logo")
        self._make("t-3", 3000.0, 3000.0, title="Something else")
        r = self._client().get("/api/v2/threads?limit=0&q=coffee")
        self.assertEqual(200, r.status_code, r.text[:300])
        data = r.json()
        self.assertEqual(len(data["threads"]), 2,
                         "two jobs match 'coffee': %r"
                         % ([t["id"] for t in data["threads"]],))
        self.assertEqual(data["total"], 2,
                         "the total must be the count of what MATCHED, not "
                         "the count of everything: %r" % (data["total"],))

    # -- the WHOLE list --------------------------------------------------

    def test_the_whole_list_is_returned_by_default(self) -> None:
        """THE ASK: all the jobs, listed by default."""
        for i in range(40):
            self._make(f"t-{i:03d}", 1000.0 + i, 1000.0 + i)
        ids = self._ids()
        self.assertEqual(len(ids), 40,
                         "every job must be listed, not a page of twenty: "
                         "%d of 40" % len(ids))

    def test_the_list_still_carries_the_order_it_was_asked_for(self) -> None:
        """The client is told which order it got, so it can say so."""
        r = self._client().get("/api/v2/threads?limit=0&order=oldest")
        self.assertEqual(200, r.status_code, r.text[:300])
        self.assertEqual(r.json().get("order"), "oldest",
                         "the response must say which order it used: %r"
                         % (r.json().get("order"),))


if __name__ == "__main__":
    unittest.main()
