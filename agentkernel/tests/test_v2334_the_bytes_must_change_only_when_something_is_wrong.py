"""v2.2.334: THE BYTES MUST CHANGE ONLY WHEN SOMETHING IS WRONG WITH THEM.

THE LIVE PROOF -- the customer's LumiGreet job (44c4247c), measured on the
deployed v2.2.333 build, 2026-11-23.

``tests/e2e/flows.spec.ts`` was claimed by FIFTY-ONE pieces. Every one of
them was handed a brief, every one of them ended the same way, and the
file was never written:

    pieces that claimed the file:  51   (50 superseded, 1 failed)
    the file on disk:              35,672 bytes, 968 lines
    the file ends with:            8 unclosed brackets -- it stops in
                                   the middle of an expression:
                                       const pwned = await page.evaluate(
                                         () => (window as unknown as Record<string,
    write_file calls on the path:  0

So the worker never wrote it, the hand-over was refused three times, the
refusal cap was spent, and the file was marked EXHAUSTED: "Do NOT plan it
again: the refusal cap is spent, and the job will be reported with this
file named if it cannot be produced."

WHY THE WORKER NEVER WROTE IT. The kernel told it two things that cannot
both be true.

1. The BRIEF said: "This file is OWED by the job and there is no
   reviewer's verdict on it that names a defect, so there is nothing to
   answer and no notes to follow: write it from the deliverable's own
   requirements" -- and the file on disk was a fragment that was cut off
   in the middle of an expression.

2. The other owed brief said: "The file may not exist yet: that is why
   you are writing it, so do not read it first." The file DID exist, and
   it was not whole -- and the brief never said so.

And the NOTE said: "The file on disk is the OLD version of the file your
piece owes ... the bytes must CHANGE" -- true, and saying nothing about
the cut.

So the worker was told to produce a NEW version of a file it had been
told did not exist, was never told the file on disk was a fragment, and
spent its turn reading files the kernel refused ("a read cannot produce
your file") and running scripts the kernel refused ("a script cannot
produce your file"). Then the turn ended, the file had not moved, the
hand-over was refused, and the cap was spent.

THE RULE (v2.2.334). The state of the file on disk decides what the
worker is told, and it has FOUR states:

* the file is NOT on disk       -- write it;
* the file is INCOMPLETE        -- it was cut off, so it is not a
                                   deliverable: write it WHOLE, and the
                                   brief says so in as many words;
* the file is whole and the
  reviewer REJECTED it          -- the bytes must change (v2.2.256);
* the file is whole and nothing
  is wrong with it              -- the hand-over owns it; the worker is
                                   NOT told to rewrite good work.

And the cap re-arms: the exhaustion marks the v2.2.333 rule left behind
are HISTORY under v2.2.334, so the file is worked on again. The cap is
NOT lost -- it re-arms under the current rule.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import paths as job_paths  # noqa: E402
from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.model_client import ToolCall  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

#: A file that was cut off in the middle of an expression -- exactly what
#: the customer's ``tests/e2e/flows.spec.ts`` is.
CUT = (
    "export async function signIn(page: Page) {\n"
    "  await page.goto('/');\n"
    "  const value = await page.evaluate(() => (window as unknown as Record<string,\n"
)

#: A file that IS whole.
WHOLE = (
    "export async function signIn(page: Page) {\n"
    "  await page.goto('/');\n"
    "  return true;\n"
    "}\n"
)


class _NeverModel:
    async def complete(self, *a, **k):  # noqa: ANN001, ANN201
        raise AssertionError("the model must not be called")


class _Harness(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp.name
        self.addCleanup(self._restore_env)
        self.cid = "c-v2334"
        root = Path(self._tmp.name) / "companies" / "companies" / self.cid
        (root / "workspace" / "jobs").mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(root / "tasks.json")
        self.task = Task.new(
            "LumiGreet",
            spec={"deliverable_spec": {
                "required_files": ["tests/e2e/flows.spec.ts"],
                "entry": "tests/e2e/flows.spec.ts"}},
            created_by="OWNER")
        self.store.save(self.task)
        self.bus = MessageBus(Path(self._tmp.name) / "messages.jsonl")
        cfg = AgentConfig(role="Programmer", company_id=self.cid,
                          system_prompt="",
                          inbox=self.bus.subscribe("Programmer"),
                          preferred_model="mock", max_iterations=2)
        self.agent = Agent(config=cfg, bus=self.bus, tasks=self.store,
                           meter=None, model_client=_NeverModel())
        self.agent.current_task_id = self.task.id
        self.name = "tests/e2e/flows.spec.ts"
        self.rel = "jobs/%s/%s" % (self.task.id, self.name)
        self.path = job_paths.job_dir(self.cid, self.task.id) / self.name
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _write(self, body: str) -> Path:
        self.path.write_text(body, encoding="utf-8")
        return self.path

    def _sentence(self) -> str:
        """The ONE reader of the file's state -- asserted, not assumed.

        v2.2.334. A test for a new rule must fail on the OLD tree on an
        ASSERTION. So the reader is checked for FIRST: an AttributeError
        would prove that the function is missing, not that the rule is
        wrong.
        """
        self.assertTrue(hasattr(job_paths, "owed_file_state_sentence"),
                        "there is no reader of the file's state")
        return str(job_paths.owed_file_state_sentence(
            self.cid, self.task.id, self.name, self.rel))

    def _revision(self, judged: bool = False,
                  body: str = CUT,
                  feedback: str | None = None) -> Subtask:
        """A revision piece over a file that is ALREADY on disk.

        ``judged=False`` is the live case: the reviewer never ruled on
        this file, so nothing can PROVE the bytes on disk are "the
        version the QC rejected".

        ``feedback`` is the reviewer's verdict on the piece -- "" when the
        reviewer named no defect, and a string when it named one.
        """
        self._write(body)
        old = Subtask.new(parent_id=self.task.id, assigned_to="Programmer",
                           title="write %s" % self.name,
                           spec={"output_path": self.rel})
        old.state = SubtaskState.FAILED
        if judged:
            digest = hashlib.sha256(self.path.read_bytes()).hexdigest()
            old.qc_file_hash = digest
            old.qc_content_hash = digest
            # v2.2.335. THE FIXTURE CARRIES A REAL REJECTION OF ITS OWN
            # FILE.
            #
            # The rejection used to be a hash and nothing else: no verdict
            # and no notes. That is the shape of a rejection that named NO
            # defect, and v2.2.335 says such a piece is not owed a rework
            # -- so it would no longer be nagged. The rule this test
            # guards (a file the reviewer REALLY rejected is still nagged)
            # is still tested, and only the case that changed moved.
            old.last_verdict = "fail"
            old.last_notes = (
                "the reviewer rejected %s: it does not close the bracket "
                "it opens." % self.name)
        self.store.save_subtask(old)
        spec: dict = {"output_path": self.rel, "revision_of": old.id}
        if feedback:
            spec["qc_feedback"] = feedback
        piece = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="%s -- owed by the job (no owner)" % self.name,
            spec=spec)
        piece.state = SubtaskState.RUNNING
        piece.created_at = time.time() + 30.0
        self.store.save_subtask(piece)
        self.agent.current_subtask_id = piece.id
        (self.agent._piece_file_rel, self.agent._piece_file_abs,
         self.agent._piece_file_start) = self.agent._piece_file_snapshot()
        self.agent._piece_file_piece = self.agent._piece_file_piece_of(
            self.agent._piece_file_rel)
        return piece


class TestTheBriefSaysWhatTheFileIs(_Harness):
    """THE BRIEF MUST SAY WHAT THE FILE ON DISK IS."""

    def test_the_owed_brief_says_the_file_was_cut_off(self) -> None:
        """THE FIX. The brief says the file is INCOMPLETE."""
        self._write(CUT)
        from agentkernel.agent import _owed_file_plan_items
        items = _owed_file_plan_items(self.store, self.task.id, self.cid)
        self.assertTrue(items, "nothing was planned for the owed file")
        brief = str((items[0].get("spec") or {}).get("brief") or "")
        self.assertIn("INCOMPLETE", brief,
                      "the brief does not say the file was cut off: %r"
                      % (brief,))
        self.assertIn("cut off", brief,
                      "the brief does not say the file was cut off: %r"
                      % (brief,))
        self.assertIn("append=true", brief,
                      "the brief does not say how to finish it: %r"
                      % (brief,))

    def test_the_owed_brief_does_not_say_the_file_may_not_exist(self) -> None:
        """THE FIX. The old sentence is FALSE for a file that is there."""
        self._write(CUT)
        from agentkernel.agent import _owed_file_plan_items
        items = _owed_file_plan_items(self.store, self.task.id, self.cid)
        brief = str((items[0].get("spec") or {}).get("brief") or "")
        self.assertNotIn("may not exist yet", brief,
                         "the brief says the file may not exist: %r"
                         % (brief,))

    def test_the_rescue_brief_says_the_file_was_cut_off(self) -> None:
        """THE FIX. The OTHER owed brief says it too."""
        self._write(CUT)
        old = Subtask.new(parent_id=self.task.id, assigned_to="Programmer",
                           title="write %s" % self.name,
                           spec={"output_path": self.rel})
        old.state = SubtaskState.FAILED
        self.store.save_subtask(old)
        from agentkernel.agent import _replacement_rescue_plan
        items = _replacement_rescue_plan(self.store, self.task.id, self.cid)
        briefs = [str((i.get("spec") or {}).get("brief") or "") for i in items]
        self.assertTrue(briefs, "the rescue planned nothing")
        self.assertTrue(any("INCOMPLETE" in b for b in briefs),
                        "no rescue brief says the file was cut off: %r"
                        % (briefs,))


class TestTheNoteSaysTheFileWasCutOff(_Harness):
    """THE NOTE MUST SAY WHAT THE FILE ON DISK IS."""

    def test_the_note_says_the_file_is_incomplete(self) -> None:
        """THE FIX. The note names the cut and says how to finish it."""
        self._revision()
        note, moved = asyncio.run(self.agent._piece_file_status())
        self.assertTrue(note, "the kernel said nothing about the file")
        self.assertFalse(moved, "the turn is treated as delivered")
        self.assertIn("INCOMPLETE", note,
                      "the note does not say the file was cut off: %r"
                      % (note,))
        self.assertIn(self.rel, note,
                      "the note does not name the path: %r" % (note,))
        self.assertIn("append=true", note,
                      "the note does not say how to finish it: %r" % (note,))

    def test_the_script_that_cannot_produce_a_cut_off_file_is_refused(self) -> None:
        """THE OLD CASE. A script still cannot produce the file."""
        self._revision()
        asyncio.run(self.agent._piece_file_status())
        out = asyncio.run(self.agent._piece_file_explore_refusal(
            ToolCall(name="run_python", arguments={"code": "print(1)"})))
        self.assertIsNotNone(out, "the script was allowed: %r" % (out,))
        self.assertEqual(out.get("refused"), "exploring_instead_of_writing")
        self.assertIn(self.rel, out.get("note", ""),
                      "the refusal does not name the file: %r"
                      % (out.get("note"),))

    def test_a_whole_file_the_reviewer_rejected_is_still_nagged(self) -> None:
        """THE OLD CASE. A real rejection keeps its wording."""
        self._revision(judged=True, body=WHOLE)
        note, moved = asyncio.run(self.agent._piece_file_status())
        self.assertTrue(note, "the kernel said nothing about the file")
        self.assertFalse(moved, "the turn is treated as delivered")
        self.assertIn("REJECTED", note,
                      "the note does not say the file was rejected: %r"
                      % (note,))
        self.assertNotIn("INCOMPLETE", note,
                         "a whole file is not incomplete: %r" % (note,))

    def test_a_whole_file_on_a_plain_piece_is_not_nagged(self) -> None:
        """THE OLD CASE. A file that is fine is left alone."""
        self._write(WHOLE)
        piece = Subtask.new(parent_id=self.task.id, assigned_to="Programmer",
                            title="write %s" % self.name,
                            spec={"output_path": self.rel})
        piece.state = SubtaskState.RUNNING
        self.store.save_subtask(piece)
        self.agent.current_subtask_id = piece.id
        (self.agent._piece_file_rel, self.agent._piece_file_abs,
         self.agent._piece_file_start) = self.agent._piece_file_snapshot()
        self.agent._piece_file_piece = self.agent._piece_file_piece_of(
            self.agent._piece_file_rel)
        note, moved = asyncio.run(self.agent._piece_file_status())
        self.assertEqual(note, "", "the kernel nagged a good file: %r"
                         % (note,))
        self.assertTrue(moved, "the turn is treated as undelivered")


class TestACutOffFileIsStillOwed(_Harness):
    """A FRAGMENT IS NOT THE DELIVERABLE."""

    def test_a_cut_off_file_is_still_owed(self) -> None:
        """THE FIX. The piece is still owed a WHOLE file."""
        self._revision()
        owed = asyncio.run(self.agent._piece_owes_work())
        self.assertIsNotNone(owed,
                             "the kernel thinks the fragment is the "
                             "deliverable")

    def test_a_whole_file_is_not_owed(self) -> None:
        """THE OLD CASE. A whole file is not owed."""
        self._revision(body=WHOLE)
        owed = asyncio.run(self.agent._piece_owes_work())
        self.assertIsNone(owed, "the kernel thinks a good file is owed")


class TestTheCapReArms(_Harness):
    """THE CAP IS NOT LOST: IT RE-ARMS UNDER THE CURRENT RULE."""

    def _exhausted(self, rule: str) -> Subtask:
        piece = Subtask.new(parent_id=self.task.id, assigned_to="Programmer",
                            title="write %s" % self.name,
                            spec={"output_path": self.rel})
        piece.state = SubtaskState.FAILED
        piece.notes = [{"kind": "revision_exhausted", "at": time.time(),
                        "by": "harness", "reason": "the cap was spent",
                        "rule": rule}]
        self.store.save_subtask(piece)
        return piece

    def test_the_mark_of_the_previous_rule_is_history(self) -> None:
        """THE FIX. The v2.2.333 exhaustion does not keep the file."""
        piece = self._exhausted("v2.2.333")
        self.assertFalse(job_paths.piece_is_exhausted(piece),
                         "a mark made under an old rule is still debt")

    def test_the_mark_of_the_current_rule_is_debt(self) -> None:
        """THE OLD CASE. The current rule's mark still holds."""
        piece = self._exhausted(job_paths.REVISION_REFUSAL_RULE)
        self.assertTrue(job_paths.piece_is_exhausted(piece),
                        "the current rule's mark is not debt")

    def test_a_mark_with_no_rule_at_all_is_debt(self) -> None:
        """THE OLD CASE. A mark the kernel cannot attribute is not history."""
        piece = self._exhausted("")
        self.assertTrue(job_paths.piece_is_exhausted(piece),
                        "an unattributable mark is not debt")


