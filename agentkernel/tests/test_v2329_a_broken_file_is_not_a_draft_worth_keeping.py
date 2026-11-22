"""A FILE THAT IS NOT WHOLE IS NOT A DRAFT, AND THE WORKER IS TOLD HOW
TO FINISH IT (v2.2.329).

Found LIVE, in the customer's own job (company ``b0882d0f5ac3``, job
``44c4247c-b201-4c5f-aa68-6a773cb85135``), measured on the deployed
v2.2.328 build on 2026-11-22.

WHAT HAPPENED
-------------

``tests/e2e/flows.spec.ts`` was on disk at 35,672 bytes with eight
unclosed brackets -- a provider response that was cut off in the middle
of an expression. The Programmer wrote the file, and then tried to fix
it, and the fix was REFUSED twice::

    turn ended after stop reason: the same action was refused twice
        (write_file jobs/44c4247c-.../tests/e2e/flows.spec.ts)
    hand-off on disk REFUSED for 44c4247c: the file at
        jobs/44c4247c-.../tests/e2e/flows.spec.ts is the version the QC
        REJECTED (content hash b0c3c9380cc613eea5bec8b7e8de36da).
        Telling the worker to redo the work instead of handing over the
        rejected bytes.

Three rules held it there, and all three were about the WORKER rather
than about the file.

**1. "A worker writes its deliverable ONCE per turn."** The repair of a
file that does not parse was refused as a re-draft ("already written in
this turn"). The rule exists -- on the live run a model called
write_file SIX times with six drafts of a file that was already fine --
but a file that does not PARSE is not a draft worth protecting, and a
worker that wrote one cannot fix it in the same turn.

**2. The keep-the-best rule compared by SIZE.** With no deterministic
checks to compare, "a candidate shorter than the existing one is strictly
worse" -- so the truncated file WON every comparison, and the worker's
rewrite was refused as "worse than the draft already on disk".

**3. The worker was never told.** The kernel had just written the bytes
and KNEW the file was cut off, and the write result said nothing about
it. The worker was told, at the hand-over, that the file was "the
version the QC REJECTED" -- true, and silent about the cut.

And then the debt was charged to the worker: because the rewrite was
refused, the bytes did not change, so the hand-over was refused for an
UNCHANGED content hash, the cap was spent, and the file was marked
exhausted -- which stopped it being OWED. The job could never come back
to it.

THE RULE
--------

1. **A file that is not whole is not a draft worth keeping.** v2.2.322
   already said it: "a file that was not a whole file was never
   shipped".
2. **A file that is not whole may be written again in the same turn.**
   A repair is not a re-draft.
3. **The write says when the file is not whole, and how to finish it.**
   An APPEND is not a re-draft, and it is the only way to finish a file
   that does not fit in one message.
4. **The refusal rule moves, so the debt the old rule produced is
   history.** The cap is not lost: it re-arms under the current rule.

The reader is ``complete.file_incomplete_reason`` -- the SAME reader the
delivery gate, the owed-file reader and the write gate ask, so the four
cannot disagree about which files are broken.

These tests fail on the old tree on the ASSERTION and not on an import.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import paths as job_paths  # noqa: E402
from agentkernel import tools as tools_mod  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402

CID = "co-v2329"
NAME = "tests/e2e/flows.spec.ts"
#: A file that was cut off in the middle of an expression.
TRUNCATED = ("export async function flows(page) {\n"
             "  await page.getByText('hello').click(\n")
#: A WHOLE file, and a SHORTER one -- so the size rule would fire.
SHORTER_WHOLE = "export const flows = 1;\n"
WHOLE = ("export async function flows(page) {\n"
         "  await page.getByText('hello').click();\n}\n")


class _Stub:
    def __init__(self) -> None:
        self.calls: list[dict] = []


class _Harness:
    """A job, a piece that owns one file, and the file on disk.

    ``role`` matters: a role WITH a card that carries checks compares
    drafts by the checks (and a tie goes to the incoming candidate),
    while a role with NO card compares them by SIZE -- and the size
    comparison is the one that kept the broken file.
    """

    def __init__(self, case: unittest.TestCase, on_disk: str,
                 role: str = "Programmer") -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        case.addCleanup(lambda: tmp.cleanup())
        old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = tmp.name
        case.addCleanup(_Harness._restore_env, old)
        self.root = Path(tmp.name)
        (self.root / "companies" / CID / "workspace" / "jobs").mkdir(
            parents=True, exist_ok=True)
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to=role,
            title="redo %s" % NAME,
            spec={"output_path": "jobs/%s/%s" % (self.task.id, NAME),
                  "deliverable_spec": {"required_files": [NAME],
                                       "entry": NAME}})
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(self.sub)
        # The SIBLING that produced the file. This is the live shape: the
        # file on disk was written by an earlier piece, and this piece is
        # the revision that has to replace it. The keep-the-best rule
        # only compares against a file the piece OWNS, and that is what
        # the sibling's deliverable_path records.
        self.sibling = Subtask.new(
            parent_id=self.task.id, assigned_to=role,
            title="write %s" % NAME,
            spec={"output_path": "jobs/%s/%s" % (self.task.id, NAME)})
        self.sibling.deliverable_path = "jobs/%s/%s" % (self.task.id, NAME)
        self.sibling.transition(SubtaskState.FAILED, by="harness")
        self.store.save_subtask(self.sibling)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = CID
        case.addCleanup(self.close)
        self.written: set[str] = set()
        self.path = (self.root / "companies" / CID / "workspace" / "jobs"
                     / self.task.id / NAME)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(on_disk, encoding="utf-8")

    def ctx(self) -> ToolContext:
        return ToolContext(
            role="Programmer", company_id=CID, bus=self.bus, tasks=self.store,
            state=_Stub(), meter=None, current_task_id=self.task.id,
            current_subtask_id=self.sub.id, turn_written_paths=self.written)

    def write(self, content: str) -> dict:
        from agentkernel.tools import _write_file
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_write_file.fn(
                {"path": "jobs/%s/%s" % (self.task.id, NAME),
                 "content": content}, self.ctx()))
        finally:
            loop.close()

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _restore_env(old: str | None) -> None:
        if old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = old


class TestTheWorkerIsTold(unittest.TestCase):
    """Rule 3. The kernel knows; the worker did not."""

    def test_the_write_says_the_file_is_not_whole(self) -> None:
        """THE LIVE CASE. The worker was never told its file was cut."""
        harness = _Harness(self, WHOLE)
        out = harness.write(TRUNCATED)
        note = str(out.get("note") or "")
        self.assertIn(
            "NOT A WHOLE FILE", note.upper(),
            "the kernel had just written the bytes and KNEW the file was "
            "cut off, and the write result said nothing about it: the "
            "worker was told, at the hand-over, that the file was 'the "
            "version the QC REJECTED', which is true and silent about the "
            "cut. note=%r" % (note,))
        self.assertIn(
            "append=true", note,
            "the note must say HOW to finish the file: an append is not a "
            "re-draft, and it is the only way to finish a file that does "
            "not fit in one message. note=%r" % (note,))
        self.assertIn("not_whole", out,
                      "the result must carry the reason the file is not "
                      "whole")


class TestABrokenFileMayBeRepaired(unittest.TestCase):
    """Rule 2. A repair is not a re-draft."""

    def test_a_broken_file_may_be_written_again_in_the_same_turn(self) -> None:
        """THE LIVE CASE. The repair was refused as a re-draft."""
        harness = _Harness(self, WHOLE)
        harness.write(TRUNCATED)
        out = harness.write(SHORTER_WHOLE)
        self.assertNotIn(
            "already_written", out,
            "the file the worker had just written does not parse, so the "
            "worker's repair is not a re-draft: the duplicate-write rule "
            "refused it, the model tried again, the same refusal came "
            "back, and the turn ended with a broken file on disk. out=%r"
            % (out,))


class TestABrokenFileIsNotADraftWorthKeeping(unittest.TestCase):
    """Rule 1. The size comparison cannot keep a file that does not
    parse."""

    def test_a_broken_file_is_not_kept_over_a_rewrite(self) -> None:
        """THE LIVE CASE. The truncated file won every comparison."""
        harness = _Harness(self, TRUNCATED, role="NotARole")
        out = harness.write(SHORTER_WHOLE)
        self.assertNotIn(
            "kept_existing", out,
            "the file on disk was cut off in the middle of an expression, "
            "so it is not a draft worth keeping: with no checks to compare, "
            "the comparison was by SIZE, the worker's rewrite was "
            "shorter, and the broken file was kept for ever. out=%r"
            % (out,))


class TestTheOldCasesStillHold(unittest.TestCase):
    """A change that widens a feature must also prove the old case works."""

    def test_a_whole_file_may_not_be_written_again_in_the_same_turn(self) -> None:
        """THE OLD CASE. A worker writes its deliverable ONCE."""
        harness = _Harness(self, WHOLE)
        harness.write(SHORTER_WHOLE)
        out = harness.write(SHORTER_WHOLE)
        self.assertIn(
            "already_written", out,
            "a worker that rewrites a file that is already fine spends the "
            "customer's money on a full document generation per rewrite: "
            "on the live run a model called write_file SIX times with six "
            "drafts of a file that was already fine. out=%r" % (out,))

    def test_a_whole_file_is_still_kept_over_a_shorter_rewrite(self) -> None:
        """THE OLD CASE. Keep-the-best still protects a good draft."""
        harness = _Harness(self, WHOLE, role="NotARole")
        out = harness.write(SHORTER_WHOLE)
        self.assertIn(
            "kept_existing", out,
            "the keep-the-best rule still protects a draft that is whole: "
            "a shorter rewrite of a good file must not replace it. "
            "out=%r" % (out,))

    def test_a_longer_rewrite_of_a_whole_file_still_lands(self) -> None:
        """THE OLD CASE. A better draft is accepted."""
        harness = _Harness(self, WHOLE, role="NotARole")
        out = harness.write(WHOLE + "// and a comment\n")
        self.assertNotIn("kept_existing", out)
        self.assertIn("// and a comment",
                      harness.path.read_text(encoding="utf-8"))


class TestTheRefusalRuleMoves(unittest.TestCase):
    """Rule 4. The debt the v2.2.328 rule produced is history.

    THE LIVE CHAIN, on the deployed v2.2.328 build, 2026-11-22:

    * ``tests/e2e/flows.spec.ts`` was on disk cut off in the middle of an
      expression (35,672 bytes, eight unclosed brackets);
    * the Programmer wrote it again, and the keep-the-best rule REFUSED
      the rewrite ("the candidate was worse -- it was shorter than the
      draft already on disk"), because with no deterministic checks the
      only signal is SIZE and a truncated file is a BIG file;
    * so the bytes on disk did not change, and the hand-over was refused
      because the content hash was UNCHANGED;
    * that refusal was counted, the cap was spent, and the file was marked
      exhausted -- so it stopped being OWED, and the job could never come
      back to it.

    A rule about DRAFTS kept a file that does not parse, and the file's
    unchanged hash was then read as the worker having done nothing. That
    is the kernel's failure, not the worker's, so the debt it produced is
    history under the rule that fixes it -- exactly as the v2.2.325 debt
    became history in v2.2.328.

    The cap is NOT lost: it re-arms under the CURRENT rule, so a hand-over
    that is genuinely refused still ends the file's rework in a state.
    """

    def test_the_rule_is_not_the_one_that_produced_the_debt(self) -> None:
        """THE LIVE CASE. The v2.2.328 debt must not be read as debt."""
        rule = getattr(job_paths, "REVISION_REFUSAL_RULE", None)
        self.assertIsNotNone(rule, "there is no rule to read the debt under")
        self.assertNotEqual(
            str(rule), "v2.2.328",
            "the rule that produced the debt is still the CURRENT rule: the "
            "refusals it made were caused by the keep-the-best rule and the "
            "duplicate-write rule that v2.2.329 removes, so the file would "
            "stay exhausted and never be worked on again")

    def test_a_mark_under_the_old_rule_is_history(self) -> None:
        """THE LIVE CASE. The exhausted mark does not hold the file."""
        reader = getattr(job_paths, "piece_is_exhausted", None)
        self.assertIsNotNone(reader, "there is no reader for the cap")
        self.assertFalse(
            reader({"notes": [{"kind": "revision_exhausted",
                                "rule": "v2.2.328"}]}),
            "the mark was made by a rule that kept a file that does not "
            "parse, and then read the file's UNCHANGED HASH as the worker "
            "having done nothing: the file must be worked on again")

    def test_a_refusal_under_the_old_rule_is_history(self) -> None:
        """THE LIVE CASE. The refusal does not count against the worker."""
        count = _refusal_count_for_rule("v2.2.328")
        self.assertEqual(
            count, 0,
            "a refusal made under a superseded rule is history, not debt: a "
            "refusal counts what the worker did not do, and what the worker "
            "does depends on what the kernel told it to do")

    def test_a_mark_under_the_current_rule_is_still_the_cap(self) -> None:
        """THE OLD CASE. The cap still ends the file's rework."""
        rule = getattr(job_paths, "REVISION_REFUSAL_RULE", None)
        self.assertIsNotNone(rule, "there is no rule to read the mark under")
        reader = getattr(job_paths, "piece_is_exhausted", None)
        self.assertIsNotNone(reader, "there is no reader for the cap")
        self.assertTrue(
            reader({"notes": [{"kind": "revision_exhausted",
                                "rule": str(rule)}]}),
            "the cap must still end the file's rework: the job ends with the "
            "file named instead of looping")

    def test_a_refusal_under_the_current_rule_still_counts(self) -> None:
        """THE OLD CASE. A real refusal still counts."""
        count = _refusal_count_for_rule(
            str(getattr(job_paths, "REVISION_REFUSAL_RULE", "")))
        self.assertEqual(
            count, 1,
            "a refusal made under the CURRENT rule is debt: the cap is "
            "re-armed on the new rule, not lost")


def _refusal_count_for_rule(rule: str) -> int:
    """Count the refusals a piece carries under ONE rule.

    The harness is the live shape: a piece that owns the file, with the
    refusals recorded the way the kernel records them.
    """
    tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    try:
        root = Path(tmp.name)
        store = TaskStore(root / "tasks.json")
        task = Task.new("job", spec={}, created_by="test")
        store.save(task)
        piece = Subtask.new(
            parent_id=task.id, assigned_to="Programmer",
            title="write %s" % NAME,
            spec={"output_path": "jobs/%s/%s" % (task.id, NAME)})
        piece.notes = [{"kind": "revision_handoff_refused", "at": 1000.0,
                        "by": "Programmer", "rule": rule}]
        store.save_subtask(piece)
        return int(tools_mod.job_file_refusal_count(
            store, task.id, piece, NAME))
    finally:
        tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
