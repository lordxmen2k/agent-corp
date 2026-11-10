"""v2.2.266: A SPEC THAT IS NOT A DICT IS AN EMPTY SPEC -- EVERYWHERE.

    "I see this on the dashboard interface the job says working on it:
     Live work is unavailable: 500 Internal Server Error: 'str' object
     has no attribute 'get'
     The reviewer's verdict -- The reviewer's verdicts could not be
     read. 500 Internal Server Error: 'str' object has no attribute
     'get'"

THE JOB WAS WORKING. The thread said "Working on it", 21 pieces were
running, and 30 of 30 customer-contract files were on disk. Two panels
on the customer's screen were dead, with a 500.

THE CAUSE. One piece in the job -- f128b7ae, "URGENT: overwrite
frontend/public/manifest.webmanifest with" -- has a spec that is a
STRING:

    'URGENT - the manifest still on disk is the OLD rejected revision.
    Overwrite it now with write_file.'

The model put its instruction in the wrong field of the plan item and
the kernel stored it as the piece's spec. The kernel's own readers were
made safe (v2.2.261); the CONTROL PLANE had its own copies, and they
raised -- and the exception went to the customer as a 500, on both
panels, for the whole job.

ONE BAD RECORD MUST NOT CLOSE A DOOR FOR THE CUSTOMER.

So there is ONE reader -- ``agentkernel.paths.piece_spec`` -- and it
never raises: a spec that is not a dict is an EMPTY spec. The piece
still has its id, its role, its state and its notes; it just declares
no file.

The panels are exercised through the REAL control plane: a throwaway
legacy company on disk and a real thread bound to it, exactly like
``test_thread_activity.py``. No panel is mocked into passing.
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

from agentkernel import paths as kernel_paths  # noqa: E402
from app import reviews, thread_activity  # noqa: E402
from app.bot_models import Thread, get_bot_engine, get_bot_session  # noqa: E402

TASK = "8d350c8a-39b8-4680-9aeb-b1727c11b4fe"
LEGACY_ID = "co-v2266"
THREAD_ID = "thread-v2266"
THE_STRING_SPEC = ("URGENT - the manifest still on disk is the OLD "
                   "rejected revision. Overwrite it now with write_file.")


def _piece(pid, state="failed", output="README.md", notes="",
           qc_feedback="", revision_of="", spec=None):
    if spec is None:
        spec = {"output_path": "jobs/%s/%s" % (TASK, output)}
        if qc_feedback:
            spec["qc_feedback"] = qc_feedback
        if revision_of:
            spec["revision_of"] = revision_of
    piece = {"id": pid, "parent_id": TASK, "title": output,
             "assigned_to": "Programmer", "state": state,
             "revision_count": 0, "updated_at": 1.0, "spec": spec}
    if notes:
        piece["last_notes"] = notes
    return piece


class _Company:
    """A throwaway legacy company with one thread bound to it.

    The same fixture shape as ``test_thread_activity.py``: a company
    folder on disk under ``AGENT_CORP_DATA`` and a real ``Thread`` row
    that points at it. The panels are read through the real code.
    """

    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.data = Path(self.tmp.name)
        company = self.data / "companies" / LEGACY_ID
        company.mkdir(parents=True, exist_ok=True)
        (company / "tasks.json").write_text(json.dumps({"tasks": [
            {"id": TASK, "state": "in_progress", "title": "LumiGreet",
             "created_by": "v2-bridge", "spec": {"text": "the brief"}},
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


class TestTheOneReader(unittest.TestCase):
    def test_a_string_spec_is_an_empty_spec(self) -> None:
        """THE FIX. One reader, and it never raises."""
        self.assertEqual({}, kernel_paths.piece_spec({"spec": "a string"}))
        self.assertEqual({}, kernel_paths.piece_spec({"spec": None}))

    def test_a_dict_spec_is_itself(self) -> None:
        """THE FIX. The reader does not lose anything."""
        spec = {"output_path": "jobs/t/README.md"}
        self.assertEqual(spec, kernel_paths.piece_spec({"spec": spec}))

    def test_a_piece_without_a_spec_is_an_empty_spec(self) -> None:
        """THE FIX."""
        self.assertEqual({}, kernel_paths.piece_spec({}))
        self.assertEqual({}, kernel_paths.piece_spec(None))


class TestThePanelsSurviveTheBadRecord(unittest.TestCase):
    def test_the_verdicts_are_read(self) -> None:
        """THE FIX. The verdicts panel must read the other files."""
        with _Company() as cp:
            cp.store.write_text(json.dumps({"subtasks": [
                _piece("bad", spec=THE_STRING_SPEC),
                _piece("good", notes="FAIL - the README says placeholder."),
            ]}), encoding="utf-8")
            out = reviews.thread_reviews(THREAD_ID)
        self.assertEqual(1, len(out["files"]),
                         "the good piece's verdict was lost: %r" % (out,))
        self.assertEqual("README.md", out["files"][0]["file"])

    def test_the_live_work_is_read(self) -> None:
        """THE FIX. The live work panel must read the other files."""
        with _Company() as cp:
            cp.store.write_text(json.dumps({"subtasks": [
                _piece("bad", spec=THE_STRING_SPEC),
                _piece("good", state="running", output="index.html"),
            ]}), encoding="utf-8")
            out = thread_activity.thread_activity(THREAD_ID)
        self.assertIsInstance(out, dict)
        self.assertNotIn("error", out)
        by_id = {s["id"]: s for s in out["subtasks"]}
        self.assertIn("good", by_id, "the live piece was lost: %r" % (out,))
        self.assertTrue(by_id["good"]["output_path"].endswith("index.html"))
        # The bad record declares no file -- it does not invent one, and
        # it does not take the panel down with it.
        self.assertEqual("", by_id["bad"]["output_path"])


if __name__ == "__main__":
    unittest.main()
