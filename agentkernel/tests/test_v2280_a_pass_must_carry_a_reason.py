"""A PASS VERDICT MUST CARRY A REASON.

v2.2.280. Found LIVE, by the FINAL measurement's drip-arcade brief
(company ``178ad5f5cb64``, job ``49fcbc7e-b916-45ab-812c-48ac93543ea9``).

The QC's own verdict, at 1794329800::

    QC -> CEO   response
      verdict: pass
      notes:   placeholder

``placeholder`` is not a reason. It is the word a document leaves behind
when the author did not write it, and it is ALSO the word the kernel
bans from a deliverable (the role cards ban it in every file a piece
owns). So the QC accepted the work with the one piece of text that means
"nothing was written here" -- and the job shipped a specification whose
contrast ratios the QC had already refused.

What the pass cost, in the same job: the QC passed the unchanged bytes,
the piece passed, the job's own notes claimed "both round-1 must-fixes
are addressed", and the file on disk still carried ``1.50:1`` and
``1.44:1``.

A verdict is a claim about CONTENT. A pass with no reason is a claim
with nothing in it, and the kernel cannot tell it apart from a rubber
stamp. So a pass must name what was checked -- and if it does not, the
kernel refuses the pass and says what to do instead.

A FAIL is left alone. A fail needs no reason to stand: refusing it
would strand the piece in ``in_qc`` with nobody able to move it, and a
rejection is the safe direction.

These tests fail on the old tree, on the ASSERTION and not on an import:
the old tree recorded the pass, and the piece was PASSED.
"""

from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path

from agentkernel.bus import MessageBus
from agentkernel.task import Subtask, SubtaskState, Task
from agentkernel.task_store import TaskStore
from agentkernel.tools import ToolContext


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict] = []


