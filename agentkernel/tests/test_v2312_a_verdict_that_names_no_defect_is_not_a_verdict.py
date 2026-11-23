"""A VERDICT THAT NAMES NO DEFECT IS NOT A VERDICT.

v2.2.312. Found LIVE, in the customer's own job (company ``b0882d0f5ac3``,
job ``44c4247c-b201-4c5f-aa68-6a773cb85135``), measured on the v2.2.311
build on 2026-11-22.

Seven FAIL verdicts were recorded in that job. THREE of them named no
defect at all -- verbatim from the job's own conversation log:

    "placeholder - not a real review"

    "Not ready to submit: my working context was compacted and I no
     longer hold the literal job brief or the verbatim README head text;
     I am re-requesting them from the assigning agents and will write
     jobs/44c4247c-b201-4c5f-aa68-6a773cb85135/README.md and resubmit
     once they arrive."

    "Not yet written -- I have not received the brief for job
     44c4247c-b201-4c5f-aa68-6a773cb85135."

Each one produced a REVISION: a new piece, a new turn, a new write of the
same file. Seventeen of the twenty running revisions carried NO feedback
at all, and every one of them opened with

    "Redo <file> at <path>. The reviewer rejected the last version of
     this file. There are no reviewer notes for it, so redo it from the
     deliverable's own requirements"

-- a rejection no reviewer ever made, on a file no reviewer ever ruled
on. The job walked in a circle until the kernel's own cap ended it:
217 superseded pieces, 18 of 28 files, FAILED at 01:25:33.

A FAIL is a CORRECTION. It is what the worker is given to repair the
file. A fail that names no defect sends the worker NOTHING to repair,
the file comes back the same, and the reviewer cannot say what is wrong
with it. So:

* a FAIL that names no defect is REFUSED -- the piece is not failed and
  the worker is not sent back;
* the REVIEWER is asked again, on the same deliverable, with the brief
  and the file attached -- because the reason it had nothing to say was
  that it had LOST them;
* after three asks the piece fails with the TRUTH.

v2.2.280 left a FAIL alone on purpose ("a rejection needs no reason to
stand, and refusing one would strand the piece in in_qc with nobody able
to move it"). That reasoning is answered, not ignored: the piece is not
stranded, because the reviewer is asked again -- it is exactly the
reviewer who is asked, and it is asked with the brief.

These tests fail on the old tree, on the ASSERTION and not on an import:
the old tree recorded the fail, the piece FAILED, and the job was told
to re-plan.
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


#: The three LIVE notes that named no defect. Verbatim.
LIVE_FAILS_THAT_NAMED_NO_DEFECT = (
    "placeholder - not a real review",
    ("Not ready to submit: my working context was compacted and I no "
     "longer hold the literal job brief or the verbatim README head text; "
     "I am re-requesting them from the assigning agents and will write "
     "jobs/44c4247c-b201-4c5f-aa68-6a773cb85135/README.md and resubmit "
     "once they arrive."),
    ("Not yet written -- I have not received the brief for job "
     "44c4247c-b201-4c5f-aa68-6a773cb85135."),
)

#: A REAL fail from the same job: the lockfile. It names the defect.
REAL_FAIL = ("FAIL -- the lockfile is hand-written and not installable: it "
             "lists only the direct deps, with no transitive closure and no "
             "integrity hashes, so `npm ci` aborts. Run "
             "`npm install --package-lock-only` and commit the generated "
             "lockfileVersion-3 file.")

#: A REAL finding that says the word "placeholder" -- the word is part of
#: the DEFECT here, so the verdict must not be refused.
REAL_FAIL_THAT_SAYS_PLACEHOLDER = (
    "deterministic check failed: backend/src/db.ts: contains banned "
    "phrase: 'placeholder'")


class TestAVerdictThatNamesNoDefectIsNotAVerdict(unittest.TestCase):
    """The QC may not fail a piece without saying what is wrong."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-nodefect"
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
            title="Write the copy",
            spec={"output_path": "copy.md",
                  "brief": "Write the launch copy for the product page."},
            final=True)
        self.sub.deliverable_path = "copy.md"
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.sub.transition(SubtaskState.IN_QC, by="Copywriter")
        self.store.save_subtask(self.sub)

        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.ceo_inbox = self.bus.subscribe("CEO")
        self.qc_inbox = self.bus.subscribe("QC")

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

    def _piece(self) -> Subtask:
        return self.store.get_subtask(self.sub.id)

    def _reset_to_in_qc(self, reset_count: bool = True) -> None:
        piece = self._piece()
        piece.transition(SubtaskState.IN_QC, by="Copywriter", force=True)
        # The cap is per PIECE, and each live note is judged on its own
        # piece -- so the count starts at zero again.
        if reset_count:
            piece.verdict_refusals = 0
        self.store.save_subtask(piece)

    def _ceo_messages(self) -> list[dict]:
        out = []
        while not self.ceo_inbox.empty():
            msg = self.ceo_inbox.get_nowait()
            out.append(msg.body if isinstance(msg.body, dict) else {})
        return out

    def _qc_messages(self) -> list[dict]:
        out = []
        while not self.qc_inbox.empty():
            msg = self.qc_inbox.get_nowait()
            out.append(msg.body if isinstance(msg.body, dict) else {})
        return out

    # -- the reader -------------------------------------------------------

    def test_the_reader_exists(self):
        """There is ONE reader, so the tool path and the message path
        agree about what names a defect."""
        from agentkernel import tools
        reader = getattr(tools, "fail_names_no_defect", None)
        self.assertIsNotNone(
            reader,
            "there is no reader that says whether a fail names a defect")

    def test_the_reader_names_the_live_non_answers(self):
        from agentkernel import tools
        reader = getattr(tools, "fail_names_no_defect", None)
        self.assertIsNotNone(reader, "the reader is missing")
        for notes in LIVE_FAILS_THAT_NAMED_NO_DEFECT:
            with self.subTest(notes=notes[:40]):
                self.assertTrue(
                    reader(notes),
                    f"the live note {notes[:60]!r} names no defect, and the "
                    "reader must say so")

    def test_the_reader_leaves_a_real_finding_alone(self):
        """THE OLD CASE MUST NOT CHANGE: a real defect is a real defect."""
        from agentkernel import tools
        reader = getattr(tools, "fail_names_no_defect", None)
        self.assertIsNotNone(reader, "the reader is missing")
        self.assertFalse(
            reader(REAL_FAIL),
            "a fail that names the defect was called a non-answer")
        self.assertFalse(
            reader(REAL_FAIL_THAT_SAYS_PLACEHOLDER),
            "a real finding that says the word 'placeholder' was called a "
            "non-answer")

    # -- the rule ---------------------------------------------------------

    def test_the_live_fails_that_named_no_defect_are_refused(self):
        """THE LIVE CASE: three of seven fails named nothing."""
        for notes in LIVE_FAILS_THAT_NAMED_NO_DEFECT:
            with self.subTest(notes=notes[:40]):
                self._reset_to_in_qc()
                out = self._rule({"verdict": "fail", "notes": notes,
                                  "subtask_id": self.sub.id})
                self.assertEqual(
                    "fail_without_a_defect", out.get("refused"),
                    f"the fail {notes[:60]!r} was recorded: it names no "
                    "defect, so the worker was sent back with nothing to "
                    "fix")
                self.assertNotEqual(
                    SubtaskState.FAILED, self._piece().state,
                    "the piece was FAILED on a verdict that named no defect")
                self._ceo_messages()
                self._qc_messages()

    def test_the_refusal_says_what_to_do_instead(self):
        """A refusal that says how to fix it is a CORRECTION, not a dead
        end (house rule)."""
        out = self._rule({"verdict": "fail",
                          "notes": "placeholder - not a real review",
                          "subtask_id": self.sub.id})
        note = str(out.get("note") or "")
        self.assertTrue(note, "the refusal must say what to do instead")
        self.assertIn("defect", note.lower())

    def test_the_reviewer_is_asked_again(self):
        """The piece is not stranded: the REVIEWER is asked again, on the
        same deliverable, with the brief it lost."""
        self._rule({"verdict": "fail",
                    "notes": "placeholder - not a real review",
                    "subtask_id": self.sub.id})
        bodies = self._qc_messages()
        self.assertTrue(
            bodies, "the reviewer was never asked again, so the piece sits "
            "in in_qc with nobody able to move it")
        body = bodies[-1]
        self.assertTrue(
            body.get("re_asked_after_an_empty_verdict"),
            "the ask was not marked as a re-ask: %r" % sorted(body.keys()))
        self.assertEqual("copy.md", body.get("deliverable_path"))
        self.assertEqual(
            "Write the launch copy for the product page.",
            body.get("brief"),
            "the reviewer was asked again WITHOUT the brief it lost")

    def test_the_job_is_not_told_to_re_plan(self):
        """The treadmill's fuel is the 'Revision needed' ask. A fail that
        names no defect must not produce one."""
        self._rule({"verdict": "fail",
                    "notes": "placeholder - not a real review",
                    "subtask_id": self.sub.id})
        for body in self._ceo_messages():
            self.assertNotEqual(
                "Revision needed", str(body.get("text") or "")[:20],
                "the job was told to re-plan over a verdict that named no "
                "defect")
            self.assertNotIn("qc_fail", str(body.get("event") or ""))

    def test_the_counter_moves(self):
        before = self.bus.crutch_counters.get("fail_without_a_defect_refused",
                                               0)
        self._rule({"verdict": "fail",
                    "notes": "placeholder - not a real review",
                    "subtask_id": self.sub.id})
        after = self.bus.crutch_counters.get("fail_without_a_defect_refused",
                                              0)
        self.assertEqual(
            before + 1, after,
            "the refusal was not counted: the count is how the operator "
            "sees it")

    def test_the_count_is_saved_with_the_piece(self):
        """A cap that resets on the next save is not a cap."""
        self._rule({"verdict": "fail",
                    "notes": "placeholder - not a real review",
                    "subtask_id": self.sub.id})
        self.assertEqual(
            1, int(getattr(self._piece(), "verdict_refusals", 0) or 0),
            "the refusal count was not saved with the piece, so the cap "
            "would reset on the next save")

    def test_after_the_cap_the_piece_fails_with_the_truth(self):
        """The cap ends in a STATE: the piece fails, and the reason is
        the truth -- nobody could say what was wrong."""
        for _ in range(3):
            self._reset_to_in_qc(reset_count=False)
            self._rule({"verdict": "fail",
                        "notes": "placeholder - not a real review",
                        "subtask_id": self.sub.id})
        piece = self._piece()
        self.assertEqual(
            SubtaskState.FAILED, piece.state,
            "after three refusals the piece must fail, not sit for ever")
        self.assertIn(
            "without naming a defect", str(piece.last_notes or ""),
            "the piece failed without saying why: %r" % piece.last_notes)

    # -- the old case -----------------------------------------------------

    def test_a_fail_that_names_a_real_defect_still_stands(self):
        """THE OLD CASE MUST NOT CHANGE: a real rejection is recorded, the
        piece fails and the job is told to re-plan."""
        out = self._rule({"verdict": "fail", "notes": REAL_FAIL,
                          "subtask_id": self.sub.id})
        self.assertEqual("fail", out.get("verdict"), out)
        self.assertEqual(SubtaskState.FAILED, self._piece().state)
        self.assertEqual(0, int(getattr(self._piece(), "verdict_refusals", 0)
                                 or 0))

    def test_a_real_finding_that_says_placeholder_still_stands(self):
        """The word 'placeholder' can BE the defect. The rule must not
        refuse a real finding because of a word in it."""
        out = self._rule({
            "verdict": "fail",
            "notes": REAL_FAIL_THAT_SAYS_PLACEHOLDER,
            "subtask_id": self.sub.id})
        self.assertEqual(
            "fail", out.get("verdict"),
            "a real finding was refused because it says the word "
            "'placeholder': %r" % out)
        self.assertEqual(SubtaskState.FAILED, self._piece().state)

    def test_a_pass_is_not_affected(self):
        """A pass is judged by the v2.2.280 rule, which is unchanged."""
        out = self._rule({
            "verdict": "pass",
            "notes": ("the copy names the CTA, the tone matches the brief, "
                      "and every required section is present"),
            "subtask_id": self.sub.id})
        self.assertEqual("pass", out.get("verdict"), out)
        self.assertEqual(SubtaskState.PASSED, self._piece().state)


