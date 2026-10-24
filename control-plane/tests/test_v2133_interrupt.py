"""The typed interrupt, over HTTP: read it, answer it, answer it once.

v2.2.133.

The control plane is where a human meets a job that stopped. These
tests cover the four promises of the route:

  * a typed answer RESUMES the job (the runtime is really told to
    carry on);
  * a wrong-typed answer is REFUSED and the interrupt stays open;
  * answering twice is REFUSED;
  * a customer can neither READ nor ANSWER another customer's
    interrupt -- that is a 404, not a 403, because a 403 would tell the
    caller that the job exists.

These tests fail on the old code: the routes did not exist, so every
call was a 404 (and the "resume" never happened).
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

OPERATOR_KEY = "operator-key-for-the-interrupt-tests"

COMPANY = "company-interrupts"
TASK_ALICE = "task-alice"
TASK_BOB = "task-bob"
THREAD_ALICE = "thread-alice"
THREAD_BOB = "thread-bob"
INT_ALICE = "int-alice"
INT_BOB = "int-bob"


class _FakeRuntime:
    """A stand-in for the company runtime.

    It answers the one call the resume makes -- ``POST
    /api/tasks/{id}/changes`` -- and records every call, so a test can
    assert that the job was really told to carry on.
    """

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

            def log_message(self, *args):  # noqa: D401 -- silence the test
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = (self.rfile.read(length).decode("utf-8", "replace")
                        if length else "")
                with runtime._lock:
                    runtime.calls.append({"path": self.path, "body": body})
                raw = json.dumps({"ok": True}).encode("utf-8")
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

    def resume_calls(self) -> list[dict]:
        with self._lock:
            return [c for c in self.calls if "/changes" in c["path"]]

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()


class _InterruptCase(unittest.TestCase):
    """A control plane with a real database, a real company and a real
    interrupt waiting for an answer."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.data = Path(self.tmp.name)
        self._saved = {k: os.environ.get(k) for k in
                       ("AGENT_CORP_DATA", "AGENT_CORP_BOT_DB",
                        "AGENT_CORP_API_KEY", "AGENT_CORP_API_KEY_FILE")}
        os.environ["AGENT_CORP_DATA"] = str(self.data)
        os.environ["AGENT_CORP_BOT_DB"] = str(self.data / "bot.sqlite")
        os.environ["AGENT_CORP_API_KEY"] = OPERATOR_KEY
        os.environ.pop("AGENT_CORP_API_KEY_FILE", None)
        self._reset_engines()
        self.addCleanup(self._restore_env)
        self.addCleanup(self._reset_engines)
        self.addCleanup(self.tmp.cleanup)

        self.runtime = _FakeRuntime()
        self.addCleanup(self.runtime.stop)

        from fastapi.testclient import TestClient

        from app.main import app

        self.client = TestClient(app)
        self.addCleanup(self.client.close)

        self.alice = self._make_customer("Alice Ltd")
        self.bob = self._make_customer("Bob Ltd")
        self._make_rows()

    # -- plumbing ---------------------------------------------------------

    def _restore_env(self) -> None:
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def _reset_engines(self) -> None:
        from app import bot_models as bm
        from app import db

        for mod in (bm, db):
            engine = getattr(mod, "_engine", None)
            if engine is not None:
                engine.dispose()
            for attr in ("_engine", "_bot_engine"):
                setattr(mod, attr, None)
            for attr in ("_SessionLocal", "_bot_SessionLocal"):
                setattr(mod, attr, None)

    def _headers(self, key: str | None) -> dict[str, str]:
        return {"X-API-Key": key} if key else {}

    def _operator(self) -> dict[str, str]:
        return {"X-API-Key": OPERATOR_KEY}

    def _make_customer(self, name: str) -> dict[str, str]:
        r = self.client.post("/api/v2/customers",
                             json={"display_name": name},
                             headers=self._operator())
        self.assertEqual(r.status_code, 200,
                         "no customer identity to scope to: %s %s"
                         % (r.status_code, r.text[:200]))
        body = r.json()
        return {"id": body["id"], "key": body["api_key"]}

    # -- the fixture ------------------------------------------------------

    def _make_rows(self) -> None:
        from app import bot_models as bm
        from app import db

        volume = self.data / "companies" / COMPANY
        volume.mkdir(parents=True, exist_ok=True)
        with db.make_session() as s:
            s.add(db.Company(
                id=COMPANY, name="Fake Corp", volume_path=str(volume),
                network_alias=COMPANY, base_url=self.runtime.url,
                container_port=self.runtime.port, status="running"))
            s.commit()
        with bm.get_bot_session() as s:
            now = time.time()
            s.add(bm.Thread(
                id=THREAD_ALICE, title="Alice's landing page",
                brief="do the thing", assigned_bots=[f"legacy:{COMPANY}"],
                legacy_job_id=TASK_ALICE, owner_user_id=self.alice["id"],
                state="open", created_at=now - 3600.0, updated_at=now))
            s.add(bm.Thread(
                id=THREAD_BOB, title="Bob's landing page",
                brief="do the other thing", assigned_bots=[f"legacy:{COMPANY}"],
                legacy_job_id=TASK_BOB, owner_user_id=self.bob["id"],
                state="open", created_at=now - 1800.0, updated_at=now))
            s.commit()
        self._write_interrupts()
        self._write_tasks()

    def _interrupt(self, iid: str, task_id: str) -> dict:
        return {
            "id": iid, "task_id": task_id, "key": "qc_fix_direction",
            "question": "which fix should be made?",
            "type": "choice", "choices": ["accept", "revise"],
            "point": "qc_rejected", "context": {"subtask_id": "sub-1"},
            "created_at": 1700000000.0, "created_by": "QC",
            "status": "open", "answer": None, "answered_at": None,
            "answered_by": "",
        }

    def _write_interrupts(self) -> None:
        """The kernel's own file: one open interrupt per job."""
        volume = self.data / "companies" / COMPANY
        payload = {"version": 1, "interrupts": [
            self._interrupt(INT_ALICE, TASK_ALICE),
            self._interrupt(INT_BOB, TASK_BOB),
        ]}
        (volume / "interrupts.json").write_text(
            json.dumps(payload, indent=2), encoding="utf-8")

    def _write_tasks(self) -> None:
        """The kernel's own task store: both jobs wait on their
        interrupt."""
        volume = self.data / "companies" / COMPANY
        tasks = []
        for task_id, iid in ((TASK_ALICE, INT_ALICE), (TASK_BOB, INT_BOB)):
            tasks.append({
                "id": task_id, "state": "qc_review",
                "created_by": "v2-bridge", "spec": {
                    "text": "do the thing",
                    "interrupt": {
                        "id": iid, "key": "qc_fix_direction",
                        "question": "which fix should be made?",
                        "type": "choice", "choices": ["accept", "revise"],
                        "point": "qc_rejected", "raised_at": 1700000000.0,
                        "status": "open",
                    },
                },
                "notes": [],
            })
        (volume / "tasks.json").write_text(
            json.dumps({"tasks": tasks}, indent=2), encoding="utf-8")

    # -- helpers ----------------------------------------------------------

    def _list(self, thread_id: str, key: str | None) -> dict:
        r = self.client.get(f"/api/v2/threads/{thread_id}/interrupts",
                            headers=self._headers(key))
        return {"status": r.status_code, "body": r.json()}

    def _answer(self, thread_id: str, iid: str, value, key: str | None) -> dict:
        r = self.client.post(
            f"/api/v2/threads/{thread_id}/interrupts/{iid}/answer",
            json={"value": value}, headers=self._headers(key))
        try:
            body = r.json()
        except Exception:  # noqa: BLE001
            body = {"raw": r.text[:200]}
        return {"status": r.status_code, "body": body}


