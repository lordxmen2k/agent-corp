"""THE CONVERSATION IS READABLE BY A HUMAN (v2.2.168).

The customer asked for three things about the conversation, and they are
all in this release:

* **the conversations are descriptive of what is happening** -- they need
  to be understood by humans after all;
* **a detailed log AND a conversational log** -- two views of the same
  job, because a person reading a conversation wants to know what was
  said, and a person reading a log wants to know exactly what happened;
* **do not cut the conversations off** -- or at least give a button to
  open what was shortened.

WHAT WAS WRONG. The panel showed each message as its FIRST line, cut at
160 characters, and it kept only the most recent 60 messages -- and it
said nothing about either cut. A message that explains what was done was
reduced to its first sentence and the rest was gone, silently. On the
customer's own Neuragreet job that is the difference between "I wrote the
design spec" and "I wrote the design spec, here is the palette, here is
the type scale, here is what the reviewer rejected and why".

These tests fail on the old tree on the ASSERTION: the old response had
no full text and no log, so the failure has to say what was missing.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.bot_models import Thread, get_bot_engine, get_bot_session  # noqa: E402

LEGACY_ID = "co-readable"
TASK_ID = "task-readable"
THREAD_ID = "thread-readable"

# A message that says something, in more than one line. The FIRST line
# is all the old panel ever showed.
LONG_ANSWER = (
    "## SALES READ - Acme pricing page\n"
    "\n"
    "The page is done. Here is what it does:\n"
    "\n"
    "* a ratio dial and a temperature slider, as the brief asked;\n"
    "* the palette the Designer specified, not the default one;\n"
    "* the mobile layout the reviewer rejected, with the reason.\n"
    "\n"
    "The reviewer asked for width on the call-to-action and that is in.\n"
)


def _msg(mid, frm, to, kind, body, at, task=TASK_ID):
    return json.dumps({
        "id": mid, "timestamp": at, "from_role": frm, "to_role": to,
        "kind": kind, "task_id": task, "body": body,
    })


class TestTheConversationIsReadable(unittest.TestCase):
    """The conversation and the log, reconstructed from the bus."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        data = Path(cls.tmp.name)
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
        ]}), encoding="utf-8")
        (company / "messages.jsonl").write_text("\n".join([
            _msg("m1", "Sales", "CEO", "response",
                 {"text": LONG_ANSWER}, 100.0),
            _msg("m2", "Copywriter", "QC", "request",
                 {"text": "Deliverable ready for review"}, 200.0),
            # Telemetry: the conversation leaves it out, the LOG keeps it.
            _msg("m3", "CEO", "DASHBOARD", "status",
                 {"action": "tool: read_file", "note": "iteration 3"}, 300.0),
            _msg("m4", "Copywriter", "DASHBOARD", "tool_call",
                 {"tool": "write_file",
                  "args": {"path": "jobs/task-readable/out.md",
                           "content": "the page"}}, 400.0),
            _msg("m5", "kernel", "OWNER", "ping_user",
                 {"reason": "model time budget exhausted",
                  "suggested_action": "ask the operator"}, 500.0),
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
        for mod in (bm, db):
            engine = getattr(mod, "_engine", None)
            if engine is not None:
                engine.dispose()
            for attr in ("_bot_engine", "_engine"):
                setattr(mod, attr, None)
            setattr(mod, "_SessionLocal", None)
            setattr(mod, "_bot_SessionLocal", None)
        cls.tmp.cleanup()

    def _activity(self) -> dict:
        from app.thread_activity import thread_activity
        return thread_activity(THREAD_ID)

    # -- the CONVERSATION ------------------------------------------------

    def test_the_conversation_carries_the_whole_of_what_was_said(self) -> None:
        """THE ASK: the conversation must be readable by a human."""
        a = self._activity()
        by_id = {m["id"]: m for m in a["messages"]}
        self.assertIn("m1", by_id,
                      "the conversation must carry the message: %r"
                      % (sorted(by_id),))
        text = by_id["m1"].get("text") or ""
        self.assertIn("the palette the Designer specified", text,
                      "the conversation must carry the WHOLE message, not "
                      "its first line: %r" % (text[:200],))

    def test_the_conversation_is_not_cut_at_the_first_line(self) -> None:
        """The old panel showed the first line and dropped the rest."""
        a = self._activity()
        by_id = {m["id"]: m for m in a["messages"]}
        text = by_id["m1"].get("text") or ""
        self.assertIn("\n", text,
                      "a message with paragraphs must keep them: %r" % (text,))
        self.assertIn("the mobile layout the reviewer rejected", text,
                      "the LAST paragraph is the one that was being dropped")

    def test_the_conversation_still_has_a_one_line_summary(self) -> None:
        """The OLD case: the summary is still a line, not a paragraph."""
        a = self._activity()
        for m in a["messages"]:
            self.assertNotIn("\n", m["summary"])
            self.assertLessEqual(len(m["summary"]), 200)

    def test_the_conversation_cut_is_named(self) -> None:
        """A cut the customer cannot see is a cut they cannot trust."""
        a = self._activity()
        self.assertIn("conversation_truncated", a,
                      "the response must say whether the conversation was "
                      "cut: %r" % (sorted(a),))
        self.assertIn("conversation_limit", a,
                      "the response must say what the limit is")
        self.assertFalse(a["conversation_truncated"],
                         "this conversation is short, so it is not cut")

    # -- the DETAILED LOG ------------------------------------------------

    def test_the_log_has_every_message(self) -> None:
        """THE ASK: a detailed log as well as a conversation."""
        a = self._activity()
        log = a.get("log")
        self.assertIsNotNone(log,
                             "the response must carry a detailed log: %r"
                             % (sorted(a),))
        ids = {r["id"] for r in log}
        for want in ("m1", "m2", "m3", "m4", "m5"):
            self.assertIn(want, ids,
                          "the log must hold every message, including the "
                          f"telemetry: {want} is missing from {sorted(ids)}")

    def test_the_log_says_which_tool_was_called(self) -> None:
        a = self._activity()
        rows = {r["id"]: r for r in (a.get("log") or [])}
        row = rows.get("m4")
        self.assertIsNotNone(row, "the tool call must be in the log")
        self.assertEqual(row.get("tool"), "write_file",
                         "the log must name the tool: %r" % (row,))
        self.assertIn("out.md", row.get("args") or "",
                      "the log must carry the arguments: %r" % (row,))

    def test_the_log_is_the_telemetry_the_conversation_leaves_out(self) -> None:
        """The conversation is for people; the log is for the details."""
        a = self._activity()
        convo = {m["id"] for m in a["messages"]}
        log = {r["id"] for r in (a.get("log") or [])}
        self.assertNotIn("m3", convo,
                         "the internal telemetry is not a conversation")
        self.assertIn("m3", log,
                      "but it IS in the log: that is what the log is for")

    def test_the_log_carries_its_own_limit(self) -> None:
        a = self._activity()
        self.assertIn("log_limit", a,
                      "the response must say what the log's limit is")


if __name__ == "__main__":
    unittest.main()
