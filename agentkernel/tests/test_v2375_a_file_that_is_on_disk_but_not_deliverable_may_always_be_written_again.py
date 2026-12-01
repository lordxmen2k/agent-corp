"""A FILE THAT IS ON DISK BUT NOT DELIVERABLE MAY ALWAYS BE WRITTEN AGAIN.

v2.2.375. THE LIVE DEFECT, measured on the operator's own Northwind Labs job
(``178ad5f5cb64``), round 3, 2026-11-30.

The customer already has a package whose ``server/main.py`` cannot be
imported -- ``AssertionError: Cannot use 'Query' for path param
'symbols'``. The crew was asked to repair it, and the kernel REFUSED the
repair with a message that contradicted itself:

    Your deliverable is a SET of 4 files and it is not finished.
    .../data/fetcher.py, .../frontend/index.html, .../packaging/build.py,
    .../server/main.py is already on disk. THE NEXT FILE IS:
    .../server/main.py (that file does not exist yet). Do this now:
    write_file(path=".../server/main.py", content=...)
    Do not write .../data/fetcher.py, .../frontend/index.html,
    .../packaging/build.py, .../server/main.py again -- it is already
    written and was NOT changed.

The SAME path is the one action and the one forbidden file. The Engineer
answered in prose and the file was never repaired.

WHY
---

The write gate asks "does this file exist YET?". The delivery gate asks
"is this file DELIVERABLE?". v2.2.373 made the delivery gate answer NO
for a file that cannot be imported -- and the write gate read that answer
as "it does not exist yet". So the set looked unfinished, the repair write
was refused, and the refusal named the file twice.

THE RULE
--------

**A file that is on disk but is not a deliverable may always be written
again.** It is not a draft worth keeping, and it is not a file the worker
already has: it is the work the job still owes.

And the message the kernel sends must NEVER name a path as the action AND
as a file not to write.

THE KEPT RULES
--------------

A file on disk that IS a deliverable is still protected: a re-draft of it
while the set is unfinished is still refused, a file that is still missing
may still be written, and a complete set may still be rewritten.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


#: The job's declared set: three Python files, in three folders.
SET_FILES = ["server/main.py", "data/fetcher.py", "packaging/build.py"]

#: The file the customer is broken on.
BROKEN = "server/main.py"

#: The other two files of the set, healthy.
FETCHER = "data/fetcher.py"
BUILDER = "packaging/build.py"

#: A module that is WHOLE and cannot be imported.
CANNOT_IMPORT = 'raise RuntimeError("this module cannot be imported")\n'

#: A module that is NOT WHOLE (an unclosed bracket).
NOT_WHOLE = "def answer():\n    return (42\n"

#: A healthy module.
HEALTHY = "VALUE = 1\n"

#: The repair of the broken module: longer, so the keep-the-best rule
#: cannot explain the landing on its own.
REPAIR = 'VALUE = "repaired"\n\n# The module now imports cleanly.\n'

#: A repair that is SHORTER than the broken bytes. A file that cannot be
#: imported is not a DRAFT worth keeping, so even this must land.
SHORT_REPAIR = "OK = 1\n"

#: A longer draft of a healthy file.
REWRITE = 'VALUE = 1\n\n# A longer draft of the same healthy module.\n'


class _Stub:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class _Harness:
    """A subtask whose deliverable is a SET of three Python files.

    The same shape the other set tests use: a temp data root, a REAL task
    store and a REAL bus, so the message the worker reads is the message
    the kernel really sends.
    """

    def __init__(self, tmp: str):
        self.root = Path(tmp)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        spec: dict[str, Any] = {
            "brief": "Build the stock dashboard server.",
            "output_path": f"jobs/{self.task.id}/{BROKEN}",
            "deliverable_spec": {
                "required_files": list(SET_FILES),
                "entry": BROKEN,
            },
        }
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Engineer",
            title="Server", final=True, spec=spec)
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(self.sub)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = self.cid
        self.worker_inbox = self.bus.subscribe("Engineer")
        self.written: set[str] = set()

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    def ctx(self, new_turn: bool = False) -> ToolContext:
        if new_turn:
            self.written = set()
        return ToolContext(
            role="Engineer", company_id=self.cid, bus=self.bus,
            tasks=self.store, state=_Stub(), meter=None,
            current_task_id=self.task.id, current_subtask_id=self.sub.id,
            turn_written_paths=self.written,
        )

    def folder(self) -> Path:
        return (self.root / "companies" / self.cid / "workspace" / "jobs"
                / self.task.id)

    def path_of(self, name: str) -> str:
        return f"jobs/{self.task.id}/{name}"

    def put(self, name: str, content: str) -> None:
        """Put a file on disk, the way the job's earlier turns left it."""
        target = self.folder() / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def on_disk(self, name: str) -> Path:
        return self.folder() / name

    def write(self, name: str, content: str = "x", *,
              new_turn: bool = False) -> dict[str, Any]:
        from agentkernel.tools import _write_file
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_write_file.fn(
                {"path": self.path_of(name), "content": content},
                self.ctx(new_turn=new_turn)))
        finally:
            loop.close()


