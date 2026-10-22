"""The CHANGES area of a finished job (v2.2.78).

``POST /api/v2/threads/{id}/changes`` is how a customer asks for a change
to a job that has already shipped -- "the image is not centred" --
without opening a new job from scratch.

The control plane does not decide what happens to a request. The KERNEL
does (``agentkernel.changes``): a change re-opens the job and produces
the next version of the deliverable, and the version the customer
already has stays downloadable. This endpoint forwards and reports.

What it must NOT do is paper over a missing binding or a dead runtime:
those have to be errors, not a silent no-op. The customer pressed a
button; if nothing happened, they have to be told.

The tests below use a REAL local HTTP server standing in for the
company runtime, because the shape of the request and the response are
the contract.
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


LEGACY_ID = "co-changes"
TASK_ID = "task-changes-1"
THREAD_ID = "thread-changes-1"


class _FakeCompanyRuntime(BaseHTTPRequestHandler):
    """Stands in for the company runtime's changes endpoints."""

    calls: list[dict] = []
    status = 200
    body: dict = {}

    def _reply(self) -> None:
        data = json.dumps(type(self).body).encode()
        self.send_response(type(self).status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:  # noqa: N802 -- BaseHTTPRequestHandler
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001
            payload = {"_raw": raw.decode("utf-8", "replace")}
        type(self).calls.append({"path": self.path, "payload": payload})
        self._reply()

    def do_GET(self) -> None:  # noqa: N802 -- BaseHTTPRequestHandler
        type(self).calls.append({"path": self.path, "payload": None})
        self._reply()

    def log_message(self, *args) -> None:  # noqa: ANN002
        pass


class TestTheChangesEndpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        data = Path(cls.tmp.name)
        cls.data_dir = data

        company = data / "companies" / LEGACY_ID
        company.mkdir(parents=True, exist_ok=True)
        (company / "tasks.json").write_text(json.dumps({"tasks": [
            {"id": TASK_ID, "state": "delivered", "title": "a job",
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
                legacy_job_id=TASK_ID, state="done",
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

    def _client(self):
        from fastapi.testclient import TestClient
        from app.main import app
        return TestClient(app)

    def _post(self, thread_id: str, **body):
        return self._client().post(f"/api/v2/threads/{thread_id}/changes",
                                   json=body)

    def _get(self, thread_id: str):
        return self._client().get(f"/api/v2/threads/{thread_id}/changes")

    # -- the request -----------------------------------------------------

    def test_it_reaches_the_company_runtime(self) -> None:
        _FakeCompanyRuntime.body = {"change_request": {"id": "cr-1"},
                                    "version": 2}
        r = self._post(THREAD_ID, text="the image is not centred")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(_FakeCompanyRuntime.calls), 1)
        call = _FakeCompanyRuntime.calls[0]
        self.assertEqual(call["path"], f"/api/tasks/{TASK_ID}/changes")
        self.assertEqual(call["payload"]["text"], "the image is not centred")
        self.assertEqual(call["payload"]["kind"], "change")

    def test_it_reports_what_the_kernel_decided(self) -> None:
        _FakeCompanyRuntime.body = {"change_request": {"id": "cr-1"},
                                    "version": 2,
                                    "previous_version": 1}
        r = self._post(THREAD_ID, text="centre the image")
        data = r.json()
        self.assertEqual(2, data["version"])
        self.assertEqual(1, data["previous_version"])
        self.assertEqual("cr-1", data["change_request"]["id"])

    def test_a_question_is_a_question(self) -> None:
        _FakeCompanyRuntime.body = {"change_request": {"id": "cr-2"},
                                    "version": 0}
        r = self._post(THREAD_ID, text="which font?", kind="question")
        self.assertEqual(r.status_code, 200)
        self.assertEqual("question",
                         _FakeCompanyRuntime.calls[0]["payload"]["kind"])

    def test_the_area_can_be_read(self) -> None:
        _FakeCompanyRuntime.body = {
            "changes": [{"id": "cr-1", "kind": "change", "text": "centre it"}],
            "versions": [{"version": 2, "live": True, "files": []}],
        }
        r = self._get(THREAD_ID)
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(1, len(data["changes"]))
        self.assertEqual(2, data["versions"][0]["version"])

    # -- the refusals ----------------------------------------------------

    def test_an_empty_request_is_refused(self) -> None:
        """The customer pressed the button. Saying nothing happened is
        the worst answer."""
        r = self._post(THREAD_ID, text="   ")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(_FakeCompanyRuntime.calls, [])

    def test_an_unknown_kind_is_refused(self) -> None:
        r = self._post(THREAD_ID, text="centre it", kind="shout")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(_FakeCompanyRuntime.calls, [])

    def test_a_thread_with_no_legacy_job_is_an_error(self) -> None:
        r = self._post("thread-orphan", text="centre it")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(_FakeCompanyRuntime.calls, [])

    def test_an_unknown_thread_is_a_404(self) -> None:
        r = self._post("thread-does-not-exist", text="centre it")
        self.assertEqual(r.status_code, 404)

    def test_a_dead_company_runtime_is_reported(self) -> None:
        _FakeCompanyRuntime.status = 500
        _FakeCompanyRuntime.body = {"error": "boom"}
        r = self._post(THREAD_ID, text="centre it")
        self.assertGreaterEqual(r.status_code, 400)


if __name__ == "__main__":
    unittest.main()
