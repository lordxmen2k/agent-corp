"""Regression tests: the QC rules with qc_verdict (v2.2.15).

Live failure on the six-job verification run, 2026-10-21.

The QC reviewed a deliverable with ``read_file`` and then
``send_message(to="CEO", kind="response", body={"verdict": ...})``. On
the live run it read the SAME file three times in three model
iterations -- the second and third reads came back with a "you already
have this file, now send your verdict" hint, and the model read it
anyway -- and the repeat guard ended the turn before it could rule:

    1792546695  QC  read_file jobs/68ad7513-.../pawpal-emails.md
    1792546699  QC  read_file jobs/68ad7513-.../pawpal-emails.md
    1792546702  QC  read_file jobs/68ad7513-.../pawpal-emails.md
    1792546702  QC  status: repeat guard: same read_file call 3x in a row
    1792546702  QC  status: max iterations / budget / stuck reached

The subtask stayed ``in_qc``, the auto-deliver watchdog correctly
refused to ship ("has a subtask QC has not ruled on yet; skipping"),
and five of the six jobs sat in ``qc_review`` forever with a finished
deliverable and no verdict.

The fix gives the QC exactly one thing to do -- call ``qc_verdict`` --
and takes ``read_file`` away from it, so the loop is impossible. The
kernel reads the deliverable once (in code that cannot loop), puts the
text in the request, checks the file itself, records the verdict, and
notifies the CEO.
"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.prompts import ROLE_TOOL_ALLOWLIST  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class TestQcVerdictTool(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = TaskStore(Path(self.tmp.name) / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Copywriter",
            title="Write the copy", spec={}, final=True,
        )
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.sub.transition(SubtaskState.IN_QC, by="Copywriter")
        self.sub.deliverable_path = "jobs/T-1/copy.md"
        self.store.save_subtask(self.sub)
        self.bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")
        self.ceo_q = self.bus.subscribe("CEO")
        # the deliverable on disk
        ws = Path(self.tmp.name) / "companies" / "c1" / "workspace" / "jobs" / "T-1"
        ws.mkdir(parents=True, exist_ok=True)
        (ws / "copy.md").write_text("# The copy\n\n" + ("word " * 60),
                                    encoding="utf-8")

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()

    def _ctx(self, role: str = "QC") -> ToolContext:
        return ToolContext(
            role=role, company_id="c1", bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=self.sub.id,
        )

    def _rule(self, args: dict) -> dict:
        from agentkernel.tools import _qc_verdict
        os.environ["AGENT_CORP_DATA"] = self.tmp.name
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_qc_verdict.fn(args, self._ctx()))
        finally:
            loop.close()

    def test_a_pass_marks_the_subtask_passed(self) -> None:
        out = self._rule({"verdict": "pass", "notes": "meets the brief"})
        self.assertEqual(out["verdict"], "pass")
        self.assertEqual(self.store.get_subtask(self.sub.id).state,
                         SubtaskState.PASSED)

    def test_a_fail_marks_the_subtask_failed_and_bumps_the_revision(self) -> None:
        out = self._rule({"verdict": "fail", "notes": "missing the CTA"})
        self.assertEqual(out["verdict"], "fail")
        sub = self.store.get_subtask(self.sub.id)
        self.assertEqual(sub.state, SubtaskState.FAILED)
        self.assertEqual(sub.revision_count, 1)
        self.assertIn("missing the CTA", sub.last_notes)

    def test_the_ceo_is_notified(self) -> None:
        self._rule({"verdict": "pass", "notes": "the copy meets the brief"})
        self.assertFalse(self.ceo_q.empty(), "the CEO must be told")
        msg = self.ceo_q.get_nowait()
        self.assertEqual(msg.to_role, "CEO")
        self.assertEqual(msg.body["verdict"], "pass")
        self.assertEqual(msg.body["subtask_id"], self.sub.id)

    def test_a_missing_file_forces_a_fail(self) -> None:
        (Path(self.tmp.name) / "companies" / "c1" / "workspace" / "jobs"
         / "T-1" / "copy.md").unlink()
        out = self._rule({"verdict": "pass", "notes": "looks fine"})
        self.assertEqual(out["verdict"], "fail")
        self.assertIn("missing", out["notes"])

    def test_an_empty_file_forces_a_fail(self) -> None:
        (Path(self.tmp.name) / "companies" / "c1" / "workspace" / "jobs"
         / "T-1" / "copy.md").write_text("   \n", encoding="utf-8")
        out = self._rule({"verdict": "pass", "notes": "looks fine"})
        self.assertEqual(out["verdict"], "fail")

    def test_a_bad_verdict_is_rejected(self) -> None:
        out = self._rule({"verdict": "maybe", "notes": "hm"})
        self.assertIn("error", out)

    def test_no_subtask_is_an_error_not_a_crash(self) -> None:
        from agentkernel.tools import _qc_verdict
        ctx = ToolContext(role="QC", company_id="c1", bus=self.bus,
                          tasks=self.store, state=_StubState(), meter=None,
                          current_task_id="nope", current_subtask_id=None)
        loop = asyncio.new_event_loop()
        try:
            out = loop.run_until_complete(
                _qc_verdict.fn({"verdict": "pass", "notes": "x"}, ctx))
        finally:
            loop.close()
        self.assertIn("error", out)

    def test_all_finals_passed_wakes_the_ceo(self) -> None:
        self._rule({"verdict": "pass", "notes": "the copy meets the brief"})
        # the task must now be reviewable by the CEO
        self.assertEqual(self.store.get(self.task.id).state, TaskState.CEO_REVIEW)


class TestQcRequestCarriesTheContent(unittest.TestCase):
    """The QC no longer has read_file, so the request must carry the text."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = TaskStore(Path(self.tmp.name) / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Copywriter",
            title="Write the copy", spec={}, final=True,
        )
        self.store.save_subtask(self.sub)
        self.bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")
        self.qc_q = self.bus.subscribe("QC")
        ws = Path(self.tmp.name) / "companies" / "c1" / "workspace" / "jobs" / "T-1"
        ws.mkdir(parents=True, exist_ok=True)
        (ws / "copy.md").write_text("# The copy\n\n" + ("word " * 60),
                                    encoding="utf-8")

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()

    def test_the_request_carries_the_deliverable_text(self) -> None:
        from agentkernel.tools import _send_message
        ctx = ToolContext(
            role="Copywriter", company_id="c1", bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=self.sub.id,
        )
        os.environ["AGENT_CORP_DATA"] = self.tmp.name
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(_send_message.fn({
                "to": "QC", "kind": "request",
                "body": {"text": "ready", "deliverable_path": "jobs/T-1/copy.md",
                         "subtask_id": self.sub.id},
            }, ctx))
        finally:
            loop.close()
        msg = self.qc_q.get_nowait()
        self.assertIn("deliverable_content", msg.body)
        self.assertIn("The copy", msg.body["deliverable_content"])


class TestQcAllowlist(unittest.TestCase):
    def test_the_qc_cannot_read_files(self) -> None:
        self.assertNotIn("read_file", ROLE_TOOL_ALLOWLIST["QC"])

    def test_the_qc_can_rule(self) -> None:
        self.assertIn("qc_verdict", ROLE_TOOL_ALLOWLIST["QC"])


if __name__ == "__main__":
    unittest.main()
