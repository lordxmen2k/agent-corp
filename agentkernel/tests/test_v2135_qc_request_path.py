"""THE REVIEWER GETS THE FILE THE CONTRACT PINNED.

v2.2.135.

The QC has no ``read_file`` any more: the kernel attaches the text of
the deliverable to the request, so the reviewer cannot loop on a file
it cannot read. But the content is only attached if the path the
WORKER reported resolves to a file.

When it does not -- the worker wrote "UNKNOWN -- not supplied in the QC
request body", or a path with a typo, or a path from another job --
the QC is handed NOTHING, and the only verdict it can give is "there is
nothing here to review". The file IS on disk: the contract pinned it.

Live measurement: 11 of 185 pieces failed with "no deliverable_content
was supplied", and two of them had no usable path at all.

So the kernel falls back to the DECLARED path of the piece, rewrites
the request to name it, and the reviewer judges the file the contract
asked for.

These tests fail on the old code: the old code handed the reviewer
nothing.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import (  # noqa: E402
    ToolContext, _attach_deliverable_content,
)

TEXT = ("# The proposal\n\n" + "The deliverable the contract pinned. " * 8)


class _StubState:
    def __init__(self) -> None:
        self.calls: list = []


class _StubMeter:
    def record(self, *a, **k):
        pass

    def is_over_budget(self):
        return False

    def summary(self):
        return {}


class TestTheReviewerGetsTheContractFile(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.company = "c-qc"
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.company
        self.store = TaskStore(self.root / "companies" / self.company / "tasks.json")
        self.task = Task.new("the brief", {"deliverable_filename": "out.md"},
                             "OWNER")
        self.task.state = TaskState.IN_PROGRESS
        self.store.save(self.task)
        self.sub = Subtask.new(
            self.task.id, "Writer", "the piece",
            {"output_path": f"jobs/{self.task.id}/out.md"}, final=True)
        self.sub.state = SubtaskState.RUNNING
        self.store.save_subtask(self.sub)
        ws = self.root / "companies" / self.company / "workspace"
        (ws / "jobs" / self.task.id).mkdir(parents=True, exist_ok=True)
        (ws / "jobs" / self.task.id / "out.md").write_text(TEXT, encoding="utf-8")
        self.ctx = ToolContext(
            role="Writer", company_id=self.company, bus=self.bus,
            tasks=self.store, state=_StubState(), meter=_StubMeter(),
            current_task_id=self.task.id, current_subtask_id=self.sub.id)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self.tmp.cleanup()

    # ---- the fix ---------------------------------------------------------

    def test_the_placeholder_path_is_replaced_by_the_contract(self) -> None:
        """THE FIX. The reviewer gets the file.

        On the old code the QC request carried no content at all and the
        only verdict available was "there is nothing here to review".
        """
        body = _attach_deliverable_content({
            "deliverable_path": "UNKNOWN -- not supplied in the QC request body",
        }, self.ctx)
        self.assertIn(
            "deliverable_content", body,
            "the reviewer was handed NOTHING: the worker reported a path "
            "that is not a file and the kernel did not fall back to the "
            "path the contract pinned")
        self.assertIn("The deliverable the contract pinned",
                      body["deliverable_content"])
        self.assertEqual(
            body.get("deliverable_path"), f"jobs/{self.task.id}/out.md",
            "the request still names the path the model made up, so the "
            "verdict would record a file that does not exist")
        self.assertIn(
            "deliverable_path_corrected", body,
            "the correction is not recorded: nobody can tell later that "
            "the worker reported the wrong path")

    def test_a_typo_in_the_path_is_replaced_by_the_contract(self) -> None:
        """THE FIX. A misspelled path is a typo, not a different file."""
        body = _attach_deliverable_content({
            "deliverable_path": f"jobs/{self.task.id}/ou.md",
        }, self.ctx)
        self.assertIn("deliverable_content", body)
        self.assertEqual(body.get("deliverable_path"),
                         f"jobs/{self.task.id}/out.md")

    # ---- the guards ------------------------------------------------------

    def test_a_path_that_resolves_is_not_replaced(self) -> None:
        """The guard. A real path is left alone."""
        body = _attach_deliverable_content({
            "deliverable_path": f"jobs/{self.task.id}/out.md",
        }, self.ctx)
        self.assertIn("deliverable_content", body)
        self.assertNotIn(
            "deliverable_path_corrected", body,
            "a path that resolves was 'corrected' anyway")

    def test_content_the_worker_already_supplied_is_kept(self) -> None:
        """The guard. The worker's own content is not overwritten."""
        body = _attach_deliverable_content({
            "deliverable_path": f"jobs/{self.task.id}/out.md",
            "deliverable_content": "what the worker wrote",
        }, self.ctx)
        self.assertEqual(body["deliverable_content"], "what the worker wrote")

    def test_a_missing_file_is_not_invented(self) -> None:
        """The guard. If the file is really not there, there is nothing.

        The kernel must not hand the reviewer a file that does not
        exist: that would be a reviewer judging a fiction.
        """
        (self.root / "companies" / self.company / "workspace" / "jobs" /
         self.task.id / "out.md").unlink()
        body = _attach_deliverable_content({
            "deliverable_path": "UNKNOWN -- not supplied",
        }, self.ctx)
        self.assertNotIn(
            "deliverable_content", body,
            "the kernel attached content for a file that does not exist")


if __name__ == "__main__":
    unittest.main()
