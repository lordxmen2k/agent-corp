"""Regression tests: the control plane can stop spending, cancel a job,
tell the customer, and be measured.

v2.2.132. Four capabilities that did not exist:

* a SPEND GATE -- the credits were measured (``/api/companies/{id}/meter``)
  and never enforced, so a runaway job spent real money with no
  ceiling;
* a CANCEL -- there was no way to stop a running job;
* a NOTIFICATION -- nothing told a customer that a job was ready;
* METRICS -- there was no ``/api/metrics``, no counter, and no way to
  see an error rate.

Every test below FAILS on the old code:

* the old dispatch handed the job to a company that had no credits left
  -- it returned 200 where these tests expect 402;
* the old control plane had no ``/api/v2/spend-gate``, no
  ``/api/v2/threads/{id}/cancel``, no ``/api/v2/notify/*`` and no
  ``/api/metrics`` -- every one of them is a 404 where these tests
  expect a 200;
* the old poll read a retired runtime task as "done", so a cancelled
  job came back to life.

The fixtures are REAL: a real SQLite control plane, a real HTTP server
standing in for the company runtime (so a dispatch really lands and a
retire really reaches the runtime), and a real HTTP server standing in
for the customer's webhook (so a notification really goes out over the
wire).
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

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.bot_models as bm  # noqa: E402
import app.db as db  # noqa: E402
from app.bot_models import Thread  # noqa: E402

COMPANY = "co-fake"
THREAD = "thread-fake-1"
THREAD_TWO = "thread-fake-2"
THREAD_THREE = "thread-fake-3"
TASK = "task-fake-1"
STARTING_BALANCE = 1000.0


# --------------------------------------------------------------------------
# The fake company runtime
# --------------------------------------------------------------------------

class _FakeRuntime:
    """A stand-in for a company runtime.

    It answers POST /api/jobs with a task id, so a dispatch really
    lands, and it records every call, so a test can assert that the
    runtime was really told to retire a job.
    """

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.task_state = "submitted"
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

            def _record(self, method: str) -> str:
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length).decode("utf-8", "replace") if length else ""
                with runtime._lock:
                    runtime.calls.append({"method": method, "path": self.path,
                                          "body": body})
                return body

            def _reply(self, payload: dict, status: int = 200) -> None:
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self) -> None:
                self._record("POST")
                if self.path.rstrip("/").endswith("/retire"):
                    runtime.task_state = "retired"
                    self._reply({"retired": TASK})
                    return
                self._reply({"task_id": TASK, "state": runtime.task_state})

            def do_GET(self) -> None:
                self._record("GET")
                self._reply({"ok": True, "state": runtime.task_state})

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
        self._server.shutdown()
        self._server.server_close()


# --------------------------------------------------------------------------
# The fake customer webhook
# --------------------------------------------------------------------------

class _FakeWebhook:
    """A stand-in for the customer's webhook endpoint.

    It can be told to fail the first N deliveries, so "a broken
    webhook" is a real broken webhook and not a mock of one.
    """

    def __init__(self, fail_times: int = 0) -> None:
        self.deliveries: list[dict] = []
        self.fail_times = fail_times
        self._lock = threading.Lock()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._thread = threading.Thread(target=self._server.serve_forever,
                                        daemon=True)
        self._thread.start()

    def _handler(self):
        webhook = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                try:
                    body = json.loads(raw.decode("utf-8"))
                except Exception:  # noqa: BLE001
                    body = {"raw": raw.decode("utf-8", "replace")}
                with webhook._lock:
                    webhook.deliveries.append({
                        "body": body,
                        "event": self.headers.get("X-Agent-Corp-Event"),
                        "delivery": self.headers.get("X-Agent-Corp-Delivery"),
                        "signature": self.headers.get("X-Agent-Corp-Signature"),
                    })
                    fail = len(webhook.deliveries) <= webhook.fail_times
                status = 500 if fail else 200
                out = json.dumps({"ok": not fail}).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

        return Handler

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{int(self._server.server_address[1])}/hook"

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()


# --------------------------------------------------------------------------
# The fixture
# --------------------------------------------------------------------------

class _ControlPlaneCase(unittest.TestCase):
    """A control plane with a real database, a real company runtime and
    a real webhook."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.data = Path(self.tmp.name)
        self._saved_env = {k: os.environ.get(k) for k in
                           ("AGENT_CORP_DATA", "AGENT_CORP_BOT_DB",
                            "AGENT_CORP_API_KEY", "AGENT_CORP_WEBHOOK_URL",
                            "AGENT_CORP_SPEND_FLOOR")}
        os.environ["AGENT_CORP_DATA"] = str(self.data)
        os.environ["AGENT_CORP_BOT_DB"] = str(self.data / "bot.sqlite")
        os.environ.pop("AGENT_CORP_API_KEY", None)
        os.environ.pop("AGENT_CORP_WEBHOOK_URL", None)
        os.environ.pop("AGENT_CORP_SPEND_FLOOR", None)
        self._reset_engines()
        self.addCleanup(self._restore_env)
        self.addCleanup(self._reset_engines)
        self.addCleanup(self.tmp.cleanup)

        self.runtime = _FakeRuntime()
        self.addCleanup(self.runtime.stop)
        self.webhook = _FakeWebhook()
        self.addCleanup(self.webhook.stop)

        self._make_rows()
        from fastapi.testclient import TestClient

        from app.main import app

        # Importing the control plane loads config/secrets.env, which
        # sets a real AGENT_CORP_API_KEY. These tests are about the
        # control plane's BEHAVIOUR, not about its key, so the key is
        # taken back out -- otherwise every request would be a 401 and
        # every assertion would be about the key instead.
        os.environ.pop("AGENT_CORP_API_KEY", None)
        os.environ.pop("AGENT_CORP_API_KEY_FILE", None)
        self.client = TestClient(app)

    def tearDown(self) -> None:
        try:
            self.client.close()
        except Exception:  # noqa: BLE001
            pass

    # -- plumbing --------------------------------------------------------

    def _restore_env(self) -> None:
        for key, value in self._saved_env.items():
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

    def _make_rows(self) -> None:
        volume = self.data / "companies" / COMPANY
        volume.mkdir(parents=True, exist_ok=True)
        (volume / "meter.json").write_text(
            json.dumps({"input_tokens": 10, "output_tokens": 5,
                        "total_tokens": 15, "credits": 0.0, "recent": []}),
            encoding="utf-8")
        with db.make_session() as s:
            s.add(db.Company(
                id=COMPANY, name="Fake Corp", volume_path=str(volume),
                network_alias=COMPANY, base_url=self.runtime.url,
                container_port=self.runtime.port, status="running"))
            s.add(db.CreditAccount(
                company_id=COMPANY, starting_balance=STARTING_BALANCE,
                current_balance=STARTING_BALANCE, total_spent=0.0))
            s.commit()
        with bm.get_bot_session() as s:
            now = time.time()
            s.add(Thread(
                id=THREAD, title="a fake job", brief="do the thing",
                assigned_bots=[f"legacy:{COMPANY}"], legacy_job_id=TASK,
                state="open", created_at=now - 3600.0, updated_at=now))
            s.add(Thread(
                id=THREAD_TWO, title="another fake job", brief="do the other",
                assigned_bots=[f"legacy:{COMPANY}"], legacy_job_id="",
                state="open", created_at=now - 1800.0, updated_at=now))
            s.add(Thread(
                id=THREAD_THREE, title="a job nobody sent", brief="later",
                assigned_bots=[f"legacy:{COMPANY}"], legacy_job_id="",
                state="open", created_at=now - 600.0, updated_at=now))
            s.commit()

    # -- helpers ---------------------------------------------------------

    def _spend_everything(self) -> None:
        """The company's meter says it has burned its whole balance."""
        volume = self.data / "companies" / COMPANY
        (volume / "meter.json").write_text(
            json.dumps({"input_tokens": 10, "output_tokens": 5,
                        "total_tokens": 15, "credits": STARTING_BALANCE,
                        "recent": []}),
            encoding="utf-8")

    def _write_tasks_json(self, state: str, note: str = "") -> None:
        """What the runtime's own task store says."""
        volume = self.data / "companies" / COMPANY
        (volume / "tasks.json").write_text(json.dumps({"tasks": [{
            "id": TASK, "state": state, "created_by": "v2-bridge",
            "spec": {"text": "do the thing"},
            "notes": ([{"text": note}] if note else []),
        }]}), encoding="utf-8")

    def _thread_state(self, thread_id: str = THREAD) -> str:
        with bm.get_bot_session() as s:
            row = s.query(Thread).filter_by(id=thread_id).first()
            return row.state if row else ""

    def _gate(self) -> dict:
        r = self.client.get(f"/api/v2/spend-gate/{COMPANY}")
        self.assertEqual(200, r.status_code)
        return r.json()

    def _configure_webhook(self, url: str | None = None) -> dict:
        r = self.client.put("/api/v2/notify/config", json={
            "url": url if url is not None else self.webhook.url,
            "enabled": True, "secret": "shhh"})
        self.assertEqual(200, r.status_code)
        return r.json()

    def _make_due(self, delivery_id: str) -> None:
        """Make a queued notification due again (the backoff is real)."""
        from app import notify

        with notify._session() as s:
            row = s.query(notify.NotificationOutbox).filter_by(
                id=delivery_id).first()
            row.next_attempt_at = 0.0
            s.commit()


