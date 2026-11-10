"""v2.2.270: THE SAME FILE, WHATEVER PATH NAMES IT.

    "I see this on the dashboard interface the job says working on it:
     ... The reviewer's verdict -- The reviewer's verdicts could not be
     read."

WHAT THE PANEL SAID (after the 500 was fixed, on the live LumiGreet
job 8d350c8a, 2026-10-29). Eighteen of the thirty files were on the
panel as OWED:

    ".github/workflows/ci.yml owed -- the job declared this file and no
     piece of the job owns it any more, so nobody is working on it yet"

WHAT WAS TRUE. Twenty-eight pieces were working on exactly those files.

WHY. The contract names a file by its path in the deliverable --
"frontend/public/manifest.webmanifest" -- and a piece writes it as
"jobs/<id>/frontend/public/manifest.webmanifest". The panel compared
the contract's PATH with the piece's NAME, so they never matched: every
file a piece was working on was also listed as owed.

The kernel already had this rule for a root-absolute link (v2.2.260: A
ROOT-ABSOLUTE LINK MATCHES A DECLARED FILE BY ITS NAME). The control
plane had its own copy of the comparison, and the copy was wrong.
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agentkernel"))
sys.path.insert(0, str(ROOT / "control-plane"))

from app import reviews  # noqa: E402
from app.bot_models import Thread, get_bot_engine, get_bot_session  # noqa: E402

TASK = "8d350c8a-39b8-4680-9aeb-b1727c11b4fe"
LEGACY_ID = "co-v2270"
THREAD_ID = "thread-v2270"
DECLARED = ["frontend/public/manifest.webmanifest",
            ".github/workflows/ci.yml",
            "backend/src/server.ts"]


class _Company:
    """A throwaway legacy company with one thread bound to it."""

    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.data = Path(self.tmp.name)
        company = self.data / "companies" / LEGACY_ID
        company.mkdir(parents=True, exist_ok=True)
        (company / "tasks.json").write_text(json.dumps({"tasks": [
            {"id": TASK, "state": "in_progress", "title": "LumiGreet",
             "created_by": "v2-bridge",
             "spec": {"text": "the brief",
                      "deliverable_spec": {"required_files": DECLARED,
                                           "entry": "compose.yaml"}}},
        ]}), encoding="utf-8")
        self.store = company / "subtasks.json"
        self.store.write_text(json.dumps({"subtasks": []}), encoding="utf-8")
        (company / "messages.jsonl").write_text("", encoding="utf-8")

        self._saved = {k: os.environ.get(k) for k in
                       ("AGENT_CORP_DATA", "AGENT_CORP_BOT_DB")}
        os.environ["AGENT_CORP_DATA"] = str(self.data)
        os.environ["AGENT_CORP_BOT_DB"] = str(self.data / "bot.sqlite")
        self._reset_engines()
        get_bot_engine()
        with get_bot_session() as s:
            s.add(Thread(id=THREAD_ID,
                         title="LumiGreet: build the working web app",
                         brief="the brief",
                         assigned_bots=["legacy:%s" % LEGACY_ID],
                         legacy_job_id=TASK, state="open"))
            s.commit()
        return self

    def __exit__(self, *exc):
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._reset_engines()
        self.tmp.cleanup()
        return False

    @staticmethod
    def _reset_engines() -> None:
        import app.bot_models as bm
        import app.db as db
        for mod in (bm, db):
            engine = getattr(mod, "_engine", None)
            if engine is not None:
                engine.dispose()
            for attr in ("_engine", "_bot_engine"):
                setattr(mod, attr, None)
            for attr in ("_SessionLocal", "_bot_SessionLocal"):
                setattr(mod, attr, None)


def _piece(pid, path, state="running"):
    return {"id": pid, "parent_id": TASK, "title": path,
            "assigned_to": "Programmer", "state": state,
            "revision_count": 0, "updated_at": 1.0,
            "spec": {"output_path": "jobs/%s/%s" % (TASK, path)}}


class TestTheOwedList(unittest.TestCase):
    def test_a_file_a_piece_is_working_on_is_not_owed(self) -> None:
        """THE FIX. The customer's panel."""
        with _Company() as cp:
            cp.store.write_text(json.dumps({"subtasks": [
                _piece("a", "frontend/public/manifest.webmanifest"),
                _piece("b", ".github/workflows/ci.yml"),
            ]}), encoding="utf-8")
            out = reviews.thread_reviews(THREAD_ID)
        owed = [f["file"] for f in out["files"]
                if f.get("verdict") == "owed"]
        self.assertEqual(["backend/src/server.ts"], owed,
                         "a file a piece is working on was called owed: %r"
                         % (owed,))

    def test_the_readers_agree_on_the_same_file(self) -> None:
        """THE FIX. One rule, in both readers."""
        live_paths = ["jobs/%s/frontend/public/manifest.webmanifest" % TASK]
        self.assertTrue(reviews._is_owned(
            "frontend/public/manifest.webmanifest", live_paths))
        self.assertFalse(reviews._is_owned(
            "backend/src/server.ts", live_paths))

    def test_a_file_that_is_nowhere_is_owed(self) -> None:
        """THE FIX. The truth is still told."""
        with _Company() as cp:
            cp.store.write_text(json.dumps({"subtasks": [
                _piece("a", "frontend/public/manifest.webmanifest"),
            ]}), encoding="utf-8")
            out = reviews.thread_reviews(THREAD_ID)
        owed = [f["file"] for f in out["files"]
                if f.get("verdict") == "owed"]
        self.assertIn("backend/src/server.ts", owed)
        self.assertIn(".github/workflows/ci.yml", owed)


if __name__ == "__main__":
    unittest.main()