class TestNothingToAnswerIsNothingToChange(_Harness):
    """A REVISION WITH NOTHING TO ANSWER OWES NO REWRITE.

    Live proof -- the customer's LumiGreet job (44c4247c), measured on
    the deployed v2.2.333 build: FOURTEEN live pieces were re-working
    files that were already whole on disk, and NOT ONE of them changed a
    byte. They were told "the bytes must CHANGE" and they had nothing to
    change -- and every read and every script they tried was refused
    with "a read cannot produce your file".
    """

    def test_a_revision_with_no_verdict_is_not_nagged(self) -> None:
        """THE FIX. There is nothing to answer, so there is nothing to say."""
        self._revision(body=WHOLE)
        note, moved = asyncio.run(self.agent._piece_file_status())
        self.assertEqual(note, "", "the kernel nagged a file with nothing "
                                   "to answer: %r" % (note,))
        self.assertTrue(moved, "the turn is treated as undelivered")

    def test_a_revision_whose_verdict_is_about_another_file_is_not_nagged(self) -> None:
        """THE FIX. The notes name ANOTHER file (v2.2.332's reader)."""
        self._revision(
            body=WHOLE,
            feedback="FAIL -- frontend/vite.config.ts DOES NOT EXIST on disk")
        note, moved = asyncio.run(self.agent._piece_file_status())
        self.assertEqual(note, "", "the kernel nagged a file the verdict "
                                   "is not about: %r" % (note,))
        self.assertTrue(moved, "the turn is treated as undelivered")

    def test_the_read_is_not_refused_when_there_is_nothing_to_write(self) -> None:
        """THE FIX. A read is not "exploring instead of writing"."""
        self._revision(body=WHOLE)
        asyncio.run(self.agent._piece_file_status())
        out = asyncio.run(self.agent._piece_file_explore_refusal(
            ToolCall(name="read_file", arguments={"path": self.rel})))
        self.assertIsNone(out, "the read was refused: %r" % (out,))

    def test_a_revision_with_a_verdict_on_its_own_file_is_still_nagged(self) -> None:
        """THE OLD CASE. A real rejection of this file still demands work."""
        self._revision(body=WHOLE,
                       feedback="FAIL -- tests/e2e/flows.spec.ts does not "
                                "close the bracket it opens.")
        note, moved = asyncio.run(self.agent._piece_file_status())
        self.assertTrue(note, "the kernel said nothing about the file")
        self.assertFalse(moved, "the turn is treated as delivered")
        self.assertIn(self.rel, note,
                      "the note does not name the path: %r" % (note,))

    def test_a_cut_off_file_is_still_nagged_without_any_verdict(self) -> None:
        """THE FIX. A fragment is work even when nobody complained."""
        self._revision(body=CUT)
        note, moved = asyncio.run(self.agent._piece_file_status())
        self.assertTrue(note, "the kernel said nothing about the fragment")
        self.assertFalse(moved, "the turn is treated as delivered")
        self.assertIn("INCOMPLETE", note,
                      "the note does not say the file was cut off: %r"
                      % (note,))


