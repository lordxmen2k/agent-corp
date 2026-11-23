"""A PASS THAT SAYS THE REVIEW DID NOT HAPPEN IS NOT A PASS.

v2.2.336. Found LIVE, in the customer's own job (company ``b0882d0f5ac3``,
job ``44c4247c-b201-4c5f-aa68-6a773cb85135``), measured on the deployed
v2.2.335 build on 2026-11-23.

TWO of the THIRTY declared files were PASSED on a verdict that says, in the
reviewer's own words, that no review happened. Verbatim from the job's
pieces:

    backend/src/domain.ts   "No deliverable received to review yet -- worker
                             piece (backend/src/domain.ts) is still being
                             written; nothing to evaluate."

    package.json            "NOT A FINAL VERDICT - informational only,
                             ignore until the file is confirmed on disk."

Both pieces carried ``last_verdict: pass`` and a ``qc_file_hash``, so the
kernel recorded the verdict and the hash of content it had never looked
at.

``backend/src/domain.ts`` had been through **FIFTY-SIX pieces**. Fifty-five
were superseded and the fifty-sixth was passed on a note that says nothing
was evaluated -- and the job called the file done.

v2.2.280 asked a pass to carry a REASON. v2.2.312 asked a fail to name a
DEFECT. Neither asked the other question: **did a review happen at all?**

The markers that name the reviewer's own trouble have been read on FAILS
since v2.2.312. A PASS carried the same sentence and was accepted -- so the
file was marked certified by a reviewer that had said it had not looked at
it. So:

* a PASS that says the review did not happen is REFUSED -- the piece is not
  passed;
* the REVIEWER is asked again, on the same deliverable, with the brief and
  the file attached -- because the reason it had nothing to say was that it
  could not SEE the file;
* after three asks the piece fails with the TRUTH: nobody was able to
  certify the file.

Two markers are NOT read on a pass, because a pass note can carry them in a
harmless way: "no brief" ("no brief change was required") and "did not
arrive".

These tests fail on the old tree, on the ASSERTION and not on an import:
the old tree recorded the pass and the piece PASSED.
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


#: The two LIVE blind passes. Verbatim.
LIVE_PASSES_THAT_SAY_NO_REVIEW_HAPPENED = (
    ("No deliverable received to review yet - worker piece "
     "(backend/src/domain.ts) is still being written; nothing to evaluate."),
    ("NOT A FINAL VERDICT - informational only, ignore until the file is "
     "confirmed on disk."),
)

#: A REAL pass from the same job: it says what it checked.
REAL_PASS = ("the copy names the CTA, the tone matches the brief, and every "
             "required section is present")

#: A pass whose notes carry an EXCLUDED marker in a harmless way.
PASS_THAT_SAYS_NO_BRIEF_CHANGE = ("Pass -- no brief change was required; the "
                                   "copy already says everything the brief "
                                   "asks for")


class TestAPassThatSaysNoReviewHappenedIsNotAPass(unittest.TestCase):
    """The QC may not pass a piece without having looked at it."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-noreview"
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

    def test_the_reader_exists(self) -> None:
        """There is ONE reader, so every path agrees about it."""
        from agentkernel import verdicts
        reader = getattr(verdicts, "pass_says_the_review_did_not_happen", None)
        self.assertIsNotNone(
            reader,
            "there is no reader that says whether a pass says the review "
            "did not happen")

    def test_the_reader_names_the_live_blind_passes(self) -> None:
        """THE LIVE CASE: two of the thirty files were passed on these."""
        from agentkernel import verdicts
        reader = getattr(verdicts, "pass_says_the_review_did_not_happen", None)
        self.assertIsNotNone(reader, "the reader is missing")
        for notes in LIVE_PASSES_THAT_SAY_NO_REVIEW_HAPPENED:
            with self.subTest(notes=notes[:40]):
                self.assertTrue(
                    reader(notes),
                    f"the live note {notes[:60]!r} says the review did not "
                    "happen, and the reader must say so")

    def test_the_reader_leaves_a_real_pass_alone(self) -> None:
        """THE OLD CASE MUST NOT CHANGE: a real pass is a real pass."""
        from agentkernel import verdicts
        reader = getattr(verdicts, "pass_says_the_review_did_not_happen", None)
        self.assertIsNotNone(reader, "the reader is missing")
        self.assertFalse(
            reader(REAL_PASS),
            "a pass that says what it checked was called a blind one")
        self.assertFalse(
            reader(PASS_THAT_SAYS_NO_BRIEF_CHANGE),
            "a pass that says 'no brief change was required' was called a "
            "blind one: the marker is excluded on a pass on purpose")

    def test_the_same_markers_are_read_on_a_fail(self) -> None:
        """ONE list per concept: the FAIL path reads them too."""
        from agentkernel import verdicts
        for notes in LIVE_PASSES_THAT_SAY_NO_REVIEW_HAPPENED:
            with self.subTest(notes=notes[:40]):
                self.assertTrue(
                    verdicts.fail_names_no_defect(notes),
                    "a fail on this note names no defect, so it must be "
                    "refused as well")

    # -- the rule ---------------------------------------------------------

    def test_the_live_blind_passes_are_refused(self) -> None:
        """THE LIVE CASE: the piece must NOT be marked certified."""
        for notes in LIVE_PASSES_THAT_SAY_NO_REVIEW_HAPPENED:
            with self.subTest(notes=notes[:40]):
                self._reset_to_in_qc()
                out = self._rule({"verdict": "pass", "notes": notes,
                                  "subtask_id": self.sub.id})
                self.assertEqual(
                    "pass_without_a_review", out.get("refused"),
                    f"the pass {notes[:60]!r} was recorded: the file was "
                    "certified by a reviewer that said it had not looked at "
                    "it")
                self.assertNotEqual(
                    SubtaskState.PASSED, self._piece().state,
                    "the piece was PASSED on a verdict that says no review "
                    "happened")
                self._ceo_messages()
                self._qc_messages()

    def test_the_refusal_says_what_to_do_instead(self) -> None:
        """A refusal that says how to fix it is a CORRECTION."""
        out = self._rule({"verdict": "pass",
                          "notes": LIVE_PASSES_THAT_SAY_NO_REVIEW_HAPPENED[1],
                          "subtask_id": self.sub.id})
        note = str(out.get("note") or "")
        self.assertTrue(note, "the refusal must say what to do instead")
        self.assertIn("rule again", note.lower())

    def test_the_reviewer_is_asked_again(self) -> None:
        """The piece is not stranded: the REVIEWER is asked again, on the
        same deliverable, with the brief and the file attached."""
        self._rule({"verdict": "pass",
                    "notes": LIVE_PASSES_THAT_SAY_NO_REVIEW_HAPPENED[0],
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

    def test_the_counter_moves(self) -> None:
        """The refusal is counted, so the operator can see it."""
        before = self.bus.crutch_counters.get("pass_without_a_review_refused",
                                               0)
        self._rule({"verdict": "pass",
                    "notes": LIVE_PASSES_THAT_SAY_NO_REVIEW_HAPPENED[1],
                    "subtask_id": self.sub.id})
        after = self.bus.crutch_counters.get("pass_without_a_review_refused",
                                              0)
        self.assertEqual(
            before + 1, after,
            "the refusal was not counted: the count is how the operator "
            "sees it")

    def test_the_count_is_saved_with_the_piece(self) -> None:
        """A cap that resets on the next save is not a cap."""
        self._rule({"verdict": "pass",
                    "notes": LIVE_PASSES_THAT_SAY_NO_REVIEW_HAPPENED[1],
                    "subtask_id": self.sub.id})
        self.assertEqual(
            1, int(getattr(self._piece(), "verdict_refusals", 0) or 0),
            "the refusal count was not saved with the piece, so the cap "
            "would reset on the next save")

    def test_after_the_cap_the_piece_fails_with_the_truth(self) -> None:
        """The cap ends in a STATE: nobody was able to certify the file."""
        for _ in range(3):
            self._reset_to_in_qc(reset_count=False)
            self._rule({"verdict": "pass",
                        "notes": LIVE_PASSES_THAT_SAY_NO_REVIEW_HAPPENED[1],
                        "subtask_id": self.sub.id})
        piece = self._piece()
        self.assertEqual(
            SubtaskState.FAILED, piece.state,
            "after three refusals the piece must fail, not sit for ever")
        self.assertIn(
            "certify", str(piece.last_notes or ""),
            "the piece failed without saying why: %r" % piece.last_notes)

    # -- the old case -----------------------------------------------------

    def test_a_real_pass_still_stands(self) -> None:
        """THE OLD CASE MUST NOT CHANGE: a real pass is recorded."""
        out = self._rule({"verdict": "pass", "notes": REAL_PASS,
                          "subtask_id": self.sub.id})
        self.assertEqual("pass", out.get("verdict"), out)
        self.assertEqual(SubtaskState.PASSED, self._piece().state)
        self.assertEqual(0, int(getattr(self._piece(), "verdict_refusals", 0)
                                 or 0))

    def test_a_pass_with_no_notes_is_still_refused_by_the_older_rule(self) -> None:
        """THE v2.2.280 CASE MUST NOT CHANGE: a pass with no reason is a
        rubber stamp."""
        out = self._rule({"verdict": "pass", "notes": "",
                          "subtask_id": self.sub.id})
        self.assertEqual("pass_without_a_reason", out.get("refused"), out)
        self.assertNotEqual(SubtaskState.PASSED, self._piece().state)

    def test_a_fail_that_names_a_real_defect_still_stands(self) -> None:
        """THE OLD CASE MUST NOT CHANGE: a real rejection is recorded."""
        out = self._rule({
            "verdict": "fail",
            "notes": ("FAIL -- the lockfile is hand-written and not "
                      "installable: it lists only the direct deps, with no "
                      "transitive closure and no integrity hashes, so "
                      "`npm ci` aborts."),
            "subtask_id": self.sub.id})
        self.assertEqual("fail", out.get("verdict"), out)
        self.assertEqual(SubtaskState.FAILED, self._piece().state)


if __name__ == "__main__":
    unittest.main()
