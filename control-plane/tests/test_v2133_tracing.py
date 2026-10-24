"""v2.2.132: the trace route, and the tenant scoping around it.

v2.2.132. The dashboard could show that a job ran and what it produced.
It could not show WHY: there was no record of which model answered, how
many tokens that cost, how long it took, or which tool call failed.
LangSmith has that record. We did not.

These tests are the regression net for the hole that record left, and
for the hole the route itself could have opened:

  * the trace of a job is returned, oldest span first;
  * a customer may read THEIR OWN job's trace and nobody else's --
    somebody else's job is a 404, not a 403, because a 403 would tell
    the caller that the job EXISTS;
  * one span can be fetched on its own, and only by somebody who may
    see the job it belongs to.

They fail on the old code: there was no trace route at all, so the
route is a 404 for everybody -- including the owner.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

OPERATOR_KEY = "operator-key-for-the-trace-tests"
LEGACY_ID = "co-trace"
TASK_ID = "task-trace"
SPAN_ID = "span-0001"
SPAN_ID_2 = "span-0002"


def _span(span_id: str, kind: str, model: str, at: float,
          input_tokens: int = 13, output_tokens: int = 5) -> dict:
    return {
        "id": span_id,
        "kind": kind,
        "role": "Copywriter",
        "task_id": TASK_ID,
        "company_id": LEGACY_ID,
        "model": model,
        "name": "" if kind == "model_call" else "write_file",
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "started_at": at,
        "duration_ms": 42.5,
        "failed": False,
        "error": "",
        "attributes": {"provider": "minimax"},
    }


class _TraceTestCase(unittest.TestCase):
    """A control plane on a throwaway database, with a traced job."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old: dict[str, str | None] = {}
        for name, value in (
            ("AGENT_CORP_DATA", self.tmp.name),
            ("AGENT_CORP_BOT_DB", str(Path(self.tmp.name) / "bot.sqlite")),
            ("AGENT_CORP_API_KEY", OPERATOR_KEY),
        ):
            self._old[name] = os.environ.get(name)
            os.environ[name] = value
        os.environ.pop("AGENT_CORP_API_KEY_FILE", None)

        # A legacy company with one job, and the trace of that job.
        company = Path(self.tmp.name) / "companies" / LEGACY_ID
        (company / "traces" / TASK_ID).mkdir(parents=True, exist_ok=True)
        (company / "tasks.json").write_text(json.dumps({"tasks": [
            {"id": TASK_ID, "state": "in_progress", "title": "a job",
             "created_by": "v2-bridge", "spec": {"text": "the brief"}},
        ]}), encoding="utf-8")
        self._write_span(SPAN_ID, _span(SPAN_ID, "model_call", "MiniMax-M3",
                                        100.0))
        self._write_span(SPAN_ID_2, _span(SPAN_ID_2, "tool_call", "", 200.0))

        from fastapi.testclient import TestClient

        from app.main import app

        self.client = TestClient(app)
        self._make_customer("Alice Ltd")
        self._make_customer("Bob Ltd")
        self._open_thread(self.alice["id"], "Alice's landing page")

    def tearDown(self) -> None:
        for name, value in self._old.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        from app import bot_models, db

        for engine in (getattr(bot_models, "_engine", None),
                       getattr(db, "_engine", None)):
            if engine is not None:
                engine.dispose()
        for mod in (bot_models, db):
            for attr in ("_engine", "_bot_engine"):
                setattr(mod, attr, None)
            setattr(mod, "_SessionLocal", None)
            setattr(mod, "_bot_SessionLocal", None)
        self.tmp.cleanup()

    # -- helpers --------------------------------------------------------

    def _write_span(self, span_id: str, span: dict) -> None:
        directory = (Path(self.tmp.name) / "companies" / LEGACY_ID
                     / "traces" / TASK_ID)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{span_id}.json").write_text(
            json.dumps(span, indent=2), encoding="utf-8")

    def _headers(self, key: str | None) -> dict[str, str]:
        return {"X-API-Key": key} if key else {}

    def _operator(self) -> dict[str, str]:
        return {"X-API-Key": OPERATOR_KEY}

    def _make_customer(self, name: str) -> None:
        r = self.client.post("/api/v2/customers",
                             json={"display_name": name},
                             headers=self._operator())
        self.assertEqual(r.status_code, 200,
                         f"could not create a customer: {r.status_code} "
                         f"{r.text[:200]}")
        body = r.json()
        setattr(self, body["display_name"].split()[0].lower(), {
            "id": body["id"], "key": body["api_key"],
        })

    def _open_thread(self, owner_user_id: str, title: str) -> None:
        from app.bot_models import Thread, get_bot_session

        with get_bot_session() as s:
            s.add(Thread(
                id="thread-trace", title=title, brief="the brief",
                owner_user_id=owner_user_id,
                assigned_bots=[f"legacy:{LEGACY_ID}"],
                legacy_job_id=TASK_ID, state="open",
            ))
            s.commit()


