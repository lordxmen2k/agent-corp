"""v2.2.298 and v2.2.299: a file that is not text is a FACT, and a
revived job gets a fresh set of asks.

THE LIVE DEFECTS
----------------
v2.2.298 -- THE READER CRASHED ON A PICTURE.

The customer's LumiGreet job (8d350c8a) could not ship, and the reason
was in the company's own log: **77 UnicodeDecodeError tracebacks**, **93
"stuck-on-errors" events**, and **988 superseded pieces**.

    Traceback (most recent call last):
      File ".../agentkernel/tools.py", line 10040, in _read_file
        content = p.read_text(encoding="utf-8")
    UnicodeDecodeError: 'utf-8' codec can't decode byte 0xff in position 0

The file every one of them read was the job's **ENTRY**, ``compose.yaml``
-- a JPEG (v2.2.296 is why it is a JPEG). So:

  * a worker told "redo this file" read the file, got an EXCEPTION
    instead of an answer, wrote nothing, and its piece failed;
  * the QC could not rule on it either;
  * and the kernel told the model "UnicodeDecodeError: 'utf-8' codec
    can't decode byte 0xff" -- a fact about the CODEC, not about the
    file the model has to write.

v2.2.160 already fixed this shape for a FOLDER ("asking for one must
not CRASH the reader"). A file that is not text is the same shape.

v2.2.299 -- THE CAP SURVIVED THE REVIVE, AND THE JOB WENT MUTE.

The re-plan counter (v2.2.290) is DURABLE, and it must be: a cap that
resets on a restart is not a cap. But the customer's job was asked
three times ("ask 1 of 3", "ask 2 of 3", "ask 3 of 3"), the cap ended in
a STATE and the job FAILED -- and the count went to FOUR, one past the
cap. The customer then pressed RESUME and the job came back to life.

The gate that asks the COO then found the count at four: past the cap,
so it asked NOTHING and failed NOTHING. The job was alive and mute at
the same time.

A revive is a NEW ATTEMPT. The counter belongs to the attempt.

WHAT THIS TEST PROVES
---------------------
1. Reading a file that is not text does NOT raise.
2. The reader says WHAT the file is -- and when it is an image, it says
   which image, because the kernel already knows (imagecheck is the one
   reader).
3. Reading a text file is unchanged.
4. A revive starts a new attempt: the re-plan asks are counted from
   zero again.
5. A resume of a job that was never asked changes nothing.
"""
from __future__ import annotations

import asyncio
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.meter import Meter  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import (  # noqa: E402
    BUILTIN_TOOLS, ToolContext,
)


def _jpeg_bytes(width: int = 120, height: int = 100) -> bytes:
    """A real JPEG. The kernel reads the bytes, not the name."""
    sof = (b"\xff\xc0" + struct.pack(">H", 9) + b"\x08"
           + struct.pack(">HH", height, width)
           + b"\x01\x01\x11\x00")
    return b"\xff\xd8" + sof + b"\xff\xd9"


class _Stub:
    def __init__(self) -> None:
        self.calls: list = []


