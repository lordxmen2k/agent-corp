"""Tests for releasing a job that is waiting for a human.

v2.1.5. A job can end up parked in ``awaiting_user_approval`` -- the
Report Writer's card needs sign-off, or the quality-budget gate
escalates it -- and releasing one used to mean calling the company
runtime's API by hand. That is exactly the kind of thing an operator
should never have to know.

``POST /api/v2/threads/{id}/release`` does it: it resolves the legacy
binding, asks the company runtime to move the task, and mirrors the
state back onto the thread so the dashboard follows.

The interesting part is that it is an OPERATOR OVERRIDE. It uses the
company runtime's own force=True transition, so it may move a task
out of a terminal state -- that is the point. What it must NOT do is
paper over a missing binding or a dead runtime: those have to be
errors, not a silent no-op.

The tests below use a REAL local HTTP server standing in for the
company runtime, because the shape of the request and the response
are the contract.
"""

import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.bot_models import Thread, get_bot_engine, get_bot_session  # noqa: E402


LEGACY_ID = "co-release"
TASK_ID = "task-release-1"
THREAD_ID = "thread-release-1"


class _FakeCompanyRuntime(BaseHTTPRequestHandler):
    """Stands in for the company runtime's task-state endpoint."""

    calls: list[dict] = []
    status = 200
    body: dict = {}

    def do_POST(self) -> None:  # noqa: N802 -- BaseHTTPRequestHandler
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001
            payload = {"_raw": raw.decode("utf-8", "replace")}
        type(self).calls.append({"path": self.path, "payload": payload})
        data = json.dumps(type(self).body or {
            "task_id": TASK_ID, "from": "awaiting_user_approval",
            "to": "delivered", "by": "kernel"}).encode()
        self.send_response(type(self).status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args) -> None:  # noqa: ANN002
        pass


class TestReleaseEndpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        data = Path(cls.tmp.name)
        cls.data_dir = data

        company = data / "companies" / LEGACY_ID
        company.mkdir(parents=True, exist_ok=True)
        (company / "tasks.json").write_text(json.dumps({"tasks": [
            {"id": TASK_ID, "state": "awaiting_user_approval", "title": "a job",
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

        with get_bot_session() as s:
            s.add(Thread(
                id=THREAD_ID, title="a job", brief="the brief",
                assigned_bots=[f"legacy:{LEGACY_ID}"],
                legacy_job_id=TASK_ID, state="awaiting_user",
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

    def _release(self, thread_id: str, **body):
        from fastapi.testclient import TestClient
        from app.main import app
        client = TestClient(app)
        with get_bot_session() as s:
            s.query(Thread).filter_by(id=thread_id).first()
        return client.post(f"/api/v2/threads/{thread_id}/release", json=body)

    def test_it_asks_the_company_runtime_to_move_the_task(self) -> None:
        r = self._release(THREAD_ID, state="delivered")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(_FakeCompanyRuntime.calls), 1)
        call = _FakeCompanyRuntime.calls[0]
        self.assertEqual(call["path"], f"/api/tasks/{TASK_ID}/state")
        self.assertEqual(call["payload"]["state"], "delivered")

    def test_it_reports_what_it_did(self) -> None:
        r = self._release(THREAD_ID, state="delivered")
        data = r.json()
        self.assertTrue(data["released"])
        self.assertEqual(data["thread_id"], THREAD_ID)
        self.assertEqual(data["legacy_task_id"], TASK_ID)

    def test_the_thread_follows_the_task(self) -> None:
        self._release(THREAD_ID, state="delivered")
        with get_bot_session() as s:
            row = s.query(Thread).filter_by(id=THREAD_ID).first()
            self.assertEqual(row.state, "done")

    def test_a_decline_follows_too(self) -> None:
        self._release(THREAD_ID, state="declined")
        with get_bot_session() as s:
            row = s.query(Thread).filter_by(id=THREAD_ID).first()
            self.assertEqual(row.state, "failed")

    def test_the_note_reaches_the_company_runtime(self) -> None:
        self._release(THREAD_ID, state="delivered", note="looks good")
        self.assertEqual(_FakeCompanyRuntime.calls[0]["payload"].get("note"),
                         "looks good")

    def test_a_thread_with_no_legacy_job_is_an_error(self) -> None:
        """Not a silent no-op. The operator pressed a button and nothing
        happened -- they have to be told."""
        r = self._release("thread-orphan", state="delivered")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(_FakeCompanyRuntime.calls, [])

    def test_an_unknown_thread_is_a_404(self) -> None:
        r = self._release("thread-does-not-exist", state="delivered")
        self.assertEqual(r.status_code, 404)

    def test_a_dead_company_runtime_is_reported(self) -> None:
        _FakeCompanyRuntime.status = 500
        _FakeCompanyRuntime.body = {"error": "boom"}
        r = self._release(THREAD_ID, state="delivered")
        self.assertGreaterEqual(r.status_code, 400)
        # The thread must NOT be marked done when the task did not move.
        with get_bot_session() as s:
            row = s.query(Thread).filter_by(id=THREAD_ID).first()
            self.assertNotEqual(row.state, "done")


if __name__ == "__main__":
    unittest.main()
