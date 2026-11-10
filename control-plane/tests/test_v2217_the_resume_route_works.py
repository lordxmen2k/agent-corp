"""THE CUSTOMER'S "CARRY ON WITH THIS JOB" BUTTON WORKS (v2.2.217).

THE BUG (live, 2026-10-27).

The route called ``resolve_legacy_binding`` without importing it, so the
customer's button answered::

    HTTP 500 {"error": "internal_server_error",
              "detail": "name 'resolve_legacy_binding' is not defined"}

Every other route in this file imports it locally, inside the function.
This one was the place that forgot -- and the route nobody calls by hand
is the route nobody notices.

Live proof: the Neuragreet job (thread 7915b683e69e) -- the resume that
was supposed to bring the original customer job back from the dead
answered 500.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "control-plane"))

LEGACY_ID = "co-resume-1"
TASK_ID = "task-resume-1"
THREAD_ID = "thread-resume-1"


class _FakeCompanyRuntime(BaseHTTPRequestHandler):
    """Stands in for the company runtime's resume endpoint."""

    calls: list[dict] = []
    status = 200
    body: dict = {}

    def do_POST(self) -> None:  # noqa: N802 -- BaseHTTPRequestHandler
        type(self).calls.append({"path": self.path})
        data = json.dumps(type(self).body or {
            "resumed": TASK_ID, "state": "qc_review"}).encode()
        self.send_response(type(self).status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args) -> None:  # noqa: ANN002
        pass


class TestTheResumeRouteWorks(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from app.bot_models import get_bot_engine  # noqa: PLC0415

        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        data = Path(cls.tmp.name)
        cls.data_dir = data

        company = data / "companies" / LEGACY_ID
        company.mkdir(parents=True, exist_ok=True)
        (company / "tasks.json").write_text(json.dumps({"tasks": [
            {"id": TASK_ID, "state": "failed", "title": "a job",
             "created_by": "v2-bridge", "spec": {"text": "the brief"}},
        ]}), encoding="utf-8")
        (company / "subtasks.json").write_text(json.dumps({"subtasks": []}),
                                                encoding="utf-8")

        os.environ["AGENT_CORP_DATA"] = str(data)
        os.environ["AGENT_CORP_BOT_DB"] = str(data / "bot.sqlite")
        import app.bot_models as bm
        bm._bot_engine = None
        bm._bot_SessionLocal = None
        get_bot_engine()

        cls.server = HTTPServer(("127.0.0.1", 0), _FakeCompanyRuntime)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever,
                                      daemon=True)
        cls.thread.start()

        import app.db as db
        with db.make_session() as s:
            s.add(db.Company(
                id=LEGACY_ID, name="fake",
                volume_path=str(company), network_alias=LEGACY_ID,
                base_url=f"http://127.0.0.1:{cls.port}",
                container_port=cls.port, status="running"))
            s.commit()

        from app.bot_models import Thread  # noqa: PLC0415
        from app.bot_models import get_bot_session  # noqa: PLC0415
        with get_bot_session() as s:
            s.add(Thread(
                id=THREAD_ID, title="a job", brief="the brief",
                assigned_bots=[f"legacy:{LEGACY_ID}"],
                legacy_job_id=TASK_ID, state="failed",
            ))
            s.add(Thread(id="thread-orphan", title="no job", brief="",
                         assigned_bots=[], state="open"))
            s.commit()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        os.environ.pop("AGENT_CORP_DATA", None)
        os.environ.pop("AGENT_CORP_BOT_DB", None)
        import app.bot_models as bm
        import app.db as db
        for mod in (bm, db):
            engine = getattr(mod, "_engine", None)
            if engine is not None:
                engine.dispose()
            for attr in ("_bot_engine", "_engine"):
                setattr(mod, attr, None)
            setattr(mod, "_SessionLocal", None)
            setattr(mod, "_bot_SessionLocal", None)
        cls.tmp.cleanup()

    def setUp(self) -> None:
        _FakeCompanyRuntime.calls = []
        _FakeCompanyRuntime.status = 200
        _FakeCompanyRuntime.body = {}

    def _resume(self, thread_id: str):
        from fastapi.testclient import TestClient
        from app.main import app
        from app.auth import configured_key
        client = TestClient(app)
        key = configured_key()
        headers = {"X-API-Key": key} if key else {}
        return client.post(f"/api/v2/threads/{thread_id}/resume", json={},
                           headers=headers)

    def test_the_button_resumes_the_job(self) -> None:
        """THE BUG: this answered 500 with a NameError."""
        r = self._resume(THREAD_ID)
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertTrue(data["resumed"], data)
        self.assertEqual(data["thread_id"], THREAD_ID)
        self.assertEqual(data["task_id"], TASK_ID)

    def test_the_company_runtime_is_asked_to_carry_on(self) -> None:
        r = self._resume(THREAD_ID)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(_FakeCompanyRuntime.calls), 1)
        self.assertEqual(_FakeCompanyRuntime.calls[0]["path"],
                         f"/api/tasks/{TASK_ID}/resume")

    def test_a_thread_with_no_job_says_so(self) -> None:
        """A refusal that says why, not a 500."""
        r = self._resume("thread-orphan")
        self.assertEqual(r.status_code, 409, r.text)
        self.assertNotIn("internal_server_error", r.text)


if __name__ == "__main__":
    unittest.main()
