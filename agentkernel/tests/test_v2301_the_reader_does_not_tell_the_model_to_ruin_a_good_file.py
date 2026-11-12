"""v2.2.301: the reader must not tell the model to ruin a good file.

THE DEFECT
----------

v2.2.298 fixed the reader so that a file which is not text is never a
CRASH: the read says what the file is and names it. But the note it
wrote said the same thing for EVERY file that is not text:

    "compose.yaml is NOT text -- it is a JPEG image (96 x 96). It cannot
     be read as a text file, and it is not the file the job declared. If
     the job declared this path as code, the file has to be WRITTEN again
     as the file the job declared."

Read the middle sentence against a job that DECLARED a picture:

    "icon.png is NOT text -- it is a PNG image (1024 x 1024). ... it is
     not the file the job declared ... the file has to be WRITTEN again"

That is a FALSE INSTRUCTION. The file IS the file the job declared, it
is correct, and the model is being told to write over it -- with text,
because that is all the model can write.

The name is the claim and the bytes are the truth (v2.2.297). So the
note asks ONE reader -- does the NAME promise text? -- and only a file
whose name promised text is told to be written again. A file that is
simply not text is described, and nothing more is owed: the kernel does
not invent a contract the brief did not ask for.

WHAT THIS TEST PROVES
---------------------
1. A DECLARED PICTURE is not told to be rewritten.
2. A picture wearing a TEXT name is still told to be rewritten (the
   old defect, the one that matters).
3. The note still says what the file IS, and still names it.
4. A binary file under a TEXT name is still owed -- the name promised
   text and the bytes are not text.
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

from agentkernel.meter import Meter  # noqa: E402
from agentkernel.task import Subtask, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import BUILTIN_TOOLS, ToolContext  # noqa: E402


def _jpeg_bytes(width: int = 120, height: int = 100) -> bytes:
    """A real JPEG. The kernel reads the bytes, not the name."""
    sof = (b"\xff\xc0" + struct.pack(">H", 9) + b"\x08"
           + struct.pack(">HH", height, width)
           + b"\x01\x01\x11\x00")
    return b"\xff\xd8" + sof + b"\xff\xd9"


def _png_bytes(width: int = 64, height: int = 48) -> bytes:
    """A real PNG: the signature, an IHDR, and an IEND."""
    def _chunk(tag: bytes, payload: bytes) -> bytes:
        return (struct.pack(">I", len(payload)) + tag + payload
                + struct.pack(">I", 0))

    ihdr = (struct.pack(">II", width, height) + b"\x08\x02\x00\x00\x00")
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr)
            + _chunk(b"IEND", b""))


class _Stub:
    def __init__(self) -> None:
        self.calls: list = []


class TestTheReaderDoesNotTellTheModelToRuinAGoodFile(unittest.TestCase):
    """v2.2.301."""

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
                "required_files": ["compose.yaml", "icon.png"],
                "entry": "compose.yaml",
            }}, created_by="test")
        self.store.save(task)
        sub = Subtask.new(task.id, "Programmer", "the files", {})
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
        """Read a file, and turn a CRASH into a result we can assert on."""
        tool = next(t for t in BUILTIN_TOOLS if t.name == "read_file")
        try:
            return asyncio.run(tool.fn({"path": name}, ctx))
        except Exception as exc:  # noqa: BLE001
            return {"crashed": "%s: %s" % (type(exc).__name__, exc)}

    def _put(self, task: Task, name: str, data: bytes) -> None:
        folder = self._job_folder(task)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)

    def test_a_declared_picture_is_not_told_to_be_rewritten(self) -> None:
        """The defect: a GOOD file was told to be written over."""
        task, ctx = self._job()
        self._put(task, "icon.png", _png_bytes())
        out = self._read(ctx, "icon.png")
        self.assertNotIn("crashed", out, str(out))
        note = str(out.get("note") or "")
        self.assertNotIn(
            "WRITTEN again", note,
            "the reader told the model to write over a DECLARED picture: %s"
            % note)
        self.assertNotIn(
            "not the file the job declared", note,
            "the reader said a DECLARED picture is not the declared file: %s"
            % note)

    def test_the_note_still_says_what_the_file_is(self) -> None:
        """The old case: a fact about the file, and the file's name."""
        task, ctx = self._job()
        self._put(task, "icon.png", _png_bytes())
        out = self._read(ctx, "icon.png")
        self.assertTrue(out.get("not_text"), str(out))
        note = str(out.get("note") or "")
        self.assertIn("PNG", note, "the note does not say what it is: %s" % note)
        self.assertIn("icon.png", note, "the note does not name it: %s" % note)

    def test_a_picture_wearing_a_text_name_is_still_owed(self) -> None:
        """The defect v2.2.298 was built for: still owed."""
        task, ctx = self._job()
        self._put(task, "compose.yaml", _jpeg_bytes())
        out = self._read(ctx, "compose.yaml")
        self.assertNotIn("crashed", out, str(out))
        note = str(out.get("note") or "")
        self.assertIn(
            "WRITTEN again", note,
            "the reader did not tell the model to write the file again: %s"
            % note)
        self.assertIn("compose.yaml", note, note)
        self.assertIn("JPEG", note, note)

    def test_a_binary_file_under_a_text_name_is_still_owed(self) -> None:
        """The name promised text and the bytes are not text."""
        task, ctx = self._job()
        self._put(task, "compose.yaml", b"\x00\x01\x02\x03\x00\xff\xfe"
                  b"\x00binary junk that is not text at all")
        out = self._read(ctx, "compose.yaml")
        self.assertNotIn("crashed", out, str(out))
        note = str(out.get("note") or "")
        self.assertIn(
            "WRITTEN again", note,
            "the reader did not tell the model to write the file again: %s"
            % note)
        self.assertIn("compose.yaml", note, note)


if __name__ == "__main__":
    unittest.main()