# --------------------------------------------------------------------------
# The spend gate
# --------------------------------------------------------------------------

class TestTheSpendGate(_ControlPlaneCase):

    def test_a_company_over_its_floor_gets_no_new_work(self) -> None:
        """The regression: the credits were measured and never enforced,
        so the job went out anyway and the money kept going."""
        self._spend_everything()
        r = self.client.post(f"/api/v2/threads/{THREAD}/dispatch")
        self.assertEqual(402, r.status_code)
        self.assertIn("spend floor", r.json()["detail"])
        # and the runtime never saw the job
        self.assertEqual([], [p for p in self.runtime.paths()
                              if p.endswith("/api/jobs")])

    def test_the_gate_says_why_it_is_closed(self) -> None:
        self._spend_everything()
        data = self._gate()
        self.assertTrue(data["blocked"])
        self.assertFalse(data["allowed"])
        self.assertEqual(0.0, data["balance"])
        self.assertEqual(0.0, data["floor"])
        self.assertIn("spend floor", data["reason"])

    def test_a_company_with_credits_gets_its_work(self) -> None:
        r = self.client.post(f"/api/v2/threads/{THREAD}/dispatch")
        self.assertEqual(200, r.status_code)
        self.assertEqual(TASK, r.json()["legacy_job_id"])
        self.assertTrue([p for p in self.runtime.paths()
                         if p.endswith("/api/jobs")])

    def test_a_recharge_opens_the_gate_again(self) -> None:
        """A gate that can only close is a brake with no reverse gear."""
        self._spend_everything()
        self.assertTrue(self._gate()["blocked"])
        r = self.client.post(f"/api/companies/{COMPANY}/recharge",
                             json={"amount": 500.0})
        self.assertEqual(200, r.status_code)
        self.assertFalse(self._gate()["blocked"])
        r = self.client.post(f"/api/v2/threads/{THREAD}/dispatch")
        self.assertEqual(200, r.status_code)

    def test_the_floor_is_configurable(self) -> None:
        r = self.client.put(f"/api/v2/spend-gate/{COMPANY}",
                            json={"floor": 100.0, "reason": "weekly cap"})
        self.assertEqual(200, r.status_code)
        data = self._gate()
        self.assertEqual(100.0, data["floor"])
        # 1000 credits left, a floor of 100 -> still open
        self.assertFalse(data["blocked"])
        self._spend_everything()
        data = self._gate()
        self.assertTrue(data["blocked"])
        self.assertIn("weekly cap", data["reason"])

    def test_a_running_job_is_stopped_when_the_gate_closes(self) -> None:
        """A gate that only stops NEW work leaves the runaway running --
        and the runaway is the expensive one."""
        r = self.client.post(f"/api/v2/threads/{THREAD}/dispatch")
        self.assertEqual(200, r.status_code)
        self._spend_everything()
        r = self.client.post(f"/api/v2/spend-gate/{COMPANY}/enforce")
        self.assertEqual(200, r.status_code)
        data = r.json()
        self.assertTrue(data["blocked"])
        stopped = data["in_flight"]["stopped"]
        self.assertIn(THREAD, [s["thread_id"] for s in stopped])
        # the runtime was really told to retire the job
        self.assertTrue([p for p in self.runtime.paths() if "/retire" in p])
        # and the job is terminal, not limbo
        self.assertEqual("cancelled", self._thread_state())

    def test_a_company_without_a_credit_account_has_no_invented_balance(self) -> None:
        """The control plane never fabricates a number it did not read."""
        with db.make_session() as s:
            s.query(db.CreditAccount).filter_by(company_id=COMPANY).delete()
            s.commit()
        data = self._gate()
        self.assertIsNone(data["balance"])
        self.assertFalse(data["blocked"])
        self.assertIn("no credit account", data["reason"])

    def test_the_meter_endpoint_still_works(self) -> None:
        r = self.client.get(f"/api/companies/{COMPANY}/meter")
        self.assertEqual(200, r.status_code)
        data = r.json()
        self.assertEqual(STARTING_BALANCE, data["credit_account"]["starting"])
        self.assertIn("meter", data)
        # and it now also says where the gate stands
        self.assertIn("spend_gate", data)
        self.assertEqual(STARTING_BALANCE, data["spend_gate"]["balance"])
        self.assertFalse(data["spend_gate"]["blocked"])


