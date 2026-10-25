"""A job PARKED on the provider's plan limit is not a job waiting for
the customer.

v2.2.145. The kernel parks a job when the model's provider account
hits its periodic plan limit -- HTTP 402, "Token Plan usage limit has
been reached". Nothing is wrong with the job and nobody is needed: the
kernel resumes the job by itself when the provider's window resets,
and ends it if the job deadline passes.

THE LIVE PROOF of the defect: the control plane's state map had no
entry for "parked", so the poll fell through to the in-flight branch
and read the job's last task_event. The dashboard then said "Working
on it" for a job that was not working at all -- it was waiting on a
provider window that the customer cannot move. Mapping it onto
"awaiting_user" would have been worse: the dashboard would have shown
the customer a Release button for a job with no deliverable in it,
and pressing it would have shipped nothing.

So a parked job gets its OWN state, and the dashboard says so.

These tests use the same real fixtures the neighbouring control-plane
tests use: a real SQLite control plane, a real company volume on
disk, and the real poll -- no mock of the thing under test.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.bot_models as bm  # noqa: E402
import app.db as db  # noqa: E402
from app.bot_models import Thread  # noqa: E402
from app.thread_dispatch import poll_thread  # noqa: E402

COMPANY = "co-parked"
THREAD = "thread-parked"
TASK = "task-parked"


class _ParkedJobCase(unittest.TestCase):
    """One job, on a throwaway control plane, in whatever state the
    test writes onto the disk."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.data = Path(self.tmp.name)
        self._saved = {k: os.environ.get(k) for k in
                       ("AGENT_CORP_DATA", "AGENT_CORP_BOT_DB")}
        os.environ["AGENT_CORP_DATA"] = str(self.data)
        os.environ["AGENT_CORP_BOT_DB"] = str(self.data / "bot.sqlite")
        self._reset_engines()
        self.addCleanup(self._restore_env)
        self.addCleanup(self._reset_engines)
        self.addCleanup(self.tmp.cleanup)
        self._make_rows()

    # -- plumbing ---------------------------------------------------------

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

    def _make_rows(self) -> None:
        volume = self.data / "companies" / COMPANY
        volume.mkdir(parents=True, exist_ok=True)
        with db.make_session() as s:
            s.add(db.Company(
                id=COMPANY, name="Parked Corp", volume_path=str(volume),
                network_alias=COMPANY, base_url="http://127.0.0.1:1",
                container_port=1, status="running"))
            s.commit()
        with bm.get_bot_session() as s:
            now = time.time()
            s.add(Thread(
                id=THREAD, title="a job the provider parked",
                brief="do the thing",
                assigned_bots=[f"legacy:{COMPANY}"], legacy_job_id=TASK,
                state="open", created_at=now - 60.0, updated_at=now))
            s.commit()

    # -- helpers ----------------------------------------------------------

    def _write_task(self, state: str) -> None:
        """What the runtime's own task store says."""
        volume = self.data / "companies" / COMPANY
        (volume / "tasks.json").write_text(json.dumps({"tasks": [{
            "id": TASK, "state": state, "created_by": "v2-bridge",
            "spec": {"text": "do the thing"},
            "notes": [{"text": "Token Plan usage limit has been reached"}],
        }]}), encoding="utf-8")

    def _write_bus(self) -> None:
        """The conversation the job had before it was parked.

        The last task_event is the reason the old code was wrong: with
        no mapping for "parked" the poll read this and called the job
        "working:sales_review" -- a job that was not working at all.
        """
        volume = self.data / "companies" / COMPANY
        lines = [
            {"kind": "request",
             "body": {"from": "user", "text": "do the thing"}},
            {"kind": "task_event",
             "body": {"from": "ceo", "to": "sales_review",
                      "note": "sent for review"}},
        ]
        (volume / "messages.jsonl").write_text(
            "".join(json.dumps(m) + "\n" for m in lines), encoding="utf-8")

    def _thread_state(self) -> str:
        with bm.get_bot_session() as s:
            row = s.query(Thread).filter_by(id=THREAD).first()
            return row.state if row else ""


class TestAParkedJob(_ParkedJobCase):

    def test_a_parked_job_is_parked(self) -> None:
        """The rule: the provider's plan limit is a state of its own,
        and the customer is not the one being waited on."""
        self._write_task("parked")
        self._write_bus()
        self.assertEqual("parked", poll_thread(THREAD)["state"])

    def test_a_parked_job_is_not_waiting_on_the_customer(self) -> None:
        """The customer has nothing to answer, so the dashboard must
        not tell them they do -- and must not offer them a Release
        button for a job with no deliverable in it."""
        self._write_task("parked")
        self._write_bus()
        state = poll_thread(THREAD)["state"]
        self.assertNotEqual("awaiting_user", state)
        self.assertNotEqual("blocked", state)

    def test_a_parked_job_is_not_working(self) -> None:
        """The regression: with no mapping for "parked" the poll fell
        through to the in-flight branch and read the job's last
        task_event, so the dashboard said "Working on it" for a job
        that was not working -- it was parked on a provider window."""
        self._write_task("parked")
        self._write_bus()
        out = poll_thread(THREAD)
        self.assertFalse(str(out["state"]).startswith("working:"),
                         out["state"])
        self.assertEqual("legacy_task_state", out["derived_from"])

    def test_the_dashboard_row_says_parked_too(self) -> None:
        """The job list reads the row, not the live poll, so the row
        has to say the same thing -- or the list would show a job
        that is not there."""
        self._write_task("parked")
        self._write_bus()
        poll_thread(THREAD)
        self.assertEqual("parked", self._thread_state())

    def test_a_customer_question_still_waits_on_the_customer(self) -> None:
        """The control: the old meaning is untouched. A job waiting for
        a human decision is still "awaiting_user", because there the
        Release button belongs."""
        self._write_task("awaiting_user_approval")
        self._write_bus()
        self.assertEqual("awaiting_user", poll_thread(THREAD)["state"])


if __name__ == "__main__":
    unittest.main()