class TestTheStateReader(_Harness):
    """ONE READER OF THE FILE'S STATE."""

    def test_the_reader_exists(self) -> None:
        """THE FIX. There is ONE reader of what the file is."""
        self.assertTrue(hasattr(job_paths, "owed_file_state_sentence"),
                        "there is no reader of the file's state")

    def test_a_file_that_is_not_there(self) -> None:
        """THE FIX. The reader says so."""
        self.assertFalse(self.path.exists())
        sentence = self._sentence()
        self.assertIn("not on disk", sentence,
                      "the reader does not say the file is missing: %r"
                      % (sentence,))

    def test_a_file_that_was_cut_off(self) -> None:
        """THE FIX. The reader says it was cut off."""
        self._write(CUT)
        sentence = self._sentence()
        self.assertIn("INCOMPLETE", sentence,
                      "the reader does not say the file was cut off: %r"
                      % (sentence,))

    def test_a_whole_file(self) -> None:
        """THE FIX. The reader says the file is fine."""
        self._write(WHOLE)
        sentence = self._sentence()
        self.assertIn("whole", sentence,
                      "the reader does not say the file is whole: %r"
                      % (sentence,))
        self.assertNotIn("INCOMPLETE", sentence,
                         "a whole file is not incomplete: %r" % (sentence,))


if __name__ == "__main__":
    unittest.main()