# --------------------------------------------------------------------------
# Cancelling a running job
# --------------------------------------------------------------------------

class TestCancel(_ControlPlaneCase):

    def test_cancelling_a_running_job_is_terminal(self) -> None:
        r = self.client.post(f"/api/v2/threads/{THREAD}/dispatch")
        self.assertEqual(200, r.status_code)
        r = self.client.post(f"/api/v2/threads/{THREAD}/cancel",
                             json={"reason": "the customer changed their mind"})
        self.assertEqual(200, r.status_code)
        data = r.json()
        self.assertEqual("cancelled", data["state"])
        self.assertEqual("the customer changed their mind", data["reason"])
        # the runtime was really told to stop the job
        self.assertTrue(data["runtime_stop"]["ok"])
        self.assertTrue([p for p in self.runtime.paths() if "/retire" in p])
        # the thread row is terminal
        self.assertEqual("cancelled", self._thread_state())

    def test_a_cancelled_job_is_not_dispatched_again(self) -> None:
        """Otherwise the cancel is a label, not a brake."""
        r = self.client.post(f"/api/v2/threads/{THREAD}/cancel")
        self.assertEqual(200, r.status_code)
        before = len(self.runtime.calls)
        r = self.client.post(f"/api/v2/threads/{THREAD}/dispatch")
        self.assertEqual(409, r.status_code)
        self.assertEqual(before, len(self.runtime.calls))

    def test_a_cancelled_job_is_not_resurrected_by_a_poll(self) -> None:
        """The regression: the runtime's retired task reads back as
        'retired', which the state map turns into 'done' -- so a
        cancelled job looked like it had shipped."""
        self._write_tasks_json("retired", note="retired by the operator")
        r = self.client.post(f"/api/v2/threads/{THREAD}/cancel")
        self.assertEqual(200, r.status_code)
        r = self.client.get(f"/api/v2/threads/{THREAD}/live")
        self.assertEqual(200, r.status_code)
        self.assertEqual("cancelled", r.json()["state"])
        self.assertEqual("cancelled", self._thread_state())

    def test_a_finished_job_cannot_be_cancelled(self) -> None:
        self._write_tasks_json("delivered")
        r = self.client.get(f"/api/v2/threads/{THREAD}/live")
        self.assertEqual("done", r.json()["state"])
        r = self.client.post(f"/api/v2/threads/{THREAD}/cancel")
        self.assertEqual(409, r.status_code)

    def test_cancelling_twice_is_the_same_answer(self) -> None:
        r = self.client.post(f"/api/v2/threads/{THREAD}/cancel")
        self.assertEqual(200, r.status_code)
        r = self.client.post(f"/api/v2/threads/{THREAD}/cancel")
        self.assertEqual(200, r.status_code)
        self.assertEqual("cancelled", r.json()["state"])
        self.assertTrue(r.json()["already_cancelled"])

    def test_cancelling_an_unknown_job_is_a_404(self) -> None:
        r = self.client.post("/api/v2/threads/thread-nope/cancel")
        self.assertEqual(404, r.status_code)