class TestAPassMustCarryAReason(unittest.TestCase):
    """The QC may not pass with nothing in the notes."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-reason"
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        self.store = TaskStore(self.root / "companies" / self.cid / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)

        self.job_dir = (self.root / "companies" / self.cid / "workspace"
                        / "jobs" / self.task.id)
        self.job_dir.mkdir(parents=True, exist_ok=True)
        (self.job_dir / "copy.md").write_text(
            "# The copy\n\n" + ("word " * 60), encoding="utf-8")

        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Copywriter",
            title="Write the copy", spec={"output_path": "copy.md"},
            final=True)
        self.sub.deliverable_path = "copy.md"
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.sub.transition(SubtaskState.IN_QC, by="Copywriter")
        self.store.save_subtask(self.sub)

        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.ceo_inbox = self.bus.subscribe("CEO")

    def tearDown(self) -> None:
        self.bus.close()
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

    # -- helpers ----------------------------------------------------------

    def _ctx(self, role: str = "QC") -> ToolContext:
        return ToolContext(
            role=role, company_id=self.cid, bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=self.sub.id)

    def _rule(self, args: dict) -> dict:
        from agentkernel.tools import _qc_verdict
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                _qc_verdict.fn(args, self._ctx("QC")))
        finally:
            loop.close()

    def _legacy_pass(self, notes: str) -> dict:
        """The older way of ruling: a message to the CEO."""
        from agentkernel.tools import _send_message
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_send_message.fn(
                {"to": "CEO", "kind": "response", "body": {
                    "verdict": "pass", "notes": notes,
                    "subtask_id": self.sub.id,
                    "deliverable_path": "copy.md",
                }}, self._ctx("QC")))
        finally:
            loop.close()

    def _piece(self) -> Subtask:
        return self.store.get_subtask(self.sub.id)

    # -- the checks -------------------------------------------------------

    def test_a_pass_with_the_word_placeholder_is_refused(self):
        """THE LIVE CASE: the QC passed with the notes "placeholder"."""
        out = self._rule({"verdict": "pass", "notes": "placeholder",
                          "subtask_id": self.sub.id})
        self.assertEqual(
            "pass_without_a_reason", out.get("refused"),
            "a pass whose notes are the word 'placeholder' is a rubber "
            "stamp, and the job shipped it")
        self.assertNotEqual(
            SubtaskState.PASSED, self._piece().state,
            "the piece was PASSED on a verdict that carried no reason")

    def test_a_pass_with_no_notes_at_all_is_refused(self):
        out = self._rule({"verdict": "pass", "notes": "",
                          "subtask_id": self.sub.id})
        self.assertEqual("pass_without_a_reason", out.get("refused"), out)
        self.assertNotEqual(SubtaskState.PASSED, self._piece().state)

    def test_a_pass_with_a_word_that_says_nothing_is_refused(self):
        for notes in ("ok", "n/a", "none", "-", "TBD", "fine", "approved"):
            with self.subTest(notes=notes):
                self._piece().transition(SubtaskState.IN_QC, by="Copywriter",
                                         force=True)
                self.store.save_subtask(self.sub)
                out = self._rule({"verdict": "pass", "notes": notes,
                                  "subtask_id": self.sub.id})
                self.assertEqual(
                    "pass_without_a_reason", out.get("refused"),
                    f"the pass with the notes {notes!r} was accepted: it "
                    "names nothing that was checked")
                self.assertNotEqual(SubtaskState.PASSED, self._piece().state)

    def test_the_refusal_says_what_to_do_instead(self):
        """A refusal that says how to fix it is a CORRECTION, not a dead
        end (house rule)."""
        out = self._rule({"verdict": "pass", "notes": "placeholder",
                          "subtask_id": self.sub.id})
        note = str(out.get("note") or "")
        self.assertTrue(note, "the refusal must say what to do instead")
        self.assertIn("what", note.lower())

    def test_the_ceo_is_not_told_the_piece_passed(self):
        """The pass must not reach the CEO as a verdict."""
        self._rule({"verdict": "pass", "notes": "placeholder",
                    "subtask_id": self.sub.id})
        while not self.ceo_inbox.empty():
            msg = self.ceo_inbox.get_nowait()
            body = msg.body if isinstance(msg.body, dict) else {}
            self.assertNotEqual(
                "pass", body.get("verdict"),
                "the CEO was told the piece passed on a verdict that had no "
                "reason in it")

    def test_the_legacy_message_path_is_refused_too(self):
        """The same rule on the older way of ruling -- one rule, one place."""
        out = self._legacy_pass("placeholder")
        self.assertEqual(
            "pass_without_a_reason", out.get("refused"),
            "the message path accepted a pass with no reason in it")
        self.assertNotEqual(SubtaskState.PASSED, self._piece().state)

    def test_a_pass_with_a_real_reason_still_works(self):
        """THE OLD CASE MUST NOT CHANGE: a pass that says what it checked
        is recorded, and the CEO is told."""
        out = self._rule({
            "verdict": "pass",
            "notes": ("the copy names the CTA, the tone matches the brief, "
                      "and every required section is present"),
            "subtask_id": self.sub.id})
        self.assertEqual("pass", out.get("verdict"), out)
        self.assertEqual(SubtaskState.PASSED, self._piece().state)
        told = False
        while not self.ceo_inbox.empty():
            msg = self.ceo_inbox.get_nowait()
            body = msg.body if isinstance(msg.body, dict) else {}
            if body.get("verdict") == "pass":
                told = True
        self.assertTrue(told, "the CEO must still be told about a real pass")

    def test_a_fail_that_names_no_defect_is_refused_by_v2312(self):
        """v2.2.312 REVERSED this test on purpose.

        This test used to assert that a fail stands without a reason:
        "a rejection needs no reason to stand, and refusing one would
        strand the piece in in_qc with nobody able to move it."

        That reasoning was right for a PASS -- refusing a pass leaves the
        piece with the REVIEWER, who can rule again -- and wrong for a
        FAIL. A fail is a CORRECTION: it is what the worker is given to
        repair the file. A fail that names no defect sends the worker
        NOTHING to repair.

        Live proof -- the customer's LumiGreet job (44c4247c), measured
        on the v2.2.311 build, 2026-11-22: three of seven FAIL verdicts
        named no defect, seventeen of the twenty running revisions
        carried no feedback, and the job ended FAILED with 18 of 28
        files and 217 superseded pieces.

        The piece is NOT stranded by the refusal, which is what the old
        reasoning feared: the reviewer is asked again, on the same
        deliverable, with the brief it lost. v2.2.312 owns that rule and
        its tests; this test only records that the old assertion is gone.
        """
        out = self._rule({"verdict": "fail", "notes": "",
                          "subtask_id": self.sub.id})
        self.assertEqual(
            "fail_without_a_defect", out.get("refused"),
            "a fail that names no defect is recorded again, and the worker "
            "is sent back with nothing to fix")
        self.assertNotEqual(
            SubtaskState.FAILED, self._piece().state,
            "the piece was FAILED on a verdict that named no defect")


if __name__ == "__main__":
    unittest.main()
