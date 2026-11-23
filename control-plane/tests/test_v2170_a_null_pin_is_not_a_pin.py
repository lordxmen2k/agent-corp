"""A NULL PIN IS NOT A PIN (v2.2.170).

Found LIVE, by the probe that v2.2.166 shipped, on the deployed build:
the API's job list and the DASHBOARD's job list were in DIFFERENT
ORDERS.

The cause is a NULL, and it is a quiet one. The list is ordered by
``pinned DESC``, and SQLite sorts NULL LAST in a DESC order. 226 of the
353 threads on the live database have ``pinned = NULL`` -- every legacy
thread that was never pinned explicitly -- and every one of them was
pushed to the BOTTOM of the list, below every job that had been
explicitly unpinned, whatever their creation dates.

So the list was not "PINNED FIRST, then NEWEST FIRST BY CREATION": there
was a hidden SEAM in the middle of it, at position 127 of 353.

And the API and the dashboard disagreed about it, because the API
serialises ``pinned`` as a bool (so NULL becomes False) and the
dashboard sorts on that bool. The two lists differed at 9 positions --
which is the defect v2.2.164 was written to kill, back again through a
different door.

The fix is ONE expression, in the ONE place that owns the order:
``COALESCE(pinned, 0)``. A thread that was never pinned is unpinned, and
it sorts with every other unpinned thread, by creation.

These tests fail on the old tree on the ASSERTION: the failure has to
say which job came first.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

from sqlalchemy import text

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


class TestANullPinIsNotAPin(unittest.TestCase):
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
        self._make_the_legacy_table()
        self.addCleanup(self._restore_env)
        self.addCleanup(self._reset_engines)
        self.addCleanup(self.tmp.cleanup)

    def _make_the_legacy_table(self) -> None:
        """Create ``thread`` the way the LIVE database has it.

        The live database's ``pinned`` column is NULLABLE -- every
        legacy thread that was never pinned explicitly holds a NULL
        there, and 226 of the 353 threads on the live company do. The
        CURRENT model says ``nullable=False``, so a database created
        TODAY cannot hold the state that the live one is in, and a test
        that built its table from the model would prove nothing.

        So the table is created here from the model's own DDL with the
        NOT NULL taken off ``pinned``. ``create_all`` leaves a table
        that already exists alone, so the rest of the schema is still
        the app's own.
        """
        from sqlalchemy import create_engine
        from sqlalchemy.schema import CreateTable

        from app.bot_models import Thread

        db_path = Path(os.environ["AGENT_CORP_BOT_DB"])
        engine = create_engine(f"sqlite:///{db_path}")
        ddl = str(CreateTable(Thread.__table__).compile(engine))
        ddl = ddl.replace("pinned BOOLEAN NOT NULL", "pinned BOOLEAN")
        if "pinned BOOLEAN NOT NULL" in ddl:
            # The DDL changed shape: say so rather than quietly running
            # a test against a schema that cannot hold the defect.
            raise AssertionError(
                "the generated DDL does not have the NOT NULL this test "
                "takes off: %r" % ddl)
        if "pinned BOOLEAN," not in ddl and "pinned BOOLEAN\n" not in ddl:
            raise AssertionError(
                "the generated DDL does not have a pinned column: %r" % ddl)
        with engine.begin() as conn:
            conn.execute(text(ddl))
        engine.dispose()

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
              pinned: bool = False, null_pin: bool = False) -> None:
        """One job. ``null_pin`` writes a NULL into the ``pinned`` column.

        A NULL is what every LEGACY thread has: the column was never set,
        so it was never written. It is not a value the product chose --
        it is the absence of one, and the order has to cope with it.

        The NULL is written with a raw UPDATE on purpose. The column
        carries ``default=False``, and SQLAlchemy applies a default
        when the attribute is None -- so passing ``pinned=None`` to the
        constructor would store a ZERO and the test would prove nothing.
        The legacy rows really do hold a NULL, and that is the state
        this has to reproduce.
        """
        from app.bot_models import Thread, get_bot_session
        with get_bot_session() as s:
            s.add(Thread(id=tid, title=f"job {tid}", brief="",
                         assigned_bots=[], state="open",
                         created_at=created, updated_at=updated,
                         pinned=pinned))
            s.commit()
            if null_pin:
                s.execute(
                    text("UPDATE thread SET pinned = NULL WHERE id = :tid"),
                    {"tid": tid})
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

        v2.2.332 changed this: the pin used to come FIRST, ahead of the
        date and time.
        """
        return [t["id"] for t in sorted(
            threads,
            key=lambda t: (t.get("created_at") or 0,
                           1 if t.get("pinned") else 0,
                           t.get("updated_at") or 0),
            reverse=True)]

    # -- the DEFECT -------------------------------------------------------

    def test_a_never_pinned_job_sorts_with_the_other_unpinned_ones(self) -> None:
        """THE DEFECT: the NULL cohort was pushed to the bottom.

        The never-pinned job is the NEWEST of the three, so it belongs
        FIRST among the unpinned ones. On the old tree it came LAST --
        under the pinned=0 job that is older than it -- because a NULL
        sorts after a zero in a DESC order.
        """
        self._make("t-null-pinned", 3000.0, 3000.0, null_pin=True)
        self._make("t-unpinned", 2000.0, 2000.0, pinned=False)
        self._make("t-oldest", 1000.0, 1000.0, null_pin=True)
        ids = self._ids()
        self.assertEqual(
            ids[0], "t-null-pinned",
            "a job that was never pinned is UNPINNED, and the newest "
            "unpinned job comes first; got %r" % (ids,))

    def test_the_api_and_the_dashboard_agree_about_the_order(self) -> None:
        """The defect v2.2.164 was written to kill, back again.

        The API serialises ``pinned`` as a bool, so a NULL arrives at the
        dashboard as False. The dashboard sorts on that bool. If the
        API's SQL order does not agree, the two lists are different
        lists -- and the pagination is built on the API's.
        """
        self._make("t-pinned", 1000.0, 1000.0, pinned=True)
        self._make("t-null-pinned", 3000.0, 3000.0, null_pin=True)
        self._make("t-unpinned", 2000.0, 2000.0, pinned=False)
        self._make("t-oldest", 1000.0, 2000.0, null_pin=True)
        threads = self._threads()
        api_order = [t["id"] for t in threads]
        dash_order = self._the_dashboard_order(threads)
        self.assertEqual(
            api_order, dash_order,
            "the API's order and the dashboard's order are different "
            "orders: API %r, dashboard %r" % (api_order, dash_order))

    def test_the_oldest_order_also_copes_with_a_null_pin(self) -> None:
        """The other end of the same rule."""
        self._make("t-null-pinned", 3000.0, 3000.0, null_pin=True)
        self._make("t-unpinned", 2000.0, 2000.0, pinned=False)
        self._make("t-oldest", 1000.0, 1000.0, null_pin=True)
        ids = self._ids("?limit=0&order=oldest")
        self.assertEqual(
            ids[0], "t-oldest",
            "the OLDEST unpinned job comes first, and a never-pinned job "
            "is unpinned; got %r" % (ids,))

    # -- the cases that must NOT change -----------------------------------

    def test_a_pinned_job_does_not_outrank_a_newer_job(self) -> None:
        """v2.2.332. THE MOST RECENT JOB ALWAYS SHOWS ON TOP.

        The pin used to come first (v2.2.177). The customer changed the
        rule on 2026-11-22: the most recent job always shows on top.
        """
        self._make("t-newest", 3000.0, 3000.0)
        self._make("t-pinned-old", 1000.0, 1000.0, pinned=True)
        ids = self._ids()
        self.assertEqual(ids[0], "t-newest",
                         "the newest job must be first: %r" % (ids[:4],))
        self.assertEqual(ids[1], "t-pinned-old",
                         "the pinned job comes next: %r" % (ids[:4],))

    def test_the_newest_created_job_is_still_first(self) -> None:
        self._make("t-old-touched-last", 1000.0, 5000.0)
        self._make("t-newest", 3000.0, 3000.0)
        self._make("t-middle", 2000.0, 4000.0)
        ids = self._ids()
        self.assertEqual(
            ids[0], "t-newest",
            "the newest job by creation must be first; got %r" % (ids[:4],))

    def test_the_order_is_stable_for_two_jobs_created_together(self) -> None:
        """Two jobs in the same second: the one moving goes first."""
        self._make("t-still", 4000.0, 4000.0)
        self._make("t-moving", 4000.0, 9000.0)
        ids = self._ids()
        self.assertEqual(ids[0], "t-moving",
                         "the moving job goes first: %r" % (ids[:3],))


if __name__ == "__main__":
    unittest.main()
