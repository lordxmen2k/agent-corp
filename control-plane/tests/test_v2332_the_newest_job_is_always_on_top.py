"""THE NEWEST JOB IS ALWAYS ON TOP (v2.2.332).

The customer looked at the DEPLOYED job list and said:

    "when it comes to the threads sorting the most recent jobs should
     always show on top so the 1h and 2h in order of date and time"

    "its easier to sort them by date and time descending that would
     work also"

The "1h and 2h" jobs were NOT at the top. Five jobs created THIRTY DAYS
EARLIER were, because they are PINNED: v2.2.177 had made the pin
outrank recency, and the customer had asked for that then. They have
now asked for the opposite, and the later instruction is the one the
product follows.

So the order is BY DATE AND TIME, DESCENDING: ``created_at`` is the
PRIMARY key, and the pin is a TIE-BREAK between two jobs created in the
same second -- not a rule that puts a month-old job above an hour-old
one.

The API's order is the order the PAGINATION is built on, so it has to be
the order the dashboard renders too -- otherwise page 1 holds one set of
jobs and the list renders another. That is what the v2.2.164 defect was,
and it is what the agreement test below guards.

These tests fail on the old tree on the ASSERTION: the old order was
correct by its own rules, so the failure has to say which job came
first.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# The API's own credential, off: the tests are about the ORDER, not
# about the auth, and a key on the machine would turn every call into a
# 401.
AUTH_ENV_VARS = (
    "AGENT_CORP_API_KEY",
    "AGENT_CORP_API_KEY_FILE",
    "AGENT_CORP_SECRETS_FILE",
    "AGENT_CORP_SECRETS_HOST",
)

_APP = None


def _the_app():
    """The control plane's app, imported once.

    The app is imported HERE and not at the top of the file, because
    its boot-time secrets loader exports whatever keys it finds in
    config/secrets.env into the environment. The tests have to control
    the environment AFTER that loader has run -- not during it -- or the
    machine this runs on decides what the endpoints say.
    """
    global _APP
    if _APP is None:
        from app.main import app
        _APP = app
        for name in AUTH_ENV_VARS:
            os.environ.pop(name, None)
    return _APP


class TestTheNewestJobIsAlwaysOnTop(unittest.TestCase):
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
              pinned: bool = False) -> None:
        from app.bot_models import Thread, get_bot_session
        with get_bot_session() as s:
            s.add(Thread(id=tid, title=f"job {tid}", brief="",
                         assigned_bots=[], state="open",
                         created_at=created, updated_at=updated,
                         pinned=pinned))
            s.commit()

    def _ids(self, query: str = "?limit=0") -> list[str]:
        r = self._client().get("/api/v2/threads" + query)
        self.assertEqual(200, r.status_code, r.text[:300])
        return [t["id"] for t in r.json()["threads"]]

    def _threads(self, query: str = "?limit=0") -> list[dict]:
        r = self._client().get("/api/v2/threads" + query)
        self.assertEqual(200, r.status_code, r.text[:300])
        return r.json()["threads"]

    def _the_dashboard_order(self, threads: list[dict]) -> list[str]:
        """The order the DASHBOARD renders.

        This is ``orderThreads`` from the dashboard, in Python: BY DATE
        AND TIME (newest first), with the PIN as a tie-break between two
        jobs created in the same second, and the moving job first on a
        tie. The API has to agree with it -- the API's order is the
        order the PAGINATION is built on, so page 1 holds one set of jobs
        and the list renders another if the two disagree.
        """
        return [t["id"] for t in sorted(
            threads,
            key=lambda t: (t.get("created_at") or 0,
                           1 if t.get("pinned") else 0,
                           t.get("updated_at") or 0),
            reverse=True)]

    # -- the rule --------------------------------------------------------

    def test_a_pinned_job_does_not_outrank_a_newer_job(self) -> None:
        """THE LIVE CASE. Five month-old pinned jobs sat at the top."""
        self._make("t-pinned-old", 1000.0, 1000.0, pinned=True)
        self._make("t-an-hour-old", 9000.0, 9000.0)
        ids = self._ids()
        self.assertEqual(
            ids[0], "t-an-hour-old",
            "the most recent job must be first: the pin does NOT outrank "
            "recency. Got %r" % (ids[:4],))
        self.assertEqual(
            ids[1], "t-pinned-old",
            "the pinned job comes next: %r" % (ids[:4],))

    def test_the_recent_jobs_are_in_date_and_time_order(self) -> None:
        """THE LIVE CASE. The '1h and 2h' jobs, in that order."""
        self._make("t-pinned-old", 1000.0, 1000.0, pinned=True)
        self._make("t-two-hours-old", 2000.0, 2000.0)
        self._make("t-an-hour-old", 3000.0, 3000.0)
        ids = self._ids()
        self.assertEqual(
            ids[:3],
            ["t-an-hour-old", "t-two-hours-old", "t-pinned-old"],
            "the 1h and the 2h jobs must be at the top, in that order, and "
            "the month-old pinned job under them. Got %r" % (ids[:4],))

    def test_the_pin_does_not_outrank_recency_in_the_oldest_order(self) -> None:
        """The same rule, read from the other end."""
        self._make("t-pinned-old", 1000.0, 1000.0, pinned=True)
        self._make("t-an-hour-old", 9000.0, 9000.0)
        ids = self._ids("?limit=0&order=oldest")
        self.assertEqual(
            ids[:2],
            ["t-pinned-old", "t-an-hour-old"],
            "the oldest job comes first in the oldest order, and the pin "
            "does not outrank the date and time there either. Got %r"
            % (ids[:4],))

    def test_the_api_and_the_dashboard_agree_about_the_order(self) -> None:
        """The defect v2.2.164 was written to kill, back again.

        The API's order is the order the PAGINATION is built on, so if
        the API and the dashboard disagree, page 1 holds one set of jobs
        and the list renders another.
        """
        self._make("t-pinned", 1000.0, 1000.0, pinned=True)
        self._make("t-newest", 3000.0, 3000.0)
        self._make("t-middle", 2000.0, 2000.0)
        threads = self._threads()
        api_order = [t["id"] for t in threads]
        dash_order = self._the_dashboard_order(threads)
        self.assertEqual(
            api_order, dash_order,
            "the API's order and the dashboard's order are different "
            "orders: API %r, dashboard %r" % (api_order, dash_order))

    def test_the_order_is_the_same_on_every_page(self) -> None:
        """The PAGINATION is built on this order, so page 1 starts here."""
        self._make("t-pinned-old", 1000.0, 1000.0, pinned=True)
        for i in range(6):
            self._make(f"t-new-{i}", 2000.0 + i, 2000.0 + i)
        r = self._client().get("/api/v2/threads?limit=3&offset=0")
        self.assertEqual(200, r.status_code, r.text[:300])
        first = [t["id"] for t in r.json()["threads"]]
        self.assertEqual(
            first[0], "t-new-5",
            "page 1 must start with the newest job, not with a pinned "
            "month-old one: %r" % (first,))

    # -- the cases that must NOT change -----------------------------------

    def test_the_newest_created_job_is_still_first(self) -> None:
        self._make("t-old-touched-last", 1000.0, 5000.0)
        self._make("t-newest", 3000.0, 3000.0)
        self._make("t-middle", 2000.0, 4000.0)
        ids = self._ids()
        self.assertEqual(
            ids[0], "t-newest",
            "the newest job by creation must be first; got %r" % (ids[:4],))

    def test_the_pin_still_breaks_a_tie(self) -> None:
        """Two jobs created in the same second: the pin decides."""
        self._make("t-still", 4000.0, 4000.0)
        self._make("t-pinned", 4000.0, 4000.0, pinned=True)
        ids = self._ids()
        self.assertEqual(ids[0], "t-pinned",
                         "the pin is a tie-break between two jobs created "
                         "in the same second: %r" % (ids[:3],))

    def test_the_oldest_order_puts_the_oldest_first(self) -> None:
        self._make("t-old", 1000.0, 1000.0)
        self._make("t-new", 3000.0, 3000.0)
        ids = self._ids("?limit=0&order=oldest")
        self.assertEqual(ids[0], "t-old",
                         "the oldest job must be first: %r" % (ids[:4],))

    def test_the_newest_order_is_still_the_default(self) -> None:
        self._make("t-old", 1000.0, 1000.0)
        self._make("t-new", 3000.0, 3000.0)
        ids = self._ids()
        self.assertEqual(ids[0], "t-new",
                         "the newest job must be first: %r" % (ids[:4],))


if __name__ == "__main__":
    unittest.main()
