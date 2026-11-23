"""THE KERNEL MUST NOT CONTRADICT ITS OWN INSTRUCTION (v2.2.330).

Found LIVE, in the customer's own job (company ``b0882d0f5ac3``, job
``44c4247c-b201-4c5f-aa68-6a773cb85135``), measured on the deployed
v2.2.329 build on 2026-11-22.

WHAT HAPPENED
-------------

v2.2.329 put the job back on its feet: the exhausted list was empty, the
one broken file was owed again, and the package verified. Then the job
re-planned, and the re-plan produced TWENTY-ONE pieces -- every one of
them a Programmer, every one of them re-working a file that was already
whole. All twenty-one were stuck on the same thing.

**1. The kernel tells the worker to READ THE FILE, and then refuses the
read.** The note the worker gets when the file on disk has moved since
the reviewer's notes were written says:

    THE FILE ON DISK IS NOT THE VERSION THESE NOTES WERE WRITTEN ABOUT
    -- it has been rewritten since the reviewer wrote them, so some of
    the points below may already be fixed. Read the file FIRST.

And then:

    piece file not written: refusing read_file for Programmer (piece
        a324482c) -- the file is jobs/.../README.md and a read cannot
        produce it

The worker read the file it was told to read, was refused, tried a
script, was refused, and the turn ended with the file unchanged. The
hand-over was then refused for an UNCHANGED content hash, the refusal
cap was spent, and the piece failed. Twenty-one times.

A read cannot PRODUCE the deliverable. It can HELP with it -- and the
one read that helps most is the read of the file the piece owes. The
kernel must not refuse the read it just asked for.

**2. A BINARY FILE IS NOT SCANNED FOR TEMPLATE SLOTS.** The slot rule
looks for a bracketed FIELD NAME -- "[EMAIL]", "[FOUNDER ONE NAME]" --
that a template leaves behind. A PNG has no fields, but its bytes, read
as text, are full of bracketed runs of capitals by accident:

    deterministic check failed: frontend/public/icons/icon-192.png:
        contains unfilled template slot(s): [WR]
    deterministic check failed:
        frontend/public/icons/icon-maskable-512.png: contains unfilled
        template slot(s): [W:޾ŎbtdA֓S* 5`Q4>Ձw3o?1r٣]

Those were the customer's own PWA icons -- REAL 512x512 PNGs -- and the
check failed them for ever, so the pieces could never pass.

**3. A VERDICT THAT SAYS THE REQUEST CARRIED NO FILE IS NOT A
VERDICT.** v2.2.328 refused the blindness in one wording. The live job
used three more:

    FAIL -- there is no file to certify, and the summary describes a
        different product than this repo.
    (1) NO FILE IN THE REQUEST. The handover carries a design summary
        and says the file content "follows in the next message"; it did
        not arrive.
    Blocked on file persistence, not on content. ... this worker's
        toolset exposes only send_message/update_task/qc_verdict - no
        write_file - so the file is not on disk.

THE RULE
--------

1. **A worker may read the file its own piece owes.** The look budget
   still holds for every OTHER file, and the own-file read has its own
   small cap.
2. **A binary file is not scanned for template slots.**
3. **A verdict that says the reviewer was shown nothing is refused**, in
   every wording the reviewer used.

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

from agentkernel import drafts  # noqa: E402
from agentkernel import paths as job_paths  # noqa: E402
from agentkernel import verdicts  # noqa: E402
from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.model_client import ToolCall  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

#: The cap on the reads of the file the piece OWNS. Hardcoded on purpose:
#: importing a constant that does not exist on the old tree would fail on
#: an import, and this test must fail on an ASSERTION.
OWN_READ_CAP = 2


class _NeverModel:
    async def complete(self, *a, **k):  # noqa: ANN001, ANN201
        raise AssertionError("the model must not be called")


class _Harness(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp.name
        self.addCleanup(self._restore_env)
        self.cid = "c-v2330"
        root = Path(self._tmp.name) / "companies" / "companies" / self.cid
        (root / "workspace" / "jobs").mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(root / "tasks.json")
        self.task = Task.new(
            "LumiGreet",
            spec={"deliverable_spec": {"required_files": [
                "backend/src/server.ts"], "entry": "backend/src/server.ts"}},
            created_by="OWNER")
        self.store.save(self.task)
        self.bus = MessageBus(Path(self._tmp.name) / "messages.jsonl")
        cfg = AgentConfig(role="Programmer", company_id=self.cid,
                          system_prompt="", inbox=self.bus.subscribe("Programmer"),
                          preferred_model="mock", max_iterations=2)
        self.agent = Agent(config=cfg, bus=self.bus, tasks=self.store,
                           meter=None, model_client=_NeverModel())
        self.agent.current_task_id = self.task.id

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

    def _revision(self, name: str = "backend/src/server.ts") -> Subtask:
        """A REVISION piece: the file is on disk and this piece replaces it.

        That is the live shape: the worker was handed the reviewer's
        notes, the file on disk is the version the reviewer rejected, and
        the file has not moved since the turn started.

        The piece carries ``revision_of`` -- that is what makes it a
        REVISION, and a revision is told to write the file (v2.2.256).

        v2.2.334 narrows that: the bytes must change only when there is
        something to ANSWER, and the reviewer's notes have to name THIS
        file -- the same reader the brief uses. So the fixture carries a
        REAL rejection of its own file, and the rule it tests is the rule
        that must still hold.
        """
        piece = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="redo %s" % name,
            spec={"output_path": "jobs/%s/%s" % (self.task.id, name),
                  "revision_of": "the-piece-before-this-one",
                  "qc_feedback": "FAIL -- %s does not serve the API." % name})
        piece.state = SubtaskState.RUNNING
        self.store.save_subtask(piece)
        self.agent.current_subtask_id = piece.id
        self._write(name, "export const server = 1;\n")
        (self.agent._piece_file_rel, self.agent._piece_file_abs,
         self.agent._piece_file_start) = self.agent._piece_file_snapshot()
        self.agent._piece_file_piece = self.agent._piece_file_piece_of(
            self.agent._piece_file_rel)
        return piece

    def _write(self, name: str, body: str) -> Path:
        job = job_paths.job_dir(self.cid, self.task.id)
        path = job / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        return path

    def _read(self, path: str) -> ToolCall:
        return ToolCall(name="read_file", arguments={"path": path})

    def _script(self, code: str = "print(1)") -> ToolCall:
        return ToolCall(name="run_python", arguments={"code": code})

    def _own_rel(self) -> str:
        return str(self.agent._piece_file_rel or "")

    def _nagged(self) -> None:
        """The kernel has said 'your file is not there' (the nag fired)."""
        note, _moved = asyncio.run(self.agent._piece_file_status())
        self.assertTrue(note, "the note did not fire")


class TestTheWorkerMayReadItsOwnFile(_Harness):
    """Rule 1. The kernel asks for the read, so the kernel allows it."""

    def test_a_worker_may_read_the_file_its_own_piece_owes(self) -> None:
        """THE LIVE CASE. The kernel said 'Read the file FIRST'."""
        self._revision()
        self._nagged()
        # The look budget is spent: this is the read that the budget
        # would have refused.
        self.agent._piece_file_reads = 99
        out = asyncio.run(self.agent._piece_file_explore_refusal(
            self._read(self._own_rel())))
        self.assertIsNone(
            out,
            "the worker was refused the read of the file its own piece "
            "owes: the kernel's own note says 'Read the file FIRST', and "
            "then it refuses the read. The worker read the file, was "
            "refused, tried a script, was refused, and the turn ended "
            "with the file unchanged -- twenty-one times on the live "
            "job. out=%r" % (out,))

    def test_the_read_of_another_file_is_still_refused(self) -> None:
        """THE OLD CASE. The look budget still holds for the PROJECT."""
        self._revision()
        self._nagged()
        self.agent._piece_file_reads = 99
        out = asyncio.run(self.agent._piece_file_explore_refusal(
            self._read("jobs/%s/backend/src/other.ts" % self.task.id)))
        self.assertIsNotNone(
            out,
            "the look budget was dropped: on the live run the Programmer "
            "called read_file 65 times, run_python 21 times and write_file "
            "4 times, and every piece it owned was still empty. out=%r"
            % (out,))

    def test_the_read_of_its_own_file_is_capped(self) -> None:
        """A worker cannot spend the turn reading its own file either."""
        self._revision()
        self._nagged()
        self.agent._piece_file_reads = 99
        for _ in range(OWN_READ_CAP):
            out = asyncio.run(self.agent._piece_file_explore_refusal(
                self._read(self._own_rel())))
            self.assertIsNone(out, "the own-file read was refused early")
        out = asyncio.run(self.agent._piece_file_explore_refusal(
            self._read(self._own_rel())))
        self.assertIsNotNone(
            out,
            "the own-file read is not capped: a worker that reads its own "
            "file for ever is exploring instead of writing, which is the "
            "hole v2.2.247 closed. out=%r" % (out,))

    def test_the_own_file_of_a_BINARY_deliverable_is_still_refused(self) -> None:
        """THE OLD CASE. A PNG's bytes teach the worker nothing.

        ``write_file`` writes UTF-8 text, so a PNG cannot be re-emitted
        from what was read -- it has to be produced by a SCRIPT (v2.2.318),
        and the refusal names that script. Allowing the own-file read here
        would take that away.
        """
        self._revision("frontend/public/icons/icon-512.png")
        self._nagged()
        self.agent._piece_file_reads = 99
        out = asyncio.run(self.agent._piece_file_explore_refusal(
            self._read(self._own_rel())))
        self.assertIsNotNone(
            out,
            "the own-file read of a BINARY deliverable was allowed: the "
            "worker cannot re-emit a PNG from what it read, and the "
            "refusal is what names the tool that can produce the file. "
            "out=%r" % (out,))
        self.assertIn(
            "run_python", str(out.get("note") or ""),
            "the refusal does not name the tool that can produce a PNG: "
            "%r" % (out.get("note"),))


class TestABinaryFileIsNotProse(_Harness):
    """Rule 2. A PNG has no fields."""

    def test_a_png_is_not_scanned_for_template_slots(self) -> None:
        """THE LIVE CASE. The customer's own icon was failed for ever."""
        png = "jobs/%s/frontend/public/icons/icon-192.png" % self.task.id
        # The bytes of a real PNG, read as text: bracketed runs of
        # capitals that are not fields.
        raw = "\x89PNG\r\n\x1a\n[WR]\x00\x00[WR] btdA\x9dS* 5`Q4>"
        failures = drafts.check_text(raw, {}, path=png)
        self.assertEqual(
            failures, [],
            "a binary file was scanned for template slots: the icon was a "
            "REAL 512x512 PNG and the check failed it for ever, so the "
            "piece could never pass and the job could never ship the "
            "icons the customer named. failures=%r" % (failures,))

    def test_a_text_file_is_still_scanned_for_template_slots(self) -> None:
        """THE OLD CASE. The slot rule still catches a real template."""
        md = "jobs/%s/README.md" % self.task.id
        failures = drafts.check_text(
            "Contact us at [EMAIL] before Friday.\n", {}, path=md)
        self.assertTrue(
            failures,
            "the slot rule stopped working: a document that ships with "
            "[EMAIL] unfilled is a template, and the customer receives the "
            "template. failures=%r" % (failures,))

    def test_the_binary_list_is_one_list(self) -> None:
        """THE OLD CASE, and the rule: ONE list for 'which files are binary'.

        The agent module (which refuses to send a worker to a tool that
        cannot produce the bytes) and the content-check module (which
        must not read a PNG as prose) both need to know which files are
        binary. Two lists is how a second definition quietly replaces the
        first.
        """
        from agentkernel import agent as agent_mod
        shared = getattr(drafts, "BINARY_FILE_SUFFIXES", None)
        self.assertIsNotNone(
            shared,
            "there is no shared list of the binary suffixes: the agent "
            "module and the content-check module each need to know which "
            "files are binary, and two lists is how a second definition "
            "quietly replaces the first")
        self.assertIs(
            agent_mod.BINARY_FILE_SUFFIXES, shared,
            "the agent module has its OWN copy of the binary suffixes")
        self.assertTrue(agent_mod._is_a_binary_file("a/b/icon-512.png"))
        self.assertTrue(agent_mod._is_a_binary_file("icon.WEBP"))
        self.assertFalse(agent_mod._is_a_binary_file("README.md"))
        self.assertFalse(agent_mod._is_a_binary_file("compose.yaml"))