class TestTheReaderDoesNotCrashOnAFileThatIsNotText(unittest.TestCase):
    """v2.2.298."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self.tmp.name
        self.addCleanup(self._restore_env)
        self.root = Path(self.tmp.name)
        self.store = TaskStore(self.root / "tasks.json")
        self.meter = Meter(self.root / "meter.json")

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _job(self) -> tuple[Task, ToolContext]:
        task = Task.new("LumiGreet: the working web app", spec={
            "deliverable_spec": {
                "required_files": ["compose.yaml"],
                "entry": "compose.yaml",
            }}, created_by="test")
        self.store.save(task)
        sub = Subtask.new(task.id, "Programmer", "the compose file", {})
        self.store.save_subtask(sub)
        ctx = ToolContext(
            role="Programmer", company_id="c1", bus=None, tasks=self.store,
            state=_Stub(), meter=self.meter, model_client=None,
            current_task_id=task.id, current_subtask_id=sub.id,
            turn_written_paths=set(),
        )
        return task, ctx

    def _job_folder(self, task: Task) -> Path:
        return (self.root / "companies" / "c1" / "workspace" / "jobs" / task.id)

    def _read(self, ctx: ToolContext, name: str) -> dict:
        """Read a file, and turn a CRASH into a result we can assert on.

        The old tree raises UnicodeDecodeError here. The test catches it
        and asserts on the ANSWER, so the failure is an assertion and
        not an error.
        """
        tool = next(t for t in BUILTIN_TOOLS if t.name == "read_file")
        try:
            return asyncio.run(tool.fn({"path": name}, ctx))
        except Exception as exc:  # noqa: BLE001
            return {"crashed": "%s: %s" % (type(exc).__name__, exc)}

    def test_reading_a_picture_does_not_crash_the_reader(self) -> None:
        """The defect itself."""
        task, ctx = self._job()
        folder = self._job_folder(task)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "compose.yaml").write_bytes(_jpeg_bytes())
        out = self._read(ctx, "compose.yaml")
        self.assertNotIn(
            "crashed", out,
            "the reader CRASHED on a file that is not text: %s" % out)
        self.assertNotIn("error", out,
                         "the read failed instead of answering: %s" % out)

    def test_the_reader_says_what_the_file_really_is(self) -> None:
        """A fact about the file, not about the codec."""
        task, ctx = self._job()
        folder = self._job_folder(task)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "compose.yaml").write_bytes(_jpeg_bytes())
        out = self._read(ctx, "compose.yaml")
        self.assertTrue(out.get("not_text"),
                        "the reader did not say the file is not text: %s" % out)
        note = str(out.get("note") or "")
        self.assertIn("JPEG", note,
                      "the reader did not say what the file IS: %s" % note)
        self.assertIn("compose.yaml", note,
                      "the note does not name the file: %s" % note)

    def test_reading_a_text_file_is_unchanged(self) -> None:
        """The old case: a real file reads as it always did."""
        task, ctx = self._job()
        folder = self._job_folder(task)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "compose.yaml").write_text(
            "services:\n  api:\n    image: app\n", encoding="utf-8")
        out = self._read(ctx, "compose.yaml")
        self.assertNotIn("crashed", out)
        self.assertNotIn("error", out)
        self.assertIn("services:", str(out.get("content") or ""))
        self.assertFalse(out.get("not_text"),
                         "a text file was reported as not text: %s" % out)
        self.assertEqual(out.get("note", ""), "",
                         "a text file grew a note it did not need: %s" % out)


class TestARevivedJobGetsAFreshSetOfAsks(unittest.TestCase):
    """v2.2.299."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.addCleanup(self._close)
        self.store = TaskStore(self.root / "tasks.json")
        self.bus.set_task_store(self.store)
        self.bus._task_lookup_fn = self.store.get
        self.task = Task.new("LumiGreet: the working web app",
                             spec={"text": "Build the working web app."},
                             created_by="owner")
        self.task.state = TaskState.QUOTED
        self.store.save(self.task)
        path = "jobs/%s/compose.yaml" % self.task.id
        self.sub = Subtask.new(self.task.id, "Programmer", "the compose file",
                                spec={"output_path": path,
                                      "brief": "Write the compose file."})
        self.sub.deliverable_path = path
        self.sub.state = SubtaskState.FAILED
        self.sub.last_notes = "the worker did not redo the work the QC asked for"
        self.store.save_subtask(self.sub)

    def _close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass

    def _resume(self) -> None:
        try:
            asyncio.run(self.bus._resume_the_job_in_place(
                self.task.id, self.store))
        except Exception:  # noqa: BLE001
            # The resume may refuse to plan anything; the counter is
            # reset BEFORE that, and this test is about the counter.
            pass

    def test_a_revived_job_is_asked_again_from_zero(self) -> None:
        """The defect: the count was past the cap, so the job was mute."""
        self.bus._replan_asked[self.task.id] = 4
        self.bus._replan_asked_at[self.task.id] = 1.0
        self._resume()
        self.assertEqual(
            self.bus._replan_asked.get(self.task.id, 0), 0,
            "the revive did not start a new attempt: the re-plan asks are "
            "still counted from the old attempt")

    def test_a_resume_of_a_job_that_was_never_asked_changes_nothing(self) -> None:
        """The old case: nothing to reset, nothing changed."""
        self.assertEqual(self.bus._replan_asked.get(self.task.id, 0), 0)
        self._resume()
        self.assertEqual(self.bus._replan_asked.get(self.task.id, 0), 0)


if __name__ == "__main__":
    unittest.main()