# --------------------------------------------------------------------------
# Telling the customer
# --------------------------------------------------------------------------

class TestNotify(_ControlPlaneCase):

    def test_a_delivered_job_notifies_the_webhook(self) -> None:
        self._configure_webhook()
        self._write_tasks_json("delivered")
        r = self.client.get(f"/api/v2/threads/{THREAD}/live")
        self.assertEqual(200, r.status_code)
        self.assertEqual("done", r.json()["state"])
        self.assertEqual(1, self.client.post("/api/v2/notify/flush").json()["sent"])
        self.assertEqual(1, len(self.webhook.deliveries))
        delivery = self.webhook.deliveries[0]
        self.assertEqual("job.delivered", delivery["body"]["event"])
        self.assertEqual(THREAD, delivery["body"]["data"]["thread_id"])
        self.assertEqual("job.delivered", delivery["event"])

    def test_a_failed_job_notifies_the_webhook(self) -> None:
        self._configure_webhook()
        self._write_tasks_json("failed", note="the worker gave up")
        r = self.client.get(f"/api/v2/threads/{THREAD}/live")
        self.assertEqual(200, r.status_code)
        self.assertEqual("failed", r.json()["state"])
        self.assertEqual(1, self.client.post("/api/v2/notify/flush").json()["sent"])
        self.assertEqual("job.failed", self.webhook.deliveries[0]["body"]["event"])

    def test_the_notification_is_durable_before_anything_is_sent(self) -> None:
        """It is recorded, not fired and forgotten: a crash before the
        send loses nothing."""
        self._configure_webhook()
        self._write_tasks_json("delivered")
        self.client.get(f"/api/v2/threads/{THREAD}/live")
        self.assertEqual([], self.webhook.deliveries)
        outbox = self.client.get("/api/v2/notify/outbox").json()
        self.assertEqual(1, outbox["count"])
        row = outbox["notifications"][0]
        self.assertEqual("pending", row["status"])
        self.assertEqual(0, row["attempts"])
        self.assertEqual("job.delivered", row["event"])
        self.assertTrue(row["id"])

    def test_a_broken_webhook_does_not_block_the_delivery(self) -> None:
        """The regression: nothing could be delivered, so nothing was
        tried -- and the job could not ship either."""
        self._configure_webhook(url="http://127.0.0.1:1/hook")
        self._write_tasks_json("delivered")
        r = self.client.get(f"/api/v2/threads/{THREAD}/live")
        self.assertEqual(200, r.status_code)
        self.assertEqual("done", r.json()["state"])
        flushed = self.client.post("/api/v2/notify/flush").json()
        self.assertEqual(1, flushed["failed"])
        self.assertEqual(0, flushed["sent"])
        # the notification is still queued, with the error recorded
        row = self.client.get("/api/v2/notify/outbox").json()["notifications"][0]
        self.assertEqual("pending", row["status"])
        self.assertEqual(1, row["attempts"])
        self.assertTrue(row["last_error"])

    def test_a_failed_delivery_is_retried_until_it_is_delivered(self) -> None:
        """At least once: a delivery that did not happen is not a
        delivery, and it is not dropped either."""
        self.webhook.fail_times = 1
        self._configure_webhook()
        self._write_tasks_json("delivered")
        self.client.get(f"/api/v2/threads/{THREAD}/live")
        first = self.client.post("/api/v2/notify/flush").json()
        self.assertEqual(0, first["sent"])
        self.assertEqual(1, first["failed"])
        row = self.client.get("/api/v2/notify/outbox").json()["notifications"][0]
        self.assertEqual("pending", row["status"])
        # the retry is scheduled, so make it due again
        self._make_due(row["id"])
        second = self.client.post("/api/v2/notify/flush").json()
        self.assertEqual(1, second["sent"])
        self.assertEqual(2, len(self.webhook.deliveries))
        row = self.client.get("/api/v2/notify/outbox").json()["notifications"][0]
        self.assertEqual("sent", row["status"])
        self.assertEqual(2, row["attempts"])

    def test_the_same_job_is_not_announced_twice(self) -> None:
        self._configure_webhook()
        self._write_tasks_json("delivered")
        self.client.get(f"/api/v2/threads/{THREAD}/live")
        self.client.get(f"/api/v2/threads/{THREAD}/live")
        self.client.get(f"/api/v2/threads/{THREAD}/live")
        outbox = self.client.get("/api/v2/notify/outbox").json()
        self.assertEqual(1, outbox["count"])

    def test_a_notification_queued_before_the_webhook_existed_is_still_sent(self) -> None:
        """The job shipped before anybody configured a webhook. The
        notification is queued, not lost -- and it goes out when the
        webhook arrives."""
        self._write_tasks_json("delivered")
        self.client.get(f"/api/v2/threads/{THREAD}/live")
        self.assertEqual([], self.webhook.deliveries)
        row = self.client.get("/api/v2/notify/outbox").json()["notifications"][0]
        self.assertEqual("pending", row["status"])
        self._configure_webhook()
        self._make_due(row["id"])
        flushed = self.client.post("/api/v2/notify/flush").json()
        self.assertEqual(1, flushed["sent"])
        self.assertEqual(1, len(self.webhook.deliveries))

    def test_the_config_never_leaks_the_secret(self) -> None:
        self._configure_webhook()
        data = self.client.get("/api/v2/notify/config").json()
        self.assertNotIn("secret", data)
        self.assertTrue(data["secret_set"])
        self.assertNotIn("shhh", json.dumps(data))


