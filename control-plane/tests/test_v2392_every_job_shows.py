"""EVERY JOB ALWAYS SHOWS. (v2.2.392)

The operator's rule, in their own words: "when creating any job it
should always show".

THE DEFECT
----------
A job handed straight to a company through
``POST /api/companies/{id}/jobs`` had NO v2 thread. The dashboard reads
THREADS, so the job ran, billed and wrote files while the interface
could not show it anywhere.

Live proof -- the operator's own Northwind Labs company, 2026-12-05.
Job ``d88ffaf4-294b-4594-be9a-ea7fc61e91a2`` was submitted through the
product's own API, answered **200** with a task id, and started work.
The operator looked for it in the interface and it was not there. The
job was not broken -- it was INVISIBLE, which is worse: nothing was
wrong to report.

THE RULE
--------
The thread is opened BEFORE the job is handed over, and the job's id is
bound to it the moment the company answers. That order is the invariant:

* a job can never exist without a thread to show it;
* a hand-over that fails leaves no thread behind -- a thread with no
  job is the same lie in the other direction.

The binding mirrors ``thread_dispatch`` exactly: ``assigned_bots``
carries the ONE ``legacy:<company_id>`` marker and ``legacy_job_id``
names the job. The state is left at ``open`` for the poller to move,
exactly as a dispatched thread is.

These tests drive the REAL endpoint, the REAL database and a real HTTP
server standing in for the company runtime. The endpoint and the
runtime both existed before this change, so on the old tree every
failure is an ASSERTION -- the thread that should be there is not.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.bot_models as bm  # noqa: E402
import app.db as db  # noqa: E402
from app.bot_models import Thread  # noqa: E402

COMPANY = "co-shows-0001"
DEAD_COMPANY = "co-shows-dead"
TASK = "job-from-the-fake-runtime"
STARTING_BALANCE = 1000.0

TITLE = "Create a stock dashboard using yahoo finance data"
BRIEF = ("Build a stock dashboard web app. It must have a Python data "
         "layer that pulls quotes from the Yahoo Finance API.")


class _FakeRuntime:
    """A stand-in for a company runtime's /api/jobs."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self._lock = threading.Lock()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._thread = threading.Thread(target=self._server.serve_forever,
                                        daemon=True)
        self._thread.start()

    def _handler(self):
        runtime = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                return

            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                body = (self.rfile.read(length).decode("utf-8", "replace")
                        if length else "")
                with runtime._lock:
                    runtime.calls.append({"path": self.path, "body": body})
                raw = json.dumps({"task_id": TASK,
                                  "state": "submitted"}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):  # noqa: N802
                raw = b"{}"
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        return Handler

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def paths(self) -> list[str]:
        with self._lock:
            return [c["path"] for c in self.calls]

    def stop(self) -> None:
        try:
            self._server.shutdown()
            self._server.server_close()
        except Exception:  # noqa: BLE001
            pass


