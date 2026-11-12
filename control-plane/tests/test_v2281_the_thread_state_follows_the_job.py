"""THE THREAD'S STATE FOLLOWS THE JOB.

v2.2.281. Found LIVE, by the FINAL measurement's drip-arcade brief
(company ``178ad5f5cb64``, thread ``a35bf3f0cf6b``, job
``49fcbc7e-b916-45ab-812c-48ac93543ea9``).

The job's own state file said ``qc_review``. The thread row said
``working:failed``. The customer looked at the dashboard and asked the
one question a customer asks: "the job says failed -- why doesn't it
work?"

WHY THE ROW SAID "failed"
-------------------------

The state the customer sees was composed from two sources: the JOB's own
state (``tasks.json``) and the last ``task_event`` in the message tail.
The job's own state is the truth about where the job is. The event tail
is a notification about where the job WAS.

The two drifted apart, and the tail won:

* the QC rejected a piece, the job moved to ``failed`` -- and that move
  published a ``task_event`` with ``to: "failed"``;
* the COO re-planned the piece, the job moved on to ``qc_review`` --
  and THAT move published no event, because the phase change that
  follows a hand-over to the reviewer is made in code, not through the
  model's ``update_task`` call.

So the tail kept the older news, the poll read it, and the row said
"working:failed" for a job that was working.

And the row is not corrected by the recovery: the state was written when
the piece failed, and nothing ever moved it when the piece passed.

So the phase the customer sees now comes from the JOB, and the event
tail is only the fallback for a job whose own state cannot be read.

These tests use the same real fixtures the neighbouring control-plane
tests use: a real SQLite control plane, a real company volume on disk,
and the real poll -- no mock of the thing under test.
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

COMPANY = "co-follows"
THREAD = "thread-follows"
TASK = "task-follows"


class _JobCase(unittest.TestCase):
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
                id=COMPANY, name="Follows Corp", volume_path=str(volume),
                network_alias=COMPANY, base_url="http://127.0.0.1:1",
                container_port=1, status="running"))
            s.commit()
        with bm.get_bot_session() as s:
            now = time.time()
            s.add(Thread(
                id=THREAD, title="a job that moved on",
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
            "notes": [{"text": "the QC asked for a revision"}],
        }]}), encoding="utf-8")

    def _write_bus(self, last_event_to: str = "failed") -> None:
        """The conversation the job had.

        The last task_event is the OLD news: the piece failed, and that
        published an event. The job then moved on WITHOUT publishing one
        (a hand-over to the reviewer changes the phase in code).
        """
        volume = self.data / "companies" / COMPANY
        lines = [
            {"kind": "request",
             "body": {"from": "user", "text": "do the thing"}},
            {"kind": "task_event",
             "body": {"from": "kernel", "to": last_event_to,
                      "note": "a piece failed"}},
        ]
        (volume / "messages.jsonl").write_text(
            "".join(json.dumps(m) + "\n" for m in lines), encoding="utf-8")

    def _thread_state(self) -> str:
        with bm.get_bot_session() as s:
            row = s.query(Thread).filter_by(id=THREAD).first()
            return row.state if row else ""


class TestTheThreadStateFollowsTheJob(_JobCase):

    def test_the_job_s_own_phase_wins_over_a_stale_event(self):
        """THE FIX: the job is in qc_review; the event tail still says
        "failed" from the failure that has already been re-planned."""
        self._write_task("qc_review")
        self._write_bus("failed")
        out = poll_thread(THREAD)
        self.assertEqual(
            "working", out["state"],
            "the thread still shows the OLD news (a failure the job has "
            "already moved on from), so the customer is told the job "
            "failed while it is working")
        self.assertEqual("legacy_task_state", out["derived_from"])

    def test_the_state_never_carries_a_stale_failure(self):
        """The customer read "working:failed" on a job that was working.
        The state may not carry a failure the job has moved on from."""
        self._write_task("qc_review")
        self._write_bus("failed")
        out = poll_thread(THREAD)
        self.assertNotIn(
            "failed", str(out["state"]),
            "the state still carries the failure the job has moved on from")
        self.assertEqual(
            "qc_review", str(out.get("legacy_task_state") or ""),
            "the phase of the job is reported next to the state, so nothing "
            "is lost by the state being plain")

    def test_the_row_is_corrected_too(self):
        """The job list reads the row, not the live poll -- so the row has
        to say the same thing."""
        self._write_task("qc_review")
        self._write_bus("failed")
        poll_thread(THREAD)
        self.assertEqual(
            "working", self._thread_state(),
            "the row the dashboard reads still says the job failed")

    def test_the_state_follows_the_job_when_a_piece_recovers(self):
        """The piece failed, the job moved on, and the state follows."""
        self._write_task("failed")
        self._write_bus("failed")
        self.assertEqual("failed", poll_thread(THREAD)["state"])
        # the COO re-planned it: the job moved on, and so must the state.
        self._write_task("qc_review")
        out = poll_thread(THREAD)
        self.assertEqual(
            "working", out["state"],
            "the job recovered and the state did not: the customer is told "
            "the job failed when it is working")

    def test_a_failed_job_is_still_failed(self):
        """THE OLD CASE MUST NOT CHANGE: a job that really failed says so."""
        self._write_task("failed")
        self._write_bus("failed")
        self.assertEqual("failed", poll_thread(THREAD)["state"])

    def test_a_delivered_job_is_still_done(self):
        self._write_task("delivered")
        self._write_bus("delivered")
        self.assertEqual("done", poll_thread(THREAD)["state"])

    def test_a_job_with_no_readable_state_falls_back_to_the_event(self):
        """When the job's own state cannot be read, the event tail is all
        there is -- and it is better than nothing."""
        volume = self.data / "companies" / COMPANY
        (volume / "tasks.json").unlink(missing_ok=True)
        self._write_bus("sales_review")
        out = poll_thread(THREAD)
        self.assertEqual("working", out["state"])
        self.assertEqual("task_event", out["derived_from"])


if __name__ == "__main__":
    unittest.main()
