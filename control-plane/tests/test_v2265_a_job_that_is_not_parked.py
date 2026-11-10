"""v2.2.265: A JOB THAT IS NOT WAITING FOR THE PROVIDER IS NOT "PARKED".

    "All this is your garbage, nothing works:"

THE CUSTOMER'S SCREEN said "parked". The job was not parked. It had 21
pieces RUNNING, 30 of 30 contract files on disk, and the QC working
through them.

WHY IT SAID "PARKED". The thread's state COLUMN holds the state the
last poll wrote. When the provider's plan window ran out, the job was
parked and the column was written "parked" (the v2.2.145 rule: a job
waiting for the provider's window is a state of its own, and the kernel
resumes it by itself). Then the provider answered, the kernel carried
on -- and the COLUMN STAYED "parked", because there was no task_event
to derive a fresher state from, so the poll fell through to the old
value.

Live proof -- the LumiGreet job (8d350c8a), 2026-10-29:

    thread 027ce8afc2bc  state=parked
    job 8d350c8a        21 pieces running, 30 of 30 files on disk

So: when the job is NOT parked, the thread is not parked either. The
job's own state is the truth, and a stale column is not.

The old meaning is untouched: a job that IS parked on the provider still
reads "parked", and a job waiting for a human still reads
"awaiting_user".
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

COMPANY = "co-v2265"
THREAD = "thread-v2265"
TASK = "task-v2265"


class _Case(unittest.TestCase):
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
                id=COMPANY, name="LumiGreet", volume_path=str(volume),
                network_alias=COMPANY, base_url="http://127.0.0.1:1",
                container_port=1, status="running"))
            s.commit()
        with bm.get_bot_session() as s:
            now = time.time()
            s.add(Thread(
                id=THREAD, title="LumiGreet: build the working web app",
                brief="do the thing",
                assigned_bots=[f"legacy:{COMPANY}"], legacy_job_id=TASK,
                state="parked", created_at=now - 600.0, updated_at=now))
            s.commit()

    def _write_task(self, state: str) -> None:
        volume = self.data / "companies" / COMPANY
        (volume / "tasks.json").write_text(json.dumps({"tasks": [{
            "id": TASK, "state": state, "created_by": "v2-bridge",
            "spec": {"text": "do the thing"},
        }]}), encoding="utf-8")

    def _write_bus(self) -> None:
        volume = self.data / "companies" / COMPANY
        lines = [{"kind": "request",
                  "body": {"from": "user", "text": "do the thing"}}]
        (volume / "messages.jsonl").write_text(
            "".join(json.dumps(m) + "\n" for m in lines), encoding="utf-8")


class TestAJobThatIsNotParked(_Case):
    def test_a_running_job_is_not_parked(self) -> None:
        """THE FIX. The customer's screen."""
        self._write_task("qc_review")
        self._write_bus()
        out = poll_thread(THREAD)
        self.assertNotEqual("parked", out["state"],
                             "the dashboard says the job is parked and it "
                             "is not: %r" % (out["state"],))
        self.assertEqual("legacy_task_state", out["derived_from"])

    def test_the_dashboard_row_says_the_same(self) -> None:
        """THE FIX. The job list reads the row."""
        self._write_task("qc_review")
        self._write_bus()
        poll_thread(THREAD)
        with bm.get_bot_session() as s:
            row = s.query(Thread).filter_by(id=THREAD).first()
            self.assertEqual("working", row.state if row else "")

    def test_a_parked_job_is_still_parked(self) -> None:
        """THE FIX. The old meaning is untouched."""
        self._write_task("parked")
        self._write_bus()
        self.assertEqual("parked", poll_thread(THREAD)["state"])

    def test_a_job_waiting_for_a_human_still_waits(self) -> None:
        """THE FIX. The Release button still belongs there."""
        self._write_task("awaiting_user_approval")
        self._write_bus()
        self.assertEqual("awaiting_user", poll_thread(THREAD)["state"])


if __name__ == "__main__":
    unittest.main()
