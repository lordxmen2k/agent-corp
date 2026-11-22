"""THE HAND-OVER GATE RUNS WHEREVER A HAND-OVER HAPPENS.

v2.2.279. Found LIVE, by the FINAL measurement's drip-arcade brief
(company ``178ad5f5cb64``, job ``49fcbc7e-b916-45ab-812c-48ac93543ea9``).

The QC rejected the Designer's visual design specification with a precise
correction: seven contrast ratios with the WCAG formula and their true
values, and the geometry of the Start-game button band. The revision piece
(``2d79175b``) was dispatched to redo the work.

The job's own transcript says what happened next, and it says it in
milliseconds::

    1794329119.087  HARNESS  -> Designer  request
      "This is a REVISION. The file at jobs/49fcbc7e-.../drip-dash-visual-
       design-spec.md is still the version the QC REJECTED -- it has not
       changed since the QC ruled on it. Redo the work: ..."

    1794329119.088  Designer -> QC       request
      "Deliverable ready for review."        (subtask_id = 2d79175b)

The worker was told, in the same millisecond, to redo the work -- and it
handed the file over instead. The file was never rewritten (mtime
1794328562, 33,077 bytes, still carrying ``1.50:1`` and ``1.44:1`` and
the old button band), the QC passed it with the notes ``placeholder``,
and the job shipped a specification the QC had already refused.

WHY THE GATE DID NOT FIRE
-------------------------

The kernel has TWO hand-over paths, and only one of them had the gate:

1. the AUTO hand-off (``agent.py::_hand_off_code_deliverable``), which
   checks that the file on disk is not the version the QC rejected -- and
   which refused, correctly, in the transcript above;
2. the EXPLICIT hand-over (``tools.py::_send_message``), where the worker
   calls ``send_message(to="QC")`` itself -- and which checked NOTHING.

The worker chose path 2, so the gate did not exist on the path it used.

So the rule now lives in the MESSAGE PATH: the hand-over gate runs
wherever a hand-over happens, and the reader that decides "is this the
rejected version?" is ONE function, shared with the auto hand-off.

These tests fail on the old tree, on the ASSERTION and not on an import:
the old message path moved the piece to ``in_qc`` and published the
review request no matter what was on disk.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import tempfile
import time
import unittest
from pathlib import Path

from agentkernel.bus import MessageBus
from agentkernel.paths import REVISION_REFUSAL_RULE
from agentkernel.task import Subtask, SubtaskState, Task
from agentkernel.task_store import TaskStore
from agentkernel.tools import ToolContext


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict] = []


class TestTheHandoffGateRunsWhereverAHandoffHappens(unittest.TestCase):
    """A revision piece may not hand the REJECTED bytes to the reviewer."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-gate"
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        self.store = TaskStore(self.root / "companies" / self.cid / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)

        self.job_dir = (self.root / "companies" / self.cid / "workspace"
                        / "jobs" / self.task.id)
        self.job_dir.mkdir(parents=True, exist_ok=True)
        self.file = self.job_dir / "spec.md"
        self.rejected_text = (
            "# Drip Dash visual design spec\n\n"
            "Button band contrast: 1.50:1. Secondary label: 1.44:1.\n")
        self.file.write_text(self.rejected_text, encoding="utf-8")
        # The hash of the bytes ON DISK -- not of the string: writing a
        # file translates the line endings, so the two are not the same.
        self.rejected_hash = hashlib.sha256(self.file.read_bytes()).hexdigest()

        # The piece the QC REJECTED.
        self.old = Subtask.new(
            parent_id=self.task.id, assigned_to="Writer",
            title="Visual design specification", spec={"output_path": "spec.md"},
            final=True)
        self.old.deliverable_path = "spec.md"
        self.old.qc_content_hash = self.rejected_hash
        self.old.qc_file_hash = self.rejected_hash
        self.old.last_verdict = "fail"
        self.old.last_notes = ("the contrast ratios are wrong: 1.50:1 is not "
                               "4.5:1, and the button band geometry is wrong")
        self.store.save_subtask(self.old)

        # The REVISION piece: the same file, and it exists to change it.
        self.rev = Subtask.new(
            parent_id=self.task.id, assigned_to="Writer",
            title="Visual design specification (revision)",
            spec={"revision_of": self.old.id, "output_path": "spec.md"},
            final=False)
        self.rev.deliverable_path = "spec.md"
        self.rev.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(self.rev)

        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.qc_inbox = self.bus.subscribe("QC")

    def tearDown(self) -> None:
        self.bus.close()
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

    # -- helpers ----------------------------------------------------------

    def _ctx(self, role: str = "Writer") -> ToolContext:
        return ToolContext(
            role=role, company_id=self.cid, bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=self.rev.id)

    def _handover(self, role: str = "Writer",
                  body: dict | None = None) -> dict:
        """The worker hands the piece over itself -- the path that had
        no gate."""
        from agentkernel.tools import _send_message
        payload = body if body is not None else {
            "text": "Deliverable ready for review.",
            "subtask_id": self.rev.id,
            "deliverable_path": "spec.md",
        }
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_send_message.fn(
                {"to": "QC", "kind": "request", "body": payload},
                self._ctx(role)))
        finally:
            loop.close()

    def _rule(self, args: dict) -> dict:
        from agentkernel.tools import _qc_verdict
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                _qc_verdict.fn(args, self._ctx("QC")))
        finally:
            loop.close()

    def _piece(self) -> Subtask:
        return self.store.get_subtask(self.rev.id)

    def _note_kinds(self) -> list[str]:
        return [str(n.get("kind")) for n in (getattr(self._piece(), "notes", None) or [])
                if isinstance(n, dict)]

    # -- the checks -------------------------------------------------------

    def test_the_explicit_handover_of_the_rejected_bytes_is_refused(self):
        """THE FIX: the hand-over gate runs in the MESSAGE path too."""
        out = self._handover()
        self.assertEqual(
            "revision_handoff_refused", out.get("refused"),
            "the worker's own hand-over path did not check whether the file "
            "on disk is the version the QC rejected, so the REJECTED bytes "
            "went to the reviewer")

    def test_the_rejected_bytes_never_reach_the_reviewer(self):
        """The reviewer must not even be told about them."""
        self._handover()
        self.assertTrue(
            self.qc_inbox.empty(),
            "the reviewer was handed the file the QC had already refused")

    def test_the_piece_is_not_moved_to_in_qc(self):
        """in_qc means 'the reviewer is looking at this' -- and it was
        looking at bytes it had already refused."""
        self._handover()
        self.assertNotEqual(
            SubtaskState.IN_QC, self._piece().state,
            "the piece was moved to in_qc by a hand-over of bytes the QC "
            "had already rejected")

    def test_the_refusal_is_recorded_on_the_piece(self):
        """The count lives on the PIECE (v2.2.173), so the refusal has to
        be written there too -- otherwise the cap never sees it."""
        self._handover()
        self.assertIn(
            "revision_handoff_refused", self._note_kinds(),
            "the refused hand-over was not recorded on the piece, so the "
            "refusal cap cannot count it")

    def test_the_refusals_end_in_a_state(self):
        """Three refusals and the piece FAILS, so the COO re-plans it.
        A refusal that never ends in a state is a loop."""
        now = time.time()
        piece = self._piece()
        # Three refusals already counted -- and counted as THREE, so they
        # are far enough apart (v2.2.226: a burst is one refusal).
        #
        # v2.2.325: a refusal carries the rule it was made under, and the
        # count only counts refusals made under the CURRENT rule. These
        # are recorded under the current rule, the way the kernel does.
        piece.notes = [
            {"kind": "revision_handoff_refused", "at": now - 300.0,
             "by": "Writer", "rule": REVISION_REFUSAL_RULE},
            {"kind": "revision_handoff_refused", "at": now - 200.0,
             "by": "Writer", "rule": REVISION_REFUSAL_RULE},
            {"kind": "revision_handoff_refused", "at": now - 100.0,
             "by": "Writer", "rule": REVISION_REFUSAL_RULE},
        ]
        self.store.save_subtask(piece)
        self._handover()
        self.assertEqual(
            SubtaskState.FAILED, self._piece().state,
            "three refused hand-overs of the rejected bytes must end in a "
            "STATE: the piece fails so the job can move on")

    def test_the_reviewer_may_not_pass_the_rejected_bytes(self):
        """Defence in depth: even if a review request reaches the QC, a
        pass on bytes the QC has already refused is refused too."""
        piece = self._piece()
        piece.transition(SubtaskState.IN_QC, by="Worker")
        self.store.save_subtask(piece)
        out = self._rule({
            "verdict": "pass", "notes": "the revision looks right to me",
            "subtask_id": self.rev.id,
            "deliverable_path": "spec.md",
        })
        self.assertEqual(
            "rejected_bytes_passed", out.get("refused"),
            "the reviewer passed a file that is byte for byte the version it "
            "rejected, and the job shipped it")
        self.assertNotEqual(
            SubtaskState.PASSED, self._piece().state,
            "the piece passed on bytes the QC had already refused")

    def test_a_rewritten_file_is_handed_over(self):
        """THE OLD CASE MUST STILL WORK: when the worker DID the work, the
        hand-over goes through and the piece reaches the reviewer."""
        self.file.write_text(
            "# Drip Dash visual design spec\n\n"
            "Button band contrast: 4.52:1 (computed from #1F2933 on "
            "#FFFFFF). Secondary label: 5.10:1.\n", encoding="utf-8")
        out = self._handover()
        self.assertTrue(out.get("sent"), out)
        self.assertEqual(
            SubtaskState.IN_QC, self._piece().state,
            "the worker redid the work, so the hand-over must go through: "
            "the gate may not block a revision that really changed the file")

    def test_a_rewritten_file_may_be_passed(self):
        """The same on the other side: a real revision may be passed."""
        self.file.write_text(
            "# Drip Dash visual design spec\n\n"
            "Button band contrast: 4.52:1 (computed from #1F2933 on "
            "#FFFFFF). Secondary label: 5.10:1.\n", encoding="utf-8")
        piece = self._piece()
        piece.transition(SubtaskState.IN_QC, by="Worker")
        self.store.save_subtask(piece)
        out = self._rule({
            "verdict": "pass",
            "notes": ("every contrast ratio was recomputed from the hex "
                      "values and the button band now measures 4.52:1"),
            "subtask_id": self.rev.id,
            "deliverable_path": "spec.md",
        })
        self.assertEqual("pass", out.get("verdict"), out)
        self.assertEqual(
            SubtaskState.PASSED, self._piece().state,
            "a revision that really changed the file must still be passable")


if __name__ == "__main__":
    unittest.main()
