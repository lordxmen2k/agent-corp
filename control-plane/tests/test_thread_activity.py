"""Tests for the v2 "live work" view and the paged, pinnable job list.

The dashboard used to show a thread as ONE opaque bot doing something.
The user asked to see the whole crew -- every agent involved, what each
is doing, and what they are saying to each other -- and for the job
list to stop being an endless scroll.

The crew and the conversation are reconstructed from the legacy bus
(messages.jsonl filtered by task id) and the task store. These tests
build a small fake legacy company on disk and check that what comes
back is the real thing, not a guess.
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.bot_models import BotBase, Thread, get_bot_engine, get_bot_session  # noqa: E402


LEGACY_ID = "co-test"
TASK_ID = "task-1111"
THREAD_ID = "thread-1111"


def _msg(mid, frm, to, kind, body, at, task=TASK_ID):
    return json.dumps({
        "id": mid, "timestamp": at, "from_role": frm, "to_role": to,
        "kind": kind, "task_id": task, "body": body,
    })


class TestThreadActivity(unittest.TestCase):
    """The crew and the conversation, reconstructed from the bus."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        data = Path(cls.tmp.name)
        cls.data_dir = data

        # A fake legacy company volume.
        company = data / "companies" / LEGACY_ID
        company.mkdir(parents=True, exist_ok=True)
        (company / "tasks.json").write_text(json.dumps({"tasks": [
            {"id": TASK_ID, "state": "in_progress", "title": "a job",
             "created_by": "v2-bridge", "spec": {"text": "the brief"}},
        ]}), encoding="utf-8")
        (company / "subtasks.json").write_text(json.dumps({"subtasks": [
            {"id": "sub-1", "parent_id": TASK_ID, "assigned_to": "Copywriter",
             "state": "running", "final": True, "revision_count": 0,
             "spec": {"output_path": f"jobs/{TASK_ID}/out.md"}},
            {"id": "sub-2", "parent_id": TASK_ID, "assigned_to": "QC",
             "state": "passed", "final": True, "revision_count": 0, "spec": {}},
        ]}), encoding="utf-8")
        (company / "messages.jsonl").write_text("\n".join([
            _msg("m1", "Sales", "CEO", "response",
                 {"text": "VERDICT: green"}, 100.0),
            _msg("m2", "Copywriter", "QC", "request",
                 {"text": "Deliverable ready for review"}, 200.0),
            _msg("m3", "QC", "CEO", "response",
                 {"text": "QC verdict: pass", "verdict": "ok"}, 300.0),
            _msg("m4", "CEO", "DASHBOARD", "status",
                 {"action": "waiting", "note": "idle"}, 400.0),
            _msg("m5", "kernel", "OWNER", "ping_user",
                 {"reason": "model time budget exhausted"}, 500.0),
            # A message from a DIFFERENT task must not appear.
            _msg("m6", "CFO", "CEO", "response",
                 {"text": "about another job"}, 600.0, task="task-9999"),
        ]) + "\n", encoding="utf-8")

        os.environ["AGENT_CORP_DATA"] = str(data)
        os.environ["AGENT_CORP_BOT_DB"] = str(data / "bot.sqlite")
        import app.bot_models as bm
        bm._bot_engine = None
        bm._bot_SessionLocal = None
        get_bot_engine()

        with get_bot_session() as s:
            s.add(Thread(
                id=THREAD_ID, title="a job", brief="the brief",
                assigned_bots=[f"legacy:{LEGACY_ID}"],
                legacy_job_id=TASK_ID, state="open",
            ))
            s.commit()

    @classmethod
    def tearDownClass(cls) -> None:
        os.environ.pop("AGENT_CORP_DATA", None)
        os.environ.pop("AGENT_CORP_BOT_DB", None)
        import app.bot_models as bm
        import app.db as db
        # Windows will not delete the SQLite file while the engine still
        # holds it open. Two engines are in play: the v2 bot models and
        # the v0 company models.
        for mod in (bm, db):
            engine = getattr(mod, "_engine", None)
            if engine is not None:
                engine.dispose()
            for attr in ("_bot_engine", "_engine"):
                setattr(mod, attr, None)
            setattr(mod, "_SessionLocal", None)
            setattr(mod, "_bot_SessionLocal", None)
        cls.tmp.cleanup()

    def test_the_crew_is_every_agent_that_spoke_or_worked(self) -> None:
        from app.thread_activity import thread_activity
        a = thread_activity(THREAD_ID)
        roles = {ag["role"] for ag in a["agents"]}
        # spoke on the task
        self.assertIn("Sales", roles)
        self.assertIn("Copywriter", roles)
        self.assertIn("QC", roles)
        # owns a subtask
        self.assertIn("CEO", roles)
        # the kernel and the owner are not crew
        self.assertNotIn("kernel", roles)
        self.assertNotIn("OWNER", roles)
        # a message about another job is not this job's crew
        self.assertNotIn("CFO", roles)

    def test_a_subtask_records_who_owns_what(self) -> None:
        from app.thread_activity import thread_activity
        a = thread_activity(THREAD_ID)
        by_role = {ag["role"]: ag for ag in a["agents"]}
        self.assertEqual(by_role["Copywriter"]["subtask_state"], "running")
        self.assertEqual(by_role["Copywriter"]["output_path"],
                         f"jobs/{TASK_ID}/out.md")
        self.assertTrue(by_role["Copywriter"]["final"])
        self.assertEqual(by_role["QC"]["subtask_state"], "passed")

    def test_the_conversation_is_the_agent_to_agent_traffic(self) -> None:
        from app.thread_activity import thread_activity
        a = thread_activity(THREAD_ID)
        pairs = {(m["from"], m["to"]) for m in a["messages"]}
        self.assertIn(("Sales", "CEO"), pairs)
        self.assertIn(("Copywriter", "QC"), pairs)
        self.assertIn(("QC", "CEO"), pairs)
        # the internal status telemetry is not a conversation
        self.assertNotIn(("CEO", "DASHBOARD"), pairs)

    def test_the_feed_is_newest_first_and_bounded(self) -> None:
        """The feed is newest first, and it is BOUNDED -- and it says so.

        v2.2.168. The bound used to be 60 messages, and it was cut
        WITHOUT SAYING SO: the customer read a conversation whose
        beginning had been cut off and had no way to know it. The bound
        is now 200, and the response carries ``conversation_truncated``
        so the panel can name the cut.
        """
        from app.thread_activity import CONVERSATION_LIMIT, thread_activity
        a = thread_activity(THREAD_ID)
        stamps = [m["at"] for m in a["messages"]]
        self.assertEqual(stamps, sorted(stamps, reverse=True))
        self.assertLessEqual(len(a["messages"]), CONVERSATION_LIMIT)
        self.assertEqual(CONVERSATION_LIMIT, 200)
        self.assertFalse(a["conversation_truncated"],
                         "this conversation is short, so it is not cut")

    def test_a_summary_is_a_line_not_a_paragraph(self) -> None:
        from app.thread_activity import thread_activity
        a = thread_activity(THREAD_ID)
        for m in a["messages"]:
            self.assertNotIn("\n", m["summary"])
            self.assertLessEqual(len(m["summary"]), 200)

    def test_a_ping_to_the_owner_is_still_shown(self) -> None:
        from app.thread_activity import thread_activity
        a = thread_activity(THREAD_ID)
        kinds = {m["kind"] for m in a["messages"]}
        self.assertIn("ping_user", kinds)

    def test_the_task_state_comes_from_the_task_store(self) -> None:
        from app.thread_activity import thread_activity
        a = thread_activity(THREAD_ID)
        self.assertEqual(a["task_state"], "in_progress")
        self.assertEqual(a["legacy_task_id"], TASK_ID)
        self.assertEqual(a["legacy_company_id"], LEGACY_ID)

    def test_a_thread_with_no_legacy_job_says_so(self) -> None:
        from app.thread_activity import thread_activity
        with get_bot_session() as s:
            s.add(Thread(id="thread-orphan", title="no job", brief="",
                         assigned_bots=[], state="open"))
            s.commit()
        a = thread_activity("thread-orphan")
        self.assertEqual(a["agents"], [])
        self.assertIn("no legacy job", a["note"])