class TestAVerdictThatSawNothingIsNotAVerdict(_Harness):
    """Rule 3. The reviewer's own words about its own sight."""

    def test_no_file_to_certify_is_refused(self) -> None:
        """THE LIVE CASE. The request carried a summary, not the file."""
        notes = ("FAIL -- there is no file to certify, and the summary "
                 "describes a different product than this repo.")
        self.assertTrue(
            verdicts.fail_names_no_defect(notes),
            "a verdict that says there was NO FILE TO CERTIFY is a report "
            "that the review did not happen, not a finding about the "
            "deliverable: it must be refused so the reviewer is asked "
            "again with the file attached.")

    def test_no_file_in_the_request_is_refused(self) -> None:
        """THE LIVE CASE. The file 'follows in the next message'."""
        notes = ("(1) NO FILE IN THE REQUEST. The handover carries a "
                 "design summary and says the file content 'follows in "
                 "the next message'; it did not arrive. The full text of "
                 "the file must be pasted inline in the review request, "
                 "in full, unelided. A summary cannot be certified.")
        self.assertTrue(
            verdicts.fail_names_no_defect(notes),
            "a verdict that says the request carried NO FILE is not a "
            "finding about the deliverable: it must be refused.")

    def test_a_reviewer_that_complains_it_cannot_write_is_refused(self) -> None:
        """THE LIVE CASE. The reviewer confused its own lane."""
        notes = ("Blocked on file persistence, not on content. The "
                 "Dockerfile was delivered in full to the QC, but this "
                 "worker's toolset exposes only send_message/update_task/"
                 "qc_verdict - no write_file - so the file is not on disk.")
        self.assertTrue(
            verdicts.fail_names_no_defect(notes),
            "a reviewer complaining that IT cannot write is naming its own "
            "trouble: it was asked to JUDGE, and the complaint is not a "
            "defect the worker can fix.")

    def test_a_real_finding_still_names_a_defect(self) -> None:
        """THE OLD CASE. A real finding must still reach the worker."""
        notes = ("DEFECT: the manifest names /icons/icon-512.png, but no "
                 "file is there, so the PWA has no 512 'any' icon and "
                 "Chrome's install prompt loses it.")
        self.assertFalse(
            verdicts.fail_names_no_defect(notes),
            "a real finding must not be refused: the worker has to be "
            "able to fix it.")