class TestTheTraceOfAJob(_TraceTestCase):
    """The trace is the record of what the kernel actually did."""

    def test_the_trace_route_returns_the_spans(self) -> None:
        r = self.client.get("/api/v2/threads/thread-trace/trace",
                            headers=self._headers(self.alice["key"]))
        self.assertEqual(r.status_code, 200,
                         f"the owner cannot read their own trace: "
                         f"{r.status_code} {r.text[:200]}")
        body = r.json()
        self.assertEqual(body["legacy_company_id"], LEGACY_ID)
        self.assertEqual(body["legacy_task_id"], TASK_ID)
        spans = body["spans"]
        self.assertEqual(len(spans), 2,
                         "the trace did not carry the job's spans")
        self.assertEqual(spans[0]["kind"], "model_call")
        self.assertEqual(spans[0]["model"], "MiniMax-M3")
        self.assertEqual(spans[0]["input_tokens"], 13)
        self.assertEqual(spans[0]["output_tokens"], 5)
        self.assertEqual(spans[1]["kind"], "tool_call")
        self.assertEqual(spans[1]["name"], "write_file")

    def test_the_spans_are_oldest_first(self) -> None:
        r = self.client.get("/api/v2/threads/thread-trace/trace",
                            headers=self._headers(self.alice["key"]))
        stamps = [s["started_at"] for s in r.json()["spans"]]
        self.assertEqual(stamps, sorted(stamps),
                         "the trace is not in the order it happened")

    def test_one_span_can_be_fetched_on_its_own(self) -> None:
        r = self.client.get(f"/api/v2/traces/{SPAN_ID}",
                            headers=self._headers(self.alice["key"]))
        self.assertEqual(r.status_code, 200,
                         f"the owner cannot read their own span: "
                         f"{r.status_code} {r.text[:200]}")
        self.assertEqual(r.json()["id"], SPAN_ID)
        self.assertEqual(r.json()["model"], "MiniMax-M3")

    def test_the_operator_sees_the_trace(self) -> None:
        r = self.client.get("/api/v2/threads/thread-trace/trace",
                            headers=self._operator())
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertEqual(len(r.json()["spans"]), 2)


class TestTheTraceIsScoped(_TraceTestCase):
    """A trace is a fact about ONE job. It is not the caller's to read
    unless it is their job."""

    def test_a_customer_cannot_read_another_customers_trace(self) -> None:
        r = self.client.get("/api/v2/threads/thread-trace/trace",
                            headers=self._headers(self.bob["key"]))
        self.assertEqual(
            r.status_code, 404,
            "a customer read another customer's trace: %s %s"
            % (r.status_code, r.text[:200]))
        self.assertNotIn("MiniMax-M3", r.text,
                         "the refused trace still leaked its contents")

    def test_a_customer_cannot_read_another_customers_span(self) -> None:
        r = self.client.get(f"/api/v2/traces/{SPAN_ID}",
                            headers=self._headers(self.bob["key"]))
        self.assertEqual(
            r.status_code, 404,
            "a customer read another customer's span: %s %s"
            % (r.status_code, r.text[:200]))
        self.assertNotIn("MiniMax-M3", r.text,
                         "the refused span still leaked its contents")

    def test_a_span_that_does_not_exist_is_a_404(self) -> None:
        r = self.client.get("/api/v2/traces/span-nope",
                            headers=self._headers(self.alice["key"]))
        self.assertEqual(r.status_code, 404, r.text[:200])


class TestTheLiveTextOfAJob(_TraceTestCase):
    """The text an agent is writing travels with the activity view."""

    def test_the_activity_carries_the_text_being_written(self) -> None:
        streams = Path(self.tmp.name) / "companies" / LEGACY_ID / "streams"
        streams.mkdir(parents=True, exist_ok=True)
        with (streams / f"{TASK_ID}.jsonl").open("w", encoding="utf-8") as f:
            f.write(json.dumps({"at": 100.0, "kind": "start",
                                "role": "Copywriter", "task_id": TASK_ID,
                                "model": "MiniMax-M3", "text": ""}) + "\n")
            f.write(json.dumps({"at": 101.0, "kind": "delta",
                                "role": "Copywriter", "task_id": TASK_ID,
                                "model": "MiniMax-M3", "text": "the half"}) + "\n")
        r = self.client.get("/api/v2/threads/thread-trace/activity",
                            headers=self._headers(self.alice["key"]))
        self.assertEqual(r.status_code, 200, r.text[:200])
        stream = r.json().get("stream")
        self.assertIsNotNone(stream,
                             "the live text did not reach the activity view")
        self.assertEqual(stream["text"], "the half")
        self.assertEqual(stream["role"], "Copywriter")
        self.assertTrue(stream["partial"])


if __name__ == "__main__":
    unittest.main()
