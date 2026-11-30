"""
THE COMPANY THE CUSTOMER NAMED. (v2.2.371)

The operator asked for it in their own words:

    "we need a way for us to know what company is doing the job that is
     important. A selection dropbox will work"

THE FACT THIS FILE PROTECTS
---------------------------

A job is done BY a company. The product wrote that fact down: a thread
carries ``legacy:<company_id>`` in ``assigned_bots``, and the dashboard,
the spend gate, the pollers and the change requests all READ it. But the
dispatcher -- the one place that decides which company does the work --
never read it. It picked a company by a name-prefix rule over the Bot's
sector (``SECTOR_LEGACY``), or by the first candidate in the database.

So the company that ran a job was an accident of naming and ordering,
and a customer who picked one would have been ignored without ever being
told. A selector that does not select is worse than no selector: it
promises a choice and quietly does something else.

WHAT THE CHECKS HOLD
--------------------

1. a thread that names a company is dispatched to THAT company, even when
   the automatic route would have picked a different one;
2. a named company that cannot take the work is REFUSED, with the reason
   -- the work is never done somewhere else without saying so;
3. a thread that names no company still takes the automatic route (the
   rule that worked before still works);
4. the live view carries the company's NAME: an id is not a thing a
   person reads.

Every check drives the real dispatcher and the real endpoints, which
existed before this change, so on the old tree each one fails on its
ASSERTION -- not on an import of a module that was not there yet.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.bot_models as bm  # noqa: E402
import app.db as db  # noqa: E402
from app.bot_models import Thread  # noqa: E402
from app.thread_dispatch import dispatch_thread_via_bot  # noqa: E402

NAMED = "co-named-0001"
OTHER = "co-other-0002"
THREAD = "th-named-0001"
THREAD_AUTO = "th-auto-0002"
THREAD_DEAD = "th-dead-0003"
STARTING_BALANCE = 100.0


class _FakeRuntime(BaseHTTPRequestHandler):
    """Stands in for a company runtime's /api/jobs."""

    calls: list[dict] = []
    task_id = "job-from-the-fake-runtime"

    def do_POST(self) -> None:  # noqa: N802 -- BaseHTTPRequestHandler
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001
            payload = {"_raw": raw.decode("utf-8", "replace")}
        type(self).calls.append({"path": self.path, "payload": payload})
        data = json.dumps({"task_id": type(self).task_id,
                           "state": "submitted"}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802 -- BaseHTTPRequestHandler
        data = b"{}"
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args) -> None:  # noqa: ANN002
        return


class _Runtime:
    """One fake company runtime, on its own port."""

    def __init__(self) -> None:
        self.server = HTTPServer(("127.0.0.1", 0), _FakeRuntime)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()

    def stop(self) -> None:
        try:
            self.server.shutdown()
            self.server.server_close()
        except Exception:  # noqa: BLE001
            pass