class TestTheRefusalRuleMoves(unittest.TestCase):
    """Rule 4. The debt the v2.2.329 rule produced is history.

    The job re-planned and the re-plan produced TWENTY-ONE pieces, all
    Programmer, all re-working a file that was already whole. Three of
    them spent their cap -- and every one of the three spent it on a
    refusal the KERNEL caused:

    * the worker's read of the file it was told to read was refused;
    * the customer's REAL 512x512 PNG was failed for "unfilled template
      slot(s): [WR]" -- the PNG's own bytes;
    * the review request carried no file, and the reviewer said so.

    All three causes are fixed in v2.2.330, so the debt they produced is
    history under v2.2.330 -- and the files are worked on again. The cap
    is NOT lost: it re-arms under the current rule, so a hand-over that
    is genuinely refused still ends the file's rework in a state.
    """

    def test_the_rule_is_not_the_one_that_produced_the_debt(self) -> None:
        """THE LIVE CASE. The v2.2.329 debt must not be read as debt."""
        rule = getattr(job_paths, "REVISION_REFUSAL_RULE", None)
        self.assertIsNotNone(rule, "there is no rule to read the debt under")
        self.assertNotEqual(
            str(rule), "v2.2.329",
            "the rule that produced the debt is still the CURRENT rule: "
            "the refusals it made were caused by the read refusal, the "
            "template-slot check and the missing file -- all fixed by "
            "v2.2.330 -- so those files would stay exhausted and never be "
            "worked on again")

    def test_a_mark_under_the_old_rule_is_history(self) -> None:
        """THE LIVE CASE. The exhausted mark does not hold the file."""
        reader = getattr(job_paths, "piece_is_exhausted", None)
        self.assertIsNotNone(reader, "there is no reader for the cap")
        self.assertFalse(
            reader({"notes": [{"kind": "revision_exhausted",
                                "rule": "v2.2.329"}]}),
            "the mark was made by a rule that refused the worker's read of "
            "the file the kernel told it to read: the file must be worked "
            "on again")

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


if __name__ == "__main__":
    unittest.main()
