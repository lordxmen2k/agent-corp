"""The message-log reader must see BOTH generations.

v2.2.62. The kernel rotates ``messages.jsonl`` when it passes a cap and
keeps the previous generation as ``messages.jsonl.1``. Every reader used
to open ONLY the live file, so at a rotation boundary the reader saw
NOTHING for the messages written just before the rotation.

For the live work view that meant: a running job showed an empty
conversation and "no activity". For the kernel's own ``replay()`` it
meant an agent could rebuild its context WITHOUT its own brief.

These tests fail on the old code.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.log_tail import read_log_generations, read_tail_lines  # noqa: E402


class TestReadLogGenerations(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.log = self.root / "messages.jsonl"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_the_retained_generation_is_read_first(self) -> None:
        """The retained generation is strictly OLDER than the live file."""
        self.log.with_name(self.log.name + ".1").write_text("old\n", encoding="utf-8")
        self.log.write_text("new\n", encoding="utf-8")
        self.assertEqual(read_log_generations(self.log), ["old", "new"])

    def test_a_live_file_alone_still_works(self) -> None:
        self.log.write_text("a\nb\n", encoding="utf-8")
        self.assertEqual(read_log_generations(self.log), ["a", "b"])

    def test_a_missing_file_is_an_empty_read_not_an_error(self) -> None:
        missing = self.root / "nope.jsonl"
        self.assertEqual(read_log_generations(missing), [])
        self.assertEqual(read_tail_lines(missing), [])

    def test_the_read_is_bounded(self) -> None:
        self.log.write_text("\n".join(f"l{i}" for i in range(500)) + "\n",
                            encoding="utf-8")
        lines = read_log_generations(self.log, max_lines=10)
        self.assertEqual(len(lines), 10)
        self.assertEqual(lines[-1], "l499")


class TestTheLiveWorkViewSeesTheRetainedGeneration(unittest.TestCase):
    """The product property: the work view must not lose a running job's
    conversation at a rotation boundary."""

    LEGACY_ID = "co-rotation"
    TASK_ID = "task-rotation"
    THREAD_ID = "thread-rotation"

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        data = Path(cls.tmp.name)
        company = data / "companies" / cls.LEGACY_ID
        company.mkdir(parents=True, exist_ok=True)
        (company / "tasks.json").write_text(json.dumps({"tasks": [
            {"id": cls.TASK_ID, "state": "in_progress", "title": "a job",
             "created_by": "v2-bridge", "spec": {"text": "the brief"}},
        ]}), encoding="utf-8")
        (company / "subtasks.json").write_text(json.dumps({"subtasks": []}),
                                               encoding="utf-8")

        def msg(mid, frm, to, text, at):
            return json.dumps({
                "id": mid, "timestamp": at, "from_role": frm, "to_role": to,
                "kind": "request", "task_id": cls.TASK_ID, "body": {"text": text},
            })

        # The rotation happened: the conversation before it is in the
        # retained generation, and the live file holds only what came
        # after.
        (company / "messages.jsonl.1").write_text(
            msg("m1", "Designer", "CEO", "the brief went out", 100.0) + "\n"
            + msg("m2", "CEO", "Designer", "build the landing page", 200.0) + "\n",
            encoding="utf-8")
        (company / "messages.jsonl").write_text(
            msg("m3", "Designer", "QC", "deliverable ready", 300.0) + "\n",
            encoding="utf-8")

        os.environ["AGENT_CORP_DATA"] = str(data)
        os.environ["AGENT_CORP_BOT_DB"] = str(data / "bot.sqlite")
        import app.bot_models as bm
        bm._bot_engine = None
        bm._bot_SessionLocal = None
        bm.get_bot_engine()

        with bm.get_bot_session() as s:
            s.add(bm.Thread(
                id=cls.THREAD_ID, title="a job", brief="the brief",
                assigned_bots=[f"legacy:{cls.LEGACY_ID}"],
                legacy_job_id=cls.TASK_ID, state="open",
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

    def test_the_conversation_spans_the_rotation_boundary(self) -> None:
        from app.thread_activity import thread_activity
        a = thread_activity(self.THREAD_ID)
        texts = " ".join(m.get("summary", "") for m in a["messages"])
        self.assertIn("the brief went out", texts,
                      "the retained generation was not read: the work view "
                      "lost the conversation before the rotation")
        self.assertIn("deliverable ready", texts)

    def test_the_crew_includes_an_agent_that_spoke_before_the_rotation(self) -> None:
        from app.thread_activity import thread_activity
        a = thread_activity(self.THREAD_ID)
        roles = {ag["role"] for ag in a["agents"]}
        self.assertIn("Designer", roles)
        self.assertIn("CEO", roles)


if __name__ == "__main__":
    unittest.main()