class _NamedCompanyCase(unittest.TestCase):
    """A control plane with two companies, on a throwaway data root."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.named_runtime = _Runtime()
        cls.other_runtime = _Runtime()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.named_runtime.stop()
        cls.other_runtime.stop()

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.data = Path(self.tmp.name)
        self._saved = {k: os.environ.get(k) for k in
                       ("AGENT_CORP_DATA", "AGENT_CORP_BOT_DB",
                        "AGENT_CORP_API_KEY", "AGENT_CORP_API_KEY_FILE")}
        os.environ["AGENT_CORP_DATA"] = str(self.data)
        os.environ["AGENT_CORP_BOT_DB"] = str(self.data / "bot.sqlite")
        os.environ["AGENT_CORP_API_KEY"] = ""
        os.environ["AGENT_CORP_API_KEY_FILE"] = ""
        self._reset_engines()
        self.addCleanup(self._restore_env)
        self.addCleanup(self._reset_engines)
        self.addCleanup(self.tmp.cleanup)
        _FakeRuntime.calls = []
        self._make_rows()

    def _restore_env(self) -> None:
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def _reset_engines(self) -> None:
        for mod in (bm, db):
            engine = getattr(mod, "_engine", None)
            if engine is not None:
                engine.dispose()
            for attr in ("_engine", "_bot_engine"):
                setattr(mod, attr, None)
            for attr in ("_SessionLocal", "_bot_SessionLocal"):
                setattr(mod, attr, None)

    def _make_company(self, company_id: str, name: str, runtime: _Runtime,
                      status: str = "running") -> None:
        volume = self.data / "companies" / company_id
        volume.mkdir(parents=True, exist_ok=True)
        (volume / "meter.json").write_text(
            json.dumps({"input_tokens": 0, "output_tokens": 0,
                        "total_tokens": 0, "credits": 0.0, "recent": []}),
            encoding="utf-8")
        with db.make_session() as s:
            s.add(db.Company(
                id=company_id, name=name, volume_path=str(volume),
                network_alias=company_id, base_url="",
                container_port=runtime.port, status=status))
            s.add(db.CreditAccount(
                company_id=company_id, starting_balance=STARTING_BALANCE,
                current_balance=STARTING_BALANCE, total_spent=0.0))
            s.commit()

    def _make_rows(self) -> None:
        # The OTHER company is named "Software Developer Corp", so the
        # AUTOMATIC route (the generalist sector's name preference)
        # lands on it. That is what makes this test bite: the named
        # company and the automatic company are different, and the old
        # tree always chose the automatic one.
        self._make_company(OTHER, "Software Developer Corp", self.other_runtime)
        self._make_company(NAMED, "Beta Foundry", self.named_runtime)
        with bm.get_bot_session() as s:
            now = time.time()
            s.add(Thread(id=THREAD, title="a job for a chosen company",
                         brief="do the thing",
                         assigned_bots=[f"legacy:{NAMED}"], legacy_job_id="",
                         state="open", created_at=now - 60.0, updated_at=now))
            s.add(Thread(id=THREAD_AUTO, title="a job with no company named",
                         brief="do the other thing",
                         assigned_bots=[], legacy_job_id="",
                         state="open", created_at=now - 30.0, updated_at=now))
            s.add(Thread(id=THREAD_DEAD, title="a job for a company that is down",
                         brief="do the third thing",
                         assigned_bots=[f"legacy:{NAMED}"], legacy_job_id="",
                         state="open", created_at=now - 10.0, updated_at=now))
            s.commit()

    # -- the checks ------------------------------------------------------

    def test_the_named_company_does_the_work(self) -> None:
        """THE COMPANY THE CUSTOMER NAMED IS THE COMPANY THAT WORKS."""
        result = dispatch_thread_via_bot(THREAD)
        self.assertEqual(
            NAMED, result.get("legacy_company_id"),
            "the job must go to the company the customer named, not to the "
            "one the automatic route happens to prefer")
        self.assertEqual(
            "Beta Foundry", result.get("legacy_company_name"),
            "the answer says WHICH company, by name")

    def test_the_thread_keeps_one_marker(self) -> None:
        """THE THREAD RECORDS THE COMPANY, ONCE."""
        dispatch_thread_via_bot(THREAD)
        with bm.get_bot_session() as s:
            t = s.query(Thread).filter_by(id=THREAD).first()
            markers = [b for b in (t.assigned_bots or [])
                       if str(b).startswith("legacy:")]
            self.assertEqual(
                [f"legacy:{NAMED}"], markers,
                "the thread names its company exactly once, and it is the "
                "company that did the work")

    def test_a_named_company_that_is_down_is_refused(self) -> None:
        """A CHOICE THAT CANNOT BE HONOURED IS REFUSED, NOT IGNORED."""
        with db.make_session() as s:
            row = s.query(db.Company).filter(db.Company.id == NAMED).first()
            row.status = "stopped"
            s.commit()
        try:
            dispatch_thread_via_bot(THREAD)
        except Exception as exc:  # noqa: BLE001
            detail = str(getattr(exc, "detail", exc))
            self.assertIn(
                "Beta Foundry", detail,
                "the refusal names the company the customer chose, so they "
                "can pick another one")
            self.assertFalse(
                any(c["path"] == "/api/jobs" for c in _FakeRuntime.calls),
                "and the work was not done somewhere else without saying so")
            return
        self.fail(
            "a company that is not running was named, and the job was "
            "dispatched anyway: the customer's choice was ignored")

    def test_the_automatic_route_still_works(self) -> None:
        """NO COMPANY NAMED MEANS THE PRODUCT PICKS, AS IT ALWAYS DID."""
        result = dispatch_thread_via_bot(THREAD_AUTO)
        self.assertEqual(
            OTHER, result.get("legacy_company_id"),
            "a thread that names no company keeps the automatic route")
        self.assertTrue(
            any(c["path"] == "/api/jobs" for c in _FakeRuntime.calls),
            "and the job really went to that company")

    def test_the_live_view_carries_the_company_name(self) -> None:
        """THE JOB RECORD SAYS WHICH COMPANY, BY NAME."""
        from app.thread_dispatch import poll_thread
        with bm.get_bot_session() as s:
            t = s.query(Thread).filter_by(id=THREAD).first()
            t.legacy_job_id = "job-from-the-fake-runtime"
            s.commit()
        live = poll_thread(THREAD)
        self.assertEqual(
            NAMED, live.get("legacy_company_id"),
            "the live view names the company that has the job")
        self.assertEqual(
            "Beta Foundry", live.get("legacy_company_name"),
            "and it says its NAME: an id is not a thing a person reads")


if __name__ == "__main__":
    unittest.main()