class TestPinnedAndPagedJobs(unittest.TestCase):
    """The job list is paged, and a pinned job stays at the top."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        os.environ["AGENT_CORP_BOT_DB"] = str(Path(self.tmp.name) / "bot.sqlite")
        import app.bot_models as bm
        bm._bot_engine = None
        bm._bot_SessionLocal = None
        get_bot_engine()
        with get_bot_session() as s:
            for i in range(25):
                s.add(Thread(id=f"t-{i:02d}", title=f"job {i}", brief="",
                             state="done", updated_at=float(1000 - i)))
            s.commit()

    def tearDown(self) -> None:
        os.environ.pop("AGENT_CORP_BOT_DB", None)
        import app.bot_models as bm
        # Windows will not delete the SQLite file while the engine
        # still holds it open.
        if bm._bot_engine is not None:
            bm._bot_engine.dispose()
        bm._bot_engine = None
        bm._bot_SessionLocal = None
        self.tmp.cleanup()

    def test_a_page_returns_a_page_and_the_total(self) -> None:
        from app.v2_api import list_threads
        out = list_threads(limit=10, offset=0)
        self.assertEqual(len(out["threads"]), 10)
        self.assertEqual(out["total"], 25)
        self.assertEqual(out["limit"], 10)
        self.assertEqual(out["offset"], 0)

    def test_pages_do_not_overlap(self) -> None:
        from app.v2_api import list_threads
        p1 = {t["id"] for t in list_threads(limit=10, offset=0)["threads"]}
        p2 = {t["id"] for t in list_threads(limit=10, offset=10)["threads"]}
        self.assertEqual(p1 & p2, set())

    def test_a_pinned_job_sorts_to_the_top_however_old_it_is(self) -> None:
        from app.v2_api import list_threads, patch_thread
        # t-24 is the OLDEST job (updated_at 976).
        patch_thread("t-24", {"pinned": True})
        first = list_threads(limit=10, offset=0)["threads"][0]
        self.assertEqual(first["id"], "t-24")
        self.assertTrue(first["pinned"])

    def test_pinning_is_persisted(self) -> None:
        from app.v2_api import patch_thread, get_thread
        patch_thread("t-03", {"pinned": True})
        self.assertTrue(get_thread("t-03")["pinned"])
        patch_thread("t-03", {"pinned": False})
        self.assertFalse(get_thread("t-03")["pinned"])

    def test_no_limit_still_returns_everything(self) -> None:
        from app.v2_api import list_threads
        out = list_threads()
        self.assertEqual(len(out["threads"]), 25)


if __name__ == "__main__":
    unittest.main()
