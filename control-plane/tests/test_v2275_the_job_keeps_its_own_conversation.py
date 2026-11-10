"""THE JOB MUST KEEP ITS OWN CONVERSATION.

v2.2.275. Found LIVE, by the customer, on the deployed product.

They opened a finished job and both the conversation tab and the log tab
said:

    Nothing has been said on this job yet.

which is a lie. The job said plenty. The company's message log is a
ROTATING log -- it is capped at 64 MB and the oldest generation is
overwritten -- and by the time the customer looked, the log had been
rotated away. The live proof on the deployed product:

    messages.jsonl      37 MB, 4625 lines, ALL of one job (cf48e821)
    messages.jsonl.1    65 MB,  528 lines, ALL of the same job

Both generations held ONE job's messages. Every other job's conversation
was gone, and the endpoint scanned 1172 lines and matched NONE of them --
so 358 of 359 jobs read as "nothing has been said".

So the job keeps its own conversation, next to its deliverable, where
nothing rotates it away. And when the conversation cannot be read, the
endpoint SAYS SO -- its own docstring promised "the response says so
rather than pretending" and it carried no note at all.

These tests fail on the old tree, on the ASSERTION and not on an import:
the old reader read the company's log tail and nothing else.
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.bot_models import Thread, get_bot_engine, get_bot_session  # noqa: E402

# The company whose log was rotated away, and whose job kept its own
# conversation.
KEPT_ID = "co-kept"
KEPT_TASK = "task-kept"
KEPT_THREAD = "thread-kept"

# The company whose finished job has NO conversation left anywhere.
LOST_ID = "co-lost"
LOST_TASK = "task-lost"
LOST_THREAD = "thread-lost"

# The company whose job has simply not talked yet.
QUIET_ID = "co-quiet"
QUIET_TASK = "task-quiet"
QUIET_THREAD = "thread-quiet"

# The company whose conversation was cut at the cap.
CUT_ID = "co-cut"
CUT_TASK = "task-cut"
CUT_THREAD = "thread-cut"


def _msg(mid, frm, to, kind, body, at, task):
    return json.dumps({
        "id": mid, "timestamp": at, "from_role": frm, "to_role": to,
        "kind": kind, "task_id": task, "body": body,
    })


def _company(data: Path, cid: str, task: str, state: str) -> Path:
    """A company folder with one job in it."""
    company = data / "companies" / cid
    company.mkdir(parents=True, exist_ok=True)
    (company / "tasks.json").write_text(json.dumps({"tasks": [
        {"id": task, "state": state, "title": "a job",
         "created_by": "v2-bridge", "spec": {"text": "the brief"}},
    ]}), encoding="utf-8")
    (company / "subtasks.json").write_text(
        json.dumps({"subtasks": []}), encoding="utf-8")
    return company


def _job_dir(company: Path, task: str) -> Path:
    folder = company / "workspace" / "jobs" / task
    folder.mkdir(parents=True, exist_ok=True)
    return folder


class TestTheJobKeepsItsOwnConversation(unittest.TestCase):
    """The reader finds the job's own conversation, and says so."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        data = Path(cls.tmp.name)
        cls.data_dir = data

        # --- the job that kept its conversation -------------------------
        kept = _company(data, KEPT_ID, KEPT_TASK, "delivered")
        # The job's OWN conversation: three messages, whole.
        (kept / "workspace" / "jobs" / KEPT_TASK).mkdir(parents=True,
                                                        exist_ok=True)
        (kept / "workspace" / "jobs" / KEPT_TASK / "conversation.jsonl").write_text(
            "\n".join([
                _msg("k1", "Sales", "CEO", "response",
                     {"text": "the brief went out"}, 100.0, KEPT_TASK),
                _msg("k2", "Copywriter", "QC", "request",
                     {"text": "deliverable ready for review"}, 200.0, KEPT_TASK),
                _msg("k3", "QC", "CEO", "response",
                     {"text": "QC verdict: pass", "verdict": "ok"}, 300.0,
                     KEPT_TASK),
            ]) + "\n", encoding="utf-8")
        # The company's log: only the NEWEST message survived the rotation.
        (kept / "messages.jsonl").write_text(
            _msg("k3", "QC", "CEO", "response",
                 {"text": "QC verdict: pass", "verdict": "ok"}, 300.0,
                 KEPT_TASK) + "\n", encoding="utf-8")

        # --- the job whose conversation is gone -------------------------
        lost = _company(data, LOST_ID, LOST_TASK, "delivered")
        (lost / "messages.jsonl").write_text("", encoding="utf-8")

        # --- the job that has not talked yet ---------------------------
        quiet = _company(data, QUIET_ID, QUIET_TASK, "in_progress")
        (quiet / "messages.jsonl").write_text("", encoding="utf-8")

        # --- the job whose conversation was cut -------------------------
        cut = _company(data, CUT_ID, CUT_TASK, "delivered")
        cut_job = _job_dir(cut, CUT_TASK)
        (cut_job / "conversation.jsonl").write_text(
            _msg("c1", "Sales", "CEO", "response",
                 {"text": "the brief went out"}, 100.0, CUT_TASK) + "\n",
            encoding="utf-8")
        (cut / "messages.jsonl").write_text("", encoding="utf-8")

        os.environ["AGENT_CORP_DATA"] = str(data)
        os.environ["AGENT_CORP_BOT_DB"] = str(data / "bot.sqlite")
        import app.bot_models as bm
        bm._bot_engine = None
        bm._bot_SessionLocal = None
        get_bot_engine()

        with get_bot_session() as s:
            for thread_id, cid, task, state in (
                (KEPT_THREAD, KEPT_ID, KEPT_TASK, "done"),
                (LOST_THREAD, LOST_ID, LOST_TASK, "done"),
                (QUIET_THREAD, QUIET_ID, QUIET_TASK, "open"),
                (CUT_THREAD, CUT_ID, CUT_TASK, "done"),
            ):
                s.add(Thread(
                    id=thread_id, title="a job", brief="the brief",
                    assigned_bots=[f"legacy:{cid}"],
                    legacy_job_id=task, state=state,
                ))
            s.commit()

    @classmethod
    def tearDownClass(cls) -> None:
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

    def _activity(self, thread_id: str):
        from app.thread_activity import thread_activity
        return thread_activity(thread_id)

    # -- the checks ------------------------------------------------------

    def test_the_jobs_own_conversation_is_read(self):
        """THE FIX: the conversation the log rotated away is still there."""
        a = self._activity(KEPT_THREAD)
        texts = [m.get("text", "") for m in a.get("messages") or []]
        self.assertIn("the brief went out", texts,
                      "the job's own conversation was not read, so the "
                      "customer is told the job said nothing")
        self.assertIn("deliverable ready for review", texts)
        self.assertIn("QC verdict: pass", texts)

    def test_the_response_always_says_whether_the_conversation_is_readable(self):
        """The contract: the response carries the answer, every time."""
        a = self._activity(KEPT_THREAD)
        self.assertIn("conversation_available", a,
                      "the response does not say whether the conversation "
                      "could be read, so the panel guesses")
        self.assertIn("note", a,
                      "the response does not carry a note, so the panel "
                      "cannot tell the customer what happened")

    def test_a_message_written_twice_is_shown_once(self):
        """The job file and the log overlap; the customer sees one copy."""
        a = self._activity(KEPT_THREAD)
        ids = [m.get("id") for m in a.get("messages") or []]
        self.assertEqual(len(ids), len(set(ids)),
                         "a message that is in both the job's conversation "
                         "and the company log was shown twice")
        self.assertEqual(1, ids.count("k3"))

    def test_the_conversation_is_in_publish_order(self):
        """The conversation the customer reads happened in this order."""
        a = self._activity(KEPT_THREAD)
        stamps = [m.get("at") for m in a.get("messages") or []]
        self.assertEqual(3, len(stamps),
                         "the job's conversation was not read whole")
        self.assertEqual(sorted(stamps, reverse=True), stamps,
                         "the conversation is not in the order it happened")

    def test_a_finished_job_whose_conversation_is_gone_says_so(self):
        """The customer is told the truth instead of a false silence."""
        a = self._activity(LOST_THREAD)
        self.assertIs(False, a.get("conversation_available"),
                      "a finished job with no conversation left was reported "
                      "as readable, so the panel says 'nothing has been said' "
                      "about a job that said plenty")
        note = (a.get("note") or "").strip()
        self.assertTrue(note,
                        "the endpoint promised to say when the conversation "
                        "cannot be shown, and it said nothing")

    def test_a_job_that_has_not_talked_yet_is_not_a_loss(self):
        """Silence that is real is not a loss, and is not dressed as one."""
        a = self._activity(QUIET_THREAD)
        self.assertIs(True, a.get("conversation_available"),
                      "a job that has not said anything yet was reported as "
                      "unreadable, which invents a loss that did not happen")
        self.assertEqual("", (a.get("note") or "").strip(),
                         "a job that has not talked yet was given a note "
                         "about a conversation that does not exist")

    def test_a_cut_conversation_is_named(self):
        """A cut that is named is honest; a file that quietly stops is not."""
        import app.thread_activity as ta
        old = getattr(ta, "JOB_CONVERSATION_MAX_BYTES", None)
        ta.JOB_CONVERSATION_MAX_BYTES = 8
        try:
            a = self._activity(CUT_THREAD)
        finally:
            if old is None:
                try:
                    del ta.JOB_CONVERSATION_MAX_BYTES
                except AttributeError:
                    pass
            else:
                ta.JOB_CONVERSATION_MAX_BYTES = old
        self.assertIs(False, a.get("conversation_available"),
                      "a conversation that was cut at the cap was reported "
                      "as whole")
        self.assertIn("cut", (a.get("note") or "").lower(),
                      "the cut was not named, so the customer cannot tell "
                      "that the beginning of the conversation is gone")


if __name__ == "__main__":
    unittest.main()
