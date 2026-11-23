"""A VERDICT THAT NAMES NO DEFECT IS NOT A VERDICT, AND A VERDICT ON A DEAD
BRANCH DOES NOT BRING IT BACK.

v2.2.339. Found LIVE, in the customer's own job (company ``b0882d0f5ac3``,
job ``44c4247c-b201-4c5f-aa68-6a773cb85135``), measured on the deployed
v2.2.338 build on 2026-11-23.

THE JOB HAD ALL THIRTY FILES AND WAITED ON A NOTE THAT NAMED NO DEFECT.

The declared set is THIRTY files. Every one of them was whole on disk.
The one file the job still owed was ``infra/compose.production.yaml`` --
16,157 bytes of real, detailed content -- and it had been through
**NINETY-TWO pieces**.

What kept it owed was a "rejection" whose notes were this:

    Context for job 44c4247c-... was compacted away and I cannot see the
    brief or the referenced images (URLs only). Requesting the brief
    details (service name, image tag, ports, env/secrets, datastores,
    proxy/TLS) from OWNER before writing infra/compose.production.yaml,
    to avoid shipping a placeholder compose file.

That note names NOTHING about what is wrong with the file. It says the
WRITER lost its context and is asking for the brief. The v2.2.312 rule
says a verdict that names no defect is not a verdict -- and the DETECTOR
missed it, because the detector is a list of the wordings the provider
used BEFORE.

THE THREE RULES

1. **The wordings are the wordings the provider ACTUALLY used.** The
   marker list gains the stems of this note: ``compacted away``,
   ``cannot see the brief`` and ``requesting the brief``.

2. **THE UNWRAPPER UNWRAPS; THE DECIDER DECIDES.**
   ``paths._reviewer_verdict_for_a_file`` took the notes as they were,
   so a hollow verdict was read as a rejection -- and the file was owed
   a rework nobody had asked for. The question "does this verdict name a
   defect?" is asked by the reader that DECIDES what is owed, with the
   ONE reader of that question (``actionable_notes``) -- not by the
   reader that unwraps. And the reader moves on to the piece the
   reviewer ACTUALLY rejected, so a hollow verdict cannot hide a real
   one.

   The first draft of this rule put the judgement INSIDE the unwrapper,
   so a hollow verdict came back as "". That broke the shipped v2.2.316
   contract -- the reader must hand back the reviewer's own text -- and
   the two contracts were fighting over one function. The rule is split
   where the CONSEQUENCES split: the unwrapper unwraps, the decider
   decides.

3. **A verdict on a piece that was SUPERSEDED does not bring it back.**
   Piece ``4d15a40c`` was superseded at 16:29:50 ("dropped by the
   current plan") and the verdict arrived at 16:35:45 -- 354.9 seconds
   LATER. It moved the piece from ``superseded`` back to ``failed``, and
   the job waited for ever. The verdict is RECORDED; the piece stays
   replaced. Whether the file is still owed is the revive path's
   question, and it already answers it.

These tests fail on the old tree on the ASSERTION and not on an import.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from agentkernel import paths
from agentkernel import verdicts
from agentkernel.task import Subtask, SubtaskState, Task
from agentkernel.task_store import TaskStore


#: The note the provider ACTUALLY wrote, verbatim.
THE_LIVE_NOTE = (
    "Context for job 44c4247c-b201-4c5f-aa68-6a773cb85135 was compacted "
    "away and I cannot see the brief or the referenced images (URLs only). "
    "Requesting the brief details (service name, image tag, ports, "
    "env/secrets, datastores, proxy/TLS) from OWNER before writing "
    "infra/compose.production.yaml, to avoid shipping a placeholder "
    "compose file."
)

#: A REAL finding: it names the file, the defect and the fix.
A_REAL_FINDING = (
    "FAIL -- six of the file's own documented promises are not met by the "
    "code. 1. `runOnce(now)` ignores `now` -- a dead parameter. Thread the "
    "instant through `expireUnusedInvites(now)` and `publishDailyPrompt(now)`."
)


class TestTheWordingsTheProviderActuallyUsed(unittest.TestCase):
    """A verdict that names no defect is not a verdict."""

    def test_the_live_note_names_no_defect(self) -> None:
        self.assertTrue(
            verdicts.fail_names_no_defect(THE_LIVE_NOTE),
            "the note names no defect in the file: it says the writer lost "
            "its context and is asking for the brief")

    def test_the_live_note_is_not_actionable(self) -> None:
        self.assertEqual(
            "", verdicts.actionable_notes(THE_LIVE_NOTE),
            "there is nothing in that note for a worker to act on")

    def test_a_real_finding_is_still_a_finding(self) -> None:
        """THE OLD CASE MUST NOT CHANGE: a real defect is not refused."""
        self.assertFalse(verdicts.fail_names_no_defect(A_REAL_FINDING))
        self.assertEqual(A_REAL_FINDING,
                         verdicts.actionable_notes(A_REAL_FINDING))

    def test_the_old_wordings_still_count(self) -> None:
        for note in ("placeholder - not a real review",
                     "Not yet written -- I have not received the brief",
                     "NOT A FINAL VERDICT - informational only",
                     "No deliverable received to review yet"):
            self.assertTrue(verdicts.fail_names_no_defect(note), note)

    def test_the_pass_rule_reads_the_same_markers(self) -> None:
        self.assertTrue(verdicts.pass_says_the_review_did_not_happen(
            THE_LIVE_NOTE),
            "the same sentence names the reviewer's own trouble, whichever "
            "verdict it is attached to")


class TestTheReaderOfAFileVerdict(unittest.TestCase):
    """ONE reader per contract: the reader of a verdict reads it through
    the same reader the QC path refuses with."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-verdict"
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.store = TaskStore(self.root / "companies" / self.cid / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        self.job_id = self.task.id
        self.job_dir = (self.root / "companies" / self.cid / "workspace"
                        / "jobs" / self.job_id)
        self.job_dir.mkdir(parents=True, exist_ok=True)
        (self.job_dir / "infra").mkdir(parents=True, exist_ok=True)
        (self.job_dir / "infra" / "compose.production.yaml").write_text(
            "services:\n  api:\n    build: .\n", encoding="utf-8")

    def tearDown(self) -> None:
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

    def _piece(self, name: str, verdict: str = "fail",
               notes: str = "", state: str = "failed") -> Subtask:
        sub = Subtask.new(
            parent_id=self.job_id, assigned_to="Programmer",
            title="Write %s" % name,
            spec={"output_path": "jobs/%s/%s" % (self.job_id, name)})
        sub.deliverable_path = "jobs/%s/%s" % (self.job_id, name)
        sub.last_verdict = verdict
        sub.last_notes = notes
        if state == "failed":
            sub.transition(SubtaskState.RUNNING, by="harness")
            sub.transition(SubtaskState.FAILED, by="kernel")
        elif state == "superseded":
            sub.transition(SubtaskState.RUNNING, by="harness")
            sub.transition(SubtaskState.SUPERSEDED, by="kernel", force=True)
        self.store.save_subtask(sub)
        return sub

    def test_the_reader_hands_back_the_reviewers_own_words(self) -> None:
        """THE OLD CASE MUST NOT CHANGE.

        v2.2.316: the reader hands the worker what the REVIEWER said, not
        the kernel's own sentence wrapped around it. The reviewer's words
        are data -- even when what they say is useless -- and this reader
        does not throw them away.
        """
        piece = self._piece("infra/compose.production.yaml",
                             notes=THE_LIVE_NOTE)
        notes, judged = paths._reviewer_verdict_for_a_file(
            [piece], "compose.production.yaml")
        self.assertIn("compacted away", notes,
                      "the reader must hand back the reviewer's own text")
        self.assertEqual("", judged,
                         "a verdict that names no defect judged no bytes")

    def test_the_reader_moves_on_to_the_piece_actually_rejected(self) -> None:
        """A HOLLOW VERDICT DOES NOT MASK A REAL ONE.

        v2.2.237: the notes for a file are the newest piece the reviewer
        ACTUALLY rejected. A note that names no defect is not a rejection,
        so it cannot be the answer -- and it must not hide the real
        verdict that came before it.
        """
        older = self._piece("infra/compose.production.yaml",
                             notes=A_REAL_FINDING)
        older.created_at = 100.0
        newer = self._piece("infra/compose.production.yaml",
                             notes=THE_LIVE_NOTE)
        newer.created_at = 200.0
        self.store.save_subtask(older)
        self.store.save_subtask(newer)
        notes, _judged = paths._reviewer_verdict_for_a_file(
            [older, newer], "compose.production.yaml")
        self.assertEqual(A_REAL_FINDING, notes,
                         "the reader must move on to the piece the reviewer "
                         "actually rejected, not stop at the hollow one")

    def test_the_live_note_never_reaches_the_worker(self) -> None:
        """THE PLAN PAYLOAD IS WHAT THE COO IS TOLD TO COPY VERBATIM."""
        piece = self._piece("infra/compose.production.yaml",
                             notes=THE_LIVE_NOTE)
        out = paths._notes_about_the_file_on_disk(
            [piece], piece, {piece.id: piece})
        self.assertEqual("", out,
                         "the worker must never be handed a note that names "
                         "no defect: there is nothing in it to act on")

    def test_a_real_verdict_is_still_the_files_verdict(self) -> None:
        """THE OLD CASE MUST NOT CHANGE."""
        piece = self._piece("infra/compose.production.yaml",
                             notes=A_REAL_FINDING)
        notes, _judged = paths._reviewer_verdict_for_a_file(
            [piece], "compose.production.yaml")
        self.assertEqual(A_REAL_FINDING, notes)

    def test_a_hollow_verdict_does_not_owe_the_file(self) -> None:
        """THE WHOLE POINT: the file is whole on disk, nobody has asked
        for it to change, so it owes nothing."""
        self._piece("infra/compose.production.yaml", notes=THE_LIVE_NOTE)
        self.assertFalse(
            paths.file_owes_work(self.store, self.job_id,
                                 "infra/compose.production.yaml",
                                 company_id=self.cid),
            "the note names no defect, so there is no rejection to answer "
            "and the file owes nothing")

    def test_a_real_verdict_does_owe_the_file(self) -> None:
        """THE OLD CASE MUST NOT CHANGE: a real rejection is still owed."""
        piece = self._piece("infra/compose.production.yaml",
                             notes=A_REAL_FINDING)
        import hashlib
        digest = hashlib.sha256(
            (self.job_dir / "infra" / "compose.production.yaml")
            .read_bytes()).hexdigest()
        piece.qc_file_hash = digest
        self.store.save_subtask(piece)
        self.assertTrue(
            paths.file_owes_work(self.store, self.job_id,
                                 "infra/compose.production.yaml",
                                 company_id=self.cid),
            "a real rejection of bytes that are still on disk is still owed")


class TestAVerdictOnADeadBranch(unittest.TestCase):
    """A verdict on a piece that was replaced does not bring it back."""

    def test_a_superseded_piece_is_not_revived_by_a_verdict(self) -> None:
        from agentkernel import tools
        import asyncio

        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        try:
            root = Path(tmp.name)
            cid = "co-dead"
            old = os.environ.get("AGENT_CORP_DATA")
            os.environ["AGENT_CORP_DATA"] = str(root)
            try:
                store = TaskStore(root / "companies" / cid / "tasks.json")
                task = Task.new("job", spec={}, created_by="test")
                store.save(task)
                job_dir = (root / "companies" / cid / "workspace" / "jobs"
                           / task.id)
                job_dir.mkdir(parents=True, exist_ok=True)
                (job_dir / "app.ts").write_text("export const a = 1;\n",
                                                encoding="utf-8")
                sub = Subtask.new(
                    parent_id=task.id, assigned_to="Programmer",
                    title="Write app.ts",
                    spec={"output_path": "jobs/%s/app.ts" % task.id})
                sub.deliverable_path = "jobs/%s/app.ts" % task.id
                sub.transition(SubtaskState.RUNNING, by="harness")
                sub.transition(SubtaskState.IN_QC, by="Programmer")
                sub.transition(SubtaskState.SUPERSEDED, by="kernel",
                               force=True)
                store.save_subtask(sub)

                class _Bus:
                    def __init__(self) -> None:
                        self.crutch_counters: dict[str, int] = {}

                ctx = type("_Ctx", (), {})()
                ctx.tasks = store
                ctx.bus = _Bus()
                ctx.company_id = cid
                ctx.current_task_id = task.id
                ctx.current_subtask_id = None

                loop = asyncio.new_event_loop()
                try:
                    out = loop.run_until_complete(
                        tools._record_qc_verdict(
                            sub, "fail", "the file does not compile",
                            "jobs/%s/app.ts" % task.id, ctx))
                finally:
                    loop.close()

                self.assertEqual(
                    "verdict_on_a_dead_branch", out.get("refused"),
                    "a verdict on a piece that was replaced must not bring "
                    "it back: %r" % (out,))
                again = store.get_subtask(sub.id)
                self.assertEqual(
                    SubtaskState.SUPERSEDED, again.state,
                    "the piece stays replaced: a verdict cannot revive it")
                self.assertEqual(1, ctx.bus.crutch_counters.get(
                    "verdict_on_a_dead_branch", 0))
            finally:
                if old is None:
                    os.environ.pop("AGENT_CORP_DATA", None)
                else:
                    os.environ["AGENT_CORP_DATA"] = old
        finally:
            tmp.cleanup()

    def test_the_counter_is_registered(self) -> None:
        from agentkernel.bus import MessageBus
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        try:
            bus = MessageBus(Path(tmp.name) / "messages.jsonl")
            self.assertIn("verdict_on_a_dead_branch", bus.crutch_counters)
        finally:
            tmp.cleanup()


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