class TestReadingTheInterrupts(_InterruptCase):

    def test_the_open_interrupts_are_listed(self) -> None:
        out = self._list(THREAD_ALICE, self.alice["key"])
        self.assertEqual(out["status"], 200, out["body"])
        self.assertEqual(out["body"]["count"], 1)
        one = out["body"]["interrupts"][0]
        self.assertEqual(one["id"], INT_ALICE)
        self.assertEqual(one["key"], "qc_fix_direction")
        self.assertEqual(one["type"], "choice")
        self.assertEqual(one["choices"], ["accept", "revise"])
        self.assertEqual(one["question"], "which fix should be made?")
        # The kernel's own marker says the job is waiting.
        self.assertEqual(out["body"]["waiting"]["id"], INT_ALICE)

    def test_a_customer_cannot_read_another_customers_interrupts(self) -> None:
        out = self._list(THREAD_BOB, self.alice["key"])
        self.assertEqual(
            out["status"], 404,
            "a customer read another customer's interrupts: %s" % out["body"])
        # The route is not broken for its owner.
        owner = self._list(THREAD_BOB, self.bob["key"])
        self.assertEqual(owner["status"], 200, owner["body"])
        self.assertEqual(owner["body"]["count"], 1)

    def test_a_job_with_no_interrupts_is_an_empty_list(self) -> None:
        volume = self.data / "companies" / COMPANY
        (volume / "interrupts.json").unlink()
        out = self._list(THREAD_ALICE, self.alice["key"])
        self.assertEqual(out["status"], 200, out["body"])
        self.assertEqual(out["body"]["interrupts"], [])


