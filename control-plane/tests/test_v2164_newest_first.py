"""THE NEWEST JOB IS FIRST (v2.2.164).

The customer creates a job and looks for it at the top of the list. It
was not there.

The list was ordered by ``updated_at`` -- the last time a job was
TOUCHED -- so a job that had just been created sank as soon as an OLDER
job was worked on. Two jobs fighting over the top of the list is not
"most recent"; it is "most recently disturbed".

Live proof on the deployed build: the newest job by creation sat at
**position 3 of 232**, because two older jobs had been updated after it.

So the order is now PINNED FIRST, then NEWEST FIRST BY CREATION. And
because the PAGINATION is built on the API's order, the API has to
order the same way -- otherwise page 1 holds one set of jobs and the
list renders another.

These tests fail on the old tree on the ASSERTION: the old order was
correct by its own rules, so the failure has to be a number that says
which job is first.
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


class TestTheNewestJobIsFirst(unittest.TestCase):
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

    def _ids(self) -> list[str]:
        r = self._client().get("/api/v2/threads?limit=0")
        self.assertEqual(200, r.status_code, r.text[:300])
        return [t["id"] for t in r.json()["threads"]]

    # -- the rule --------------------------------------------------------

    def test_the_newest_created_job_is_first(self) -> None:
        # the middle job is the NEWEST by creation, but the oldest was
        # touched last -- which is exactly the case the old order lost.
        self._make("t-old-touched-last", 1000.0, 5000.0)
        self._make("t-newest", 3000.0, 3000.0)
        self._make("t-middle", 2000.0, 4000.0)
        ids = self._ids()
        self.assertEqual(
            ids[0], "t-newest",
            "the newest job by creation must be first; got %r" % (ids[:4],))

    def test_a_pinned_job_does_not_outrank_a_newer_job(self) -> None:
        """v2.2.332. THE MOST RECENT JOB ALWAYS SHOWS ON TOP.

        v2.2.177 made the PIN outrank recency, because the customer
        asked for that then. The customer has since changed it: "the
        most recent jobs should always show on top so the 1h and 2h in
        order of date and time" -- the jobs that were 1h and 2h old were
        not at the top, five jobs created thirty days earlier were, and
        they were PINNED.
        """
        self._make("t-newest", 3000.0, 3000.0)
        self._make("t-pinned-old", 1000.0, 1000.0, pinned=True)
        ids = self._ids()
        self.assertEqual(ids[0], "t-newest",
                         "the newest job must be first: %r" % (ids[:4],))
        self.assertEqual(ids[1], "t-pinned-old",
                         "the pinned job comes next: %r" % (ids[:4],))

    def test_a_brand_new_job_is_first_on_its_own(self) -> None:
        """The case the customer reported: create a job, look for it."""
        self._make("t-a", 1000.0, 1000.0)
        self._make("t-b", 2000.0, 2000.0)
        self._make("t-c", 3000.0, 3000.0)
        ids = self._ids()
        self.assertEqual(ids[0], "t-c",
                         "the job just created must be at the top: %r" % (ids,))

    def test_the_order_is_stable_for_two_jobs_created_together(self) -> None:
        """Two jobs in the same second: the one moving goes first."""
        self._make("t-still", 4000.0, 4000.0)
        self._make("t-moving", 4000.0, 9000.0)
        ids = self._ids()
        self.assertEqual(ids[0], "t-moving",
                         "the moving job goes first: %r" % (ids[:3],))

    def test_the_order_is_the_same_on_every_page(self) -> None:
        """The PAGINATION is built on the API's order, so the first page
        has to be the newest jobs -- not the most recently touched."""
        self._make("t-old-touched-last", 1000.0, 9000.0)
        for i in range(6):
            self._make(f"t-new-{i}", 2000.0 + i, 2000.0 + i)
        r = self._client().get("/api/v2/threads?limit=3&offset=0")
        self.assertEqual(200, r.status_code, r.text[:300])
        first = [t["id"] for t in r.json()["threads"]]
        self.assertEqual(first[0], "t-new-5",
                         "page 1 starts with the newest job: %r" % (first,))


if __name__ == "__main__":
    unittest.main()