class TestTheRevisionBriefNeverInventsARejection(unittest.TestCase):
    """A brief may not assert a rejection that did not happen."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-brief"
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.store = TaskStore(self.root / "companies" / self.cid / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        self.job_dir = (self.root / "companies" / self.cid / "workspace"
                        / "jobs" / self.task.id)
        self.job_dir.mkdir(parents=True, exist_ok=True)
        (self.job_dir / "copy.md").write_text("x", encoding="utf-8")

    def tearDown(self) -> None:
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

    def _plan_for_a_failed_piece_with_no_notes(self) -> list[dict]:
        """A piece that failed with no reviewer's notes at all."""
        sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Copywriter",
            title="copy.md", spec={"output_path": "copy.md"})
        sub.deliverable_path = "copy.md"
        sub.transition(SubtaskState.RUNNING, by="harness")
        sub.transition(SubtaskState.IN_QC, by="Copywriter")
        sub.transition(SubtaskState.FAILED, by="QC", note="")
        self.store.save_subtask(sub)
        from agentkernel.agent import _replacement_rescue_plan
        return _replacement_rescue_plan(self.store, self.task.id, self.cid)

    def test_the_brief_does_not_claim_a_rejection_that_did_not_happen(self):
        # v2.2.337. THE FILE OWES WORK OR IT DOES NOT, AND THE READER
        # READS THE BYTES.
        #
        # The file is here and it is WHOLE -- so under the new rule it is
        # DELIVERED, nobody rejected it, and no piece is planned for it
        # again. That is the rule that stops the customer's job from
        # reaching 1,391 pieces.
        #
        # So the case this test protects is the one that is still owed: a
        # file the worker NEVER WROTE. The file is removed here, so the
        # brief has to be built for a file that is owed -- and it still
        # may not claim a rejection no reviewer ever made.
        try:
            (self.job_dir / "copy.md").unlink()
        except FileNotFoundError:
            pass
        plan = self._plan_for_a_failed_piece_with_no_notes()
        self.assertTrue(plan, "the rescue plan is empty")
        brief = str((plan[0].get("spec") or {}).get("brief") or "")
        self.assertTrue(brief, "the replacement piece has no brief at all")
        self.assertNotIn(
            "The reviewer rejected the last version of this file", brief,
            "the brief asserts a rejection no reviewer ever made: %r" % brief)
        self.assertNotIn(
            "the version that was rejected", brief,
            "the brief says the file on disk is a rejected version when no "
            "reviewer ruled on it: %r" % brief)
        self.assertIn(
            "OWED", brief,
            "the brief must say the file is owed: %r" % brief)

    def test_a_brief_with_notes_still_says_the_reviewer_rejected_it(self):
        """THE OLD CASE MUST NOT CHANGE: a real rejection is still named
        as one."""
        sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Copywriter",
            title="copy.md", spec={"output_path": "copy.md"})
        sub.deliverable_path = "copy.md"
        sub.transition(SubtaskState.RUNNING, by="harness")
        sub.transition(SubtaskState.IN_QC, by="Copywriter")
        sub.transition(SubtaskState.FAILED, by="QC", note=REAL_FAIL)
        sub.last_verdict = "fail"
        sub.last_notes = REAL_FAIL
        self.store.save_subtask(sub)
        from agentkernel.agent import _replacement_rescue_plan
        plan = _replacement_rescue_plan(self.store, self.task.id, self.cid)
        brief = str((plan[0].get("spec") or {}).get("brief") or "")
        self.assertIn(
            "The reviewer rejected the last version of this file", brief,
            "a real rejection must still be named as one: %r" % brief)
        self.assertIn("not installable", brief,
                      "the reviewer's notes must still travel with the "
                      "brief: %r" % brief)


if __name__ == "__main__":
    unittest.main()