# --------------------------------------------------------------------------
# Metrics
# --------------------------------------------------------------------------

class TestMetrics(_ControlPlaneCase):

    def _lifecycle(self) -> None:
        """Run one job through its whole life, so every counter has a
        real event behind it."""
        self.client.post(f"/api/v2/threads/{THREAD}/dispatch")
        self._write_tasks_json("delivered")
        self.client.get(f"/api/v2/threads/{THREAD}/live")
        self.client.post(f"/api/v2/threads/{THREAD_TWO}/cancel")
        self._write_tasks_json("failed",
                               note="minimax API key missing or invalid")
        self.client.get(f"/api/v2/threads/{THREAD}/live")

    def test_the_metrics_endpoint_publishes_the_counters(self) -> None:
        self._lifecycle()
        r = self.client.get("/api/metrics")
        self.assertEqual(200, r.status_code)
        self.assertIn("text/plain", r.headers["content-type"])
        body = r.text
        for name in ("agent_corp_jobs_dispatched_total",
                     "agent_corp_jobs_delivered_total",
                     "agent_corp_jobs_failed_total",
                     "agent_corp_jobs_cancelled_total",
                     "agent_corp_provider_errors_total",
                     "agent_corp_spend_credits",
                     "agent_corp_threads",
                     "agent_corp_oldest_unfinished_job_age_seconds"):
            self.assertIn(name, body)

    def test_the_counters_count_the_real_events(self) -> None:
        body = self.client.get("/api/metrics").text
        # nothing has happened yet, so nothing is counted
        self.assertNotIn('agent_corp_jobs_dispatched_total{company_id="%s"}' % COMPANY,
                         body)
        self._lifecycle()
        body = self.client.get("/api/metrics").text
        self.assertIn('agent_corp_jobs_dispatched_total{company_id="%s"} 1' % COMPANY,
                      body)
        self.assertIn('agent_corp_jobs_delivered_total{company_id="%s"} 1' % COMPANY,
                      body)
        self.assertIn('agent_corp_jobs_cancelled_total{company_id="%s"} 1' % COMPANY,
                      body)
        self.assertIn('agent_corp_provider_errors_total{company_id="%s",provider="minimax"} 1'
                      % COMPANY, body)

    def test_the_gauges_are_the_state_of_the_world(self) -> None:
        self._spend_everything()
        self.client.get(f"/api/v2/spend-gate/{COMPANY}")
        body = self.client.get("/api/metrics").text
        # the threads really there are counted by their real state
        self.assertIn('agent_corp_threads{state="open"} 3', body)
        # the spend is the real spend
        self.assertIn("agent_corp_spend_credits ", body)
        # the oldest unfinished job has an age
        self.assertIn("agent_corp_oldest_unfinished_job_age_seconds ", body)
        # and the closed gate is visible
        self.assertIn('agent_corp_spend_gate_blocked{company_id="%s"} 1' % COMPANY,
                      body)

    def test_a_failure_that_is_not_a_provider_failure_is_not_one(self) -> None:
        self._write_tasks_json("failed", note="the worker gave up after three tries")
        self.client.get(f"/api/v2/threads/{THREAD}/live")
        body = self.client.get("/api/metrics").text
        self.assertIn("agent_corp_jobs_failed_total", body)
        self.assertNotIn("agent_corp_provider_errors_total", body)

    def test_health_stays_a_cheap_open_liveness_probe(self) -> None:
        old = os.environ.get("AGENT_CORP_API_KEY")
        os.environ["AGENT_CORP_API_KEY"] = "s3cret-key"
        try:
            r = self.client.get("/api/health")
            self.assertEqual(200, r.status_code)
            self.assertEqual("ok", r.json()["status"])
            # the metrics are about the business: they need the key
            self.assertEqual(401, self.client.get("/api/metrics").status_code)
            self.assertEqual(200, self.client.get(
                "/api/metrics", headers={"X-API-Key": "s3cret-key"}).status_code)
        finally:
            if old is None:
                os.environ.pop("AGENT_CORP_API_KEY", None)
            else:
                os.environ["AGENT_CORP_API_KEY"] = old


if __name__ == "__main__":
    unittest.main()