class TestAnsweringAnInterrupt(_InterruptCase):

    def test_a_typed_answer_resumes_the_job(self) -> None:
        out = self._answer(THREAD_ALICE, INT_ALICE, "revise", self.alice["key"])
        self.assertEqual(out["status"], 200, out["body"])
        self.assertEqual(out["body"]["answer"], "revise")
        self.assertTrue(out["body"]["resumed"], out["body"])
        # The runtime really was told to carry on.
        calls = self.runtime.resume_calls()
        self.assertEqual(len(calls), 1, calls)
        self.assertIn(TASK_ALICE, calls[0]["path"])
        self.assertIn("revise", calls[0]["body"])
        # And the interrupt is no longer open.
        after = self._list(THREAD_ALICE, self.alice["key"])
        self.assertEqual(after["body"]["count"], 0)
        self.assertEqual(len(after["body"]["answered"]), 1)
        self.assertEqual(after["body"]["answered"][0]["answer"], "revise")

    def test_a_wrong_typed_answer_is_refused(self) -> None:
        out = self._answer(THREAD_ALICE, INT_ALICE, 42, self.alice["key"])
        self.assertEqual(out["status"], 400, out["body"])
        self.assertIn("number", str(out["body"]).lower())
        # The interrupt stays OPEN.
        after = self._list(THREAD_ALICE, self.alice["key"])
        self.assertEqual(after["body"]["count"], 1)
        self.assertEqual(after["body"]["interrupts"][0]["id"], INT_ALICE)
        # And the job was not told to carry on.
        self.assertEqual(self.runtime.resume_calls(), [])

    def test_an_answer_outside_the_choices_is_refused(self) -> None:
        out = self._answer(THREAD_ALICE, INT_ALICE, "ship it",
                           self.alice["key"])
        self.assertEqual(out["status"], 400, out["body"])
        after = self._list(THREAD_ALICE, self.alice["key"])
        self.assertEqual(after["body"]["count"], 1)

    def test_answering_twice_is_refused(self) -> None:
        first = self._answer(THREAD_ALICE, INT_ALICE, "accept", self.alice["key"])
        self.assertEqual(first["status"], 200, first["body"])
        second = self._answer(THREAD_ALICE, INT_ALICE, "revise", self.alice["key"])
        self.assertEqual(
            second["status"], 409,
            "an interrupt was answered twice: %s" % second["body"])
        # The FIRST answer stands.
        after = self._list(THREAD_ALICE, self.alice["key"])
        self.assertEqual(after["body"]["answered"][0]["answer"], "accept")

    def test_an_answer_without_a_value_is_refused(self) -> None:
        r = self.client.post(
            f"/api/v2/threads/{THREAD_ALICE}/interrupts/{INT_ALICE}/answer",
            json={}, headers=self._headers(self.alice["key"]))
        self.assertEqual(r.status_code, 400, r.text[:200])

    def test_an_unknown_interrupt_is_a_404(self) -> None:
        out = self._answer(THREAD_ALICE, "int-nope", "accept", self.alice["key"])
        self.assertEqual(out["status"], 404, out["body"])


class TestTheInterruptIsScoped(_InterruptCase):

    def test_a_customer_cannot_answer_another_customers_interrupt(self) -> None:
        """THE hole. Answering somebody else's interrupt is writing on
        somebody else's job."""
        out = self._answer(THREAD_BOB, INT_BOB, "accept", self.alice["key"])
        self.assertEqual(
            out["status"], 404,
            "a customer answered another customer's interrupt: %s" % out["body"])
        # Bob's interrupt is untouched.
        after = self._list(THREAD_BOB, self.bob["key"])
        self.assertEqual(after["body"]["count"], 1)
        self.assertEqual(after["body"]["interrupts"][0]["status"], "open")
        # And the route is not broken for its owner.
        owner = self._answer(THREAD_BOB, INT_BOB, "accept", self.bob["key"])
        self.assertEqual(owner["status"], 200, owner["body"])

    def test_a_customer_cannot_answer_another_customers_thread(self) -> None:
        """Alice's own interrupt id, on Bob's thread: still a 404."""
        out = self._answer(THREAD_BOB, INT_ALICE, "accept", self.alice["key"])
        self.assertEqual(
            out["status"], 404,
            "a customer answered through another customer's thread: %s"
            % out["body"])
        # Alice's own interrupt, on her own thread, still works.
        own = self._answer(THREAD_ALICE, INT_ALICE, "accept", self.alice["key"])
        self.assertEqual(own["status"], 200, own["body"])

    def test_the_operator_can_answer_any_job(self) -> None:
        out = self._answer(THREAD_BOB, INT_BOB, "accept", OPERATOR_KEY)
        self.assertEqual(out["status"], 200, out["body"])
        self.assertTrue(out["body"]["resumed"], out["body"])


if __name__ == "__main__":
    unittest.main()