class _HarnessCase(unittest.TestCase):
    """The shared set-up: a temp root, a real store, a real bus."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _Harness(self.tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self.tmp.cleanup()

    def the_broken_job(self) -> None:
        """The job as the customer has it: three files, one of them broken."""
        self.h.put(BROKEN, CANNOT_IMPORT)
        self.h.put(FETCHER, HEALTHY)
        self.h.put(BUILDER, HEALTHY)


class TestTheRepairLands(_HarnessCase):
    """THE REPAIR OF A BROKEN FILE IS THE WORK THE JOB OWES."""

    def test_a_file_that_cannot_be_imported_may_be_written_again(self) -> None:
        self.the_broken_job()
        out = self.h.write(BROKEN, REPAIR, new_turn=True)
        self.assertEqual(
            REPAIR, self.h.on_disk(BROKEN).read_text(encoding="utf-8"),
            f"the repair did not land on disk: {out}")

    def test_the_repair_is_not_refused_as_a_redraft(self) -> None:
        self.the_broken_job()
        out = self.h.write(BROKEN, REPAIR, new_turn=True)
        self.assertNotEqual(
            "redraft_while_set_incomplete", out.get("refused"),
            f"the repair was refused as a re-draft: {out}")

    def test_a_shorter_repair_of_a_file_that_cannot_be_imported_lands(
            self) -> None:
        """A file that cannot be imported is not a DRAFT worth keeping."""
        self.the_broken_job()
        out = self.h.write(BROKEN, SHORT_REPAIR, new_turn=True)
        self.assertEqual(
            SHORT_REPAIR, self.h.on_disk(BROKEN).read_text(encoding="utf-8"),
            f"the shorter repair did not land on disk: {out}")

    def test_a_file_that_is_not_a_whole_file_may_be_written_again(self) -> None:
        self.h.put(BROKEN, NOT_WHOLE)
        self.h.put(FETCHER, HEALTHY)
        self.h.put(BUILDER, HEALTHY)
        out = self.h.write(BROKEN, REPAIR, new_turn=True)
        self.assertEqual(
            REPAIR, self.h.on_disk(BROKEN).read_text(encoding="utf-8"),
            f"the repair did not land on disk: {out}")


class TestTheMessageNeverContradictsItself(_HarnessCase):
    """THE KERNEL NEVER TELLS A WORKER TO WRITE A FILE IT FORBIDS."""

    def _the_refusal(self) -> str:
        """A write of a healthy file while a BROKEN file is still owed.

        The broken file is the ONE action the kernel names, so the refusal
        is where the two halves of the message meet.
        """
        self.the_broken_job()
        out = self.h.write(FETCHER, HEALTHY, new_turn=True)
        return str(out.get("error") or "")

    def test_the_refusal_never_forbids_the_file_it_asks_for(self) -> None:
        note = self._the_refusal()
        action = self.h.path_of(BROKEN)
        self.assertIn(f"THE NEXT FILE IS: {action}", note,
                      f"the refusal must name the next file: {note}")
        forbidden = note.split("Do not write", 1)[-1]
        self.assertNotIn(
            action, forbidden,
            f"the kernel told the worker to write a file it told it not to "
            f"write: {note}")

    def test_the_refusal_does_not_say_the_broken_file_does_not_exist_yet(
            self) -> None:
        """The file IS on disk. It is not a DELIVERABLE, and that is a
        different thing."""
        note = self._the_refusal()
        self.assertNotIn(
            "does not exist yet", note,
            f"the kernel said a file that is on disk does not exist: {note}")

    def test_the_refusal_says_the_broken_file_is_on_disk(self) -> None:
        note = self._the_refusal()
        self.assertIn(
            "on disk", note,
            f"the kernel must say the broken file is on disk: {note}")


class TestTheBuilderItself(unittest.TestCase):
    """THE ONE BUILDER, called with the state the write gate hands it."""

    def _state(self, **extra: Any) -> dict[str, Any]:
        state: dict[str, Any] = {
            "parent_id": "job1",
            "names": ["server/main.py", "data/fetcher.py"],
            "missing": ["server/main.py"],
            "missing_paths": ["jobs/job1/server/main.py"],
        }
        state.update(extra)
        return state

    def test_the_action_is_never_in_the_do_not_write_again_list(self) -> None:
        from agentkernel.tools import _one_thing_to_do
        text = _one_thing_to_do(self._state(
            on_disk_paths=["jobs/job1/server/main.py",
                           "jobs/job1/data/fetcher.py"]))
        action = "jobs/job1/server/main.py"
        self.assertIn(f"THE NEXT FILE IS: {action}", text,
                      f"the action must be named: {text}")
        forbidden = text.split("Do not write", 1)[-1]
        self.assertNotIn(
            action, forbidden,
            f"the action is also the forbidden file: {text}")

    def test_a_file_that_is_on_disk_but_not_deliverable_is_not_called_absent(
            self) -> None:
        from agentkernel.tools import _one_thing_to_do
        text = _one_thing_to_do(self._state(
            missing_on_disk=["jobs/job1/server/main.py"]))
        self.assertNotIn(
            "does not exist yet", text,
            f"a file that is on disk was called absent: {text}")
        self.assertIn("jobs/job1/server/main.py", text,
                      f"the action must still be named: {text}")


class TestTheRulesThatMustNotMove(_HarnessCase):
    """THE RULES THAT PROTECT A GOOD FILE MUST STILL BE THERE."""

    def test_a_healthy_file_on_disk_in_an_incomplete_set_is_still_refused(
            self) -> None:
        self.h.put(BROKEN, HEALTHY)
        self.h.put(FETCHER, HEALTHY)
        out = self.h.write(BROKEN, REWRITE, new_turn=True)
        self.assertEqual(
            "redraft_while_set_incomplete", out.get("refused"),
            f"the re-draft of a good file was not refused: {out}")
        self.assertEqual(
            HEALTHY, self.h.on_disk(BROKEN).read_text(encoding="utf-8"),
            "the file on disk must not change")

    def test_a_file_that_is_still_missing_may_still_be_written(self) -> None:
        self.h.put(BROKEN, HEALTHY)
        self.h.put(FETCHER, HEALTHY)
        out = self.h.write(BUILDER, HEALTHY, new_turn=True)
        self.assertNotEqual(
            "redraft_while_set_incomplete", out.get("refused"),
            f"the missing file was not writable: {out}")
        self.assertTrue(self.h.on_disk(BUILDER).is_file(),
                        "the missing file must land on disk")

    def test_a_complete_set_may_still_be_rewritten(self) -> None:
        self.h.put(BROKEN, HEALTHY)
        self.h.put(FETCHER, HEALTHY)
        self.h.put(BUILDER, HEALTHY)
        out = self.h.write(BROKEN, REWRITE, new_turn=True)
        self.assertNotEqual(
            "redraft_while_set_incomplete", out.get("refused"),
            f"a complete set must still be re-draftable: {out}")
        self.assertEqual(
            REWRITE, self.h.on_disk(BROKEN).read_text(encoding="utf-8"),
            "the rewrite must land on disk")


if __name__ == "__main__":
    unittest.main()
