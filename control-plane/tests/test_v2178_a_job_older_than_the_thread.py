"""A JOB OLDER THAN THE THREAD IS NOT THAT THREAD'S JOB (v2.2.178).

Found LIVE, on the deployed build, on 2026-10-27: the Neuragreet web app
was dispatched twice. The first attempt shipped a zip of its own
transcript (a different bug: the file contract went out under the key
"files", and the kernel's one contract reader reads "required_files", so
the job had no contract and the auto-deliver watchdog took the one file
in the job folder -- conversation.jsonl -- for the deliverable).

So the job went again, with the contract under the key the kernel reads.

The second job was NEVER DISPATCHED. The API said:

    HTTP 409: thread 99c240ca8f2c is done; a finished job is not
    dispatched again

and the thread -- which had been created seconds earlier, with no legacy
job of its own -- already read ``done``.

The cause is the fallback in ``resolve_legacy_binding``. A thread that
has no recorded ``legacy_job_id`` falls back to matching the legacy task
by the FIRST 60 CHARACTERS OF ITS BRIEF, and then by title. The new job's
brief opened the same way as the earlier job's, so the new thread bound
to the OLD job -- which had already shipped -- and inherited its
terminal state. The poller then wrote that state onto the new thread,
and the new job was born finished: a customer who ran the same job
twice got a job that could never run.

THE RULE

A job can only be a thread's job if the job was created when the thread
already existed. The legacy fallback still works -- a thread dispatched
before the column existed had its job created AFTER the thread -- but a
job OLDER than the thread is somebody else's.

These tests fail on the old tree on the ASSERTION, and the failure says
which job was bound.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

LEGACY_ID = "co-stale"
OLD_TASK = "task-old"
NEW_TASK = "task-new"


class TestStaleLegacyBinding(unittest.TestCase):
    """A thread must not inherit a job that started before it existed."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        data = Path(cls.tmp.name)
        company = data / "companies" / LEGACY_ID
        company.mkdir(parents=True, exist_ok=True)
        cls._company = company
        os.environ["AGENT_CORP_DATA"] = str(data)
        os.environ["AGENT_CORP_BOT_DB"] = str(data / "bot.sqlite")
        import app.bot_models as bm

        bm._bot_engine = None
        from app.bot_models import Thread, get_bot_session

        cls._session = get_bot_session
        with get_bot_session() as s:
            # The thread was created at 2000, with no recorded
            # legacy_job_id: the moment before its own job exists.
            s.add(Thread(
                id="thread-x",
                owner_user_id="local",
                title="A job",
                brief="Build the Neuragreet web app, please.",
                kind="user_prompt",
                assigned_bots=["legacy:" + LEGACY_ID],
                state="open",
                legacy_job_id="",
                created_at=2000.0,
                updated_at=2000.0,
            ))
            s.commit()

    def _write_tasks(self, tasks: list[dict]) -> None:
        (self._company / "tasks.json").write_text(
            json.dumps({"tasks": tasks}), encoding="utf-8")

    def _old_job(self) -> dict:
        """A job that shipped BEFORE the thread existed."""
        return {"id": OLD_TASK, "state": "delivered", "title": "A job",
                "created_by": "v2-bridge", "created_at": 1000.0,
                "spec": {"text": "Build the Neuragreet web app, please."}}

    def _new_job(self) -> dict:
        """The job the thread dispatched for itself."""
        return {"id": NEW_TASK, "state": "in_progress", "title": "A job",
                "created_by": "v2-bridge", "created_at": 5000.0,
                "spec": {"text": "Build the Neuragreet web app, please."}}

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls._session().close()
        except Exception:
            pass
        import app.bot_models as bm

        bm._bot_engine = None
        cls.tmp.cleanup()

    def _resolve(self) -> tuple[str, str]:
        from app.thread_activity import resolve_legacy_binding

        return resolve_legacy_binding("thread-x")

    def test_a_job_older_than_the_thread_is_not_its_job(self):
        """The OLD job must not be bound to a thread created after it."""
        self._write_tasks([self._old_job()])
        legacy_id, task_id = self._resolve()
        self.assertEqual(legacy_id, LEGACY_ID)
        self.assertNotEqual(
            task_id, OLD_TASK,
            "the thread bound to a job that was created BEFORE it: the "
            "thread inherits that job's state, and a job that starts "
            "finished can never be dispatched",
        )
        self.assertEqual(
            task_id, "",
            "until the thread has a job of its own, it has no job",
        )

    def test_the_job_the_thread_dispatched_still_binds(self):
        """The legacy fallback must keep working for the real job."""
        self._write_tasks([self._new_job()])
        legacy_id, task_id = self._resolve()
        self.assertEqual(legacy_id, LEGACY_ID)
        self.assertEqual(
            task_id, NEW_TASK,
            "the job the thread dispatched for itself must still bind: the "
            "fallback is what threads dispatched before the column existed "
            "depend on",
        )


if __name__ == "__main__":
    unittest.main()