class _EveryJobShowsCase(unittest.TestCase):
    """A control plane with a real database and a real company runtime."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.data = Path(self.tmp.name)
        self._saved = {k: os.environ.get(k) for k in
                       ("AGENT_CORP_DATA", "AGENT_CORP_BOT_DB",
                        "AGENT_CORP_API_KEY", "AGENT_CORP_API_KEY_FILE",
                        "AGENT_CORP_SPEND_FLOOR")}
        os.environ["AGENT_CORP_DATA"] = str(self.data)
        os.environ["AGENT_CORP_BOT_DB"] = str(self.data / "bot.sqlite")
        os.environ.pop("AGENT_CORP_SPEND_FLOOR", None)
        self._reset_engines()
        self.addCleanup(self._restore_env)
        self.addCleanup(self._reset_engines)
        self.addCleanup(self.tmp.cleanup)

        self.runtime = _FakeRuntime()
        self.addCleanup(self.runtime.stop)
        self._make_rows()

        from fastapi.testclient import TestClient

        from app.main import app

        # Importing the control plane loads config/secrets.env, which sets
        # a real key. These tests are about BEHAVIOUR, not about the key.
        os.environ.pop("AGENT_CORP_API_KEY", None)
        os.environ.pop("AGENT_CORP_API_KEY_FILE", None)
        self.client = TestClient(app)
        self.addCleanup(lambda: self.client.close())

    # -- plumbing --------------------------------------------------------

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
        for name in ("budget_gate", "notify", "metrics"):
            mod = sys.modules.get(f"app.{name}")
            if mod is not None and hasattr(mod, "_ENGINE_ID"):
                mod._ENGINE_ID = None

    def _make_company(self, company_id: str, name: str, base_url: str,
                      port: int) -> None:
        volume = self.data / "companies" / company_id
        volume.mkdir(parents=True, exist_ok=True)
        (volume / "meter.json").write_text(
            json.dumps({"input_tokens": 0, "output_tokens": 0,
                        "total_tokens": 0, "credits": 0.0, "recent": []}),
            encoding="utf-8")
        with db.make_session() as s:
            s.add(db.Company(
                id=company_id, name=name, volume_path=str(volume),
                network_alias=company_id, base_url=base_url,
                container_port=port, status="running"))
            s.add(db.CreditAccount(
                company_id=company_id, starting_balance=STARTING_BALANCE,
                current_balance=STARTING_BALANCE, total_spent=0.0))
            s.commit()

    def _make_rows(self) -> None:
        self._make_company(COMPANY, "Northwind Shows", self.runtime.url,
                           self.runtime.port)
        # A company whose runtime is not listening: the hand-over fails,
        # and the rule says no thread may be left behind.
        self._make_company(DEAD_COMPANY, "Northwind Down",
                           "http://127.0.0.1:1", 1)

    def _submit(self, company_id: str = COMPANY, **spec):
        body = {"title": TITLE, "spec": {"text": BRIEF}}
        body["spec"].update(spec)
        return self.client.post(f"/api/companies/{company_id}/jobs",
                                json=body)

    def _threads(self) -> list[Thread]:
        with bm.get_bot_session() as s:
            return s.query(Thread).all()

    # -- the checks ------------------------------------------------------

    def test_the_job_has_a_thread_that_names_it(self) -> None:
        """THE MEASUREMENT. A job created here has a thread, and the
        thread names the job."""
        r = self._submit()
        self.assertEqual(200, r.status_code, r.text[:400])
        with bm.get_bot_session() as s:
            rows = s.query(Thread).all()
            self.assertEqual(
                1, len(rows),
                "the job was created and no thread was opened for it: the "
                "interface reads threads, so this job cannot be shown")
            row = rows[0]
            self.assertEqual(
                TASK, (getattr(row, "legacy_job_id", "") or "").strip(),
                "the thread does not name the job the company created")
            self.assertEqual(
                [f"legacy:{COMPANY}"], list(row.assigned_bots or []),
                "the thread must carry the ONE legacy marker, so the "
                "pollers and the change requests can find the job")

    def test_the_thread_is_in_the_list_the_interface_reads(self) -> None:
        """THE OPERATOR'S OWN COMPLAINT. The job is in the list the
        dashboard reads, under the title the customer gave it."""
        r = self._submit()
        self.assertEqual(200, r.status_code, r.text[:400])
        listing = self.client.get("/api/v2/threads")
        self.assertEqual(200, listing.status_code, listing.text[:400])
        body = listing.json()
        threads = body.get("threads") if isinstance(body, dict) else body
        titles = [str(t.get("title") or "") for t in (threads or [])]
        self.assertIn(
            TITLE, titles,
            "the job was created and the interface cannot show it: it is "
            "not in the thread list the dashboard reads")

    def test_the_answer_names_the_thread(self) -> None:
        """THE CALLER IS TOLD WHERE THE JOB LIVES."""
        r = self._submit()
        self.assertEqual(200, r.status_code, r.text[:400])
        answer = r.json()
        self.assertEqual(
            TASK, answer.get("task_id"),
            "the company's own answer must still come back")
        thread_id = str(answer.get("thread_id") or "").strip()
        self.assertTrue(
            thread_id,
            "the answer does not say which thread the job shows under")
        with bm.get_bot_session() as s:
            row = s.query(Thread).filter_by(id=thread_id).first()
            self.assertIsNotNone(
                row, "the thread_id the answer names does not exist")

    def test_the_thread_carries_the_brief_and_the_bar(self) -> None:
        """THE THREAD IS THE JOB'S RECORD, NOT AN EMPTY SHELL."""
        r = self._submit(quality_bar=0.9)
        self.assertEqual(200, r.status_code, r.text[:400])
        with bm.get_bot_session() as s:
            row = s.query(Thread).first()
            self.assertIsNotNone(
                row,
                "the job was created and no thread was opened for it: the "
                "interface reads threads, so this job cannot be shown")
            self.assertEqual(
                BRIEF, row.brief,
                "the thread must carry the customer's own words, or the "
                "interface shows a job with no brief")
            self.assertEqual(
                0.9, row.quality_bar,
                "the bar is a promise made at the outset, and the thread "
                "has to hold it")

    def test_the_job_still_reaches_the_company(self) -> None:
        """THE KEPT BEHAVIOUR. The work really goes to the company."""
        r = self._submit()
        self.assertEqual(200, r.status_code, r.text[:400])
        self.assertIn(
            "/api/jobs", self.runtime.paths(),
            "the job must still be forwarded to the company's runtime")

    def test_a_failed_hand_over_leaves_no_thread(self) -> None:
        """THE OTHER HALF OF THE INVARIANT. No job, no thread that claims
        to be one.

        The row is ABANDONED rather than deleted: the failure is a thing
        that happened, and a product that forgets it cannot be asked what
        went wrong. What must not survive is a thread that still reads as
        a job -- one that names a company, sits in a live state, and has
        no job behind it.
        """
        r = self._submit(company_id=DEAD_COMPANY)
        self.assertGreaterEqual(
            r.status_code, 400,
            "the company is not listening, so the hand-over must fail")
        with bm.get_bot_session() as s:
            rows = s.query(Thread).all()
            live = [t for t in rows
                    if (getattr(t, "state", "") or "") != "abandoned"]
            self.assertEqual(
                [], live,
                "the hand-over failed and a thread was left behind in a live "
                "state: the interface would show work nobody is doing")
            for row in rows:
                self.assertEqual(
                    "", (getattr(row, "legacy_job_id", "") or "").strip(),
                    "an abandoned thread must not name a job: there is none")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
