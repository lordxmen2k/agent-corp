"""v2.2.142: a write that is not the deliverable must not land ON it.

The live job that found this (Northgate Freight, task ``d4a748c3``):
the deliverable was a SET of two files -- a migration guide and a
cutover checklist. The roles asked each other for copies and notes,
and the Writer wrote them: ``probe.txt``,
``tmp/probe-writer-d4a748c3.md``, ``notes/scratch-test.md``,
``drafts/cutover-checklist.draft.md``.

Every one of those writes was REDIRECTED onto the pinned deliverable
(v2.2.58: "anything OUTSIDE the set still lands on the pinned path"),
and then REFUSED by the v2.2.103 guard, because the pinned file was on
disk and the set was still incomplete. The refusal named a DIFFERENT
action -- "write the missing deliverable file" -- so the worker wrote
it, wrote a scratch file, was refused again, and the turn ended on
"the same action was refused twice".

**169 refusals in twelve minutes**, and the job escalated to the owner.

Two things were wrong:

  1. the redirect put the worker's content for one file on another
     file's bytes -- with a SET there is no single file for it to land
     on; and
  2. the refusal asked for something other than what the worker was
     asked to do, so the worker could not converge.

And the Copywriter -- the only worker role without ``read_file`` -- was
the role that could not read the deliverable it was asked to produce,
so it asked a colleague to paste the files into a message. The paste
came back cut off mid-sentence.

These tests are about the KERNEL's two answers, not about the model:
the file the worker asked for must never become the deliverable, and
the refusal must name an action the worker can actually take.
"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.model_client import MockModelClient  # noqa: E402
from agentkernel.prompts import ROLE_TOOL_ALLOWLIST  # noqa: E402
from agentkernel.task_store import Subtask, Task, TaskStore  # noqa: E402
from agentkernel.tools import ToolContext, _write_file  # noqa: E402


class _StubState:
    def get(self, *args, **kwargs):
        return None

    def set(self, *args, **kwargs):
        return None


class TestASetDeliverable(unittest.TestCase):
    """A two-file deliverable, mid-flight: one file written, one missing."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("migration pack", spec={}, created_by="OWNER")
        self.store.save(self.task)
        # The pin: the kernel pins the deliverable to the ENTRY of the
        # set (v2.2.64), so the write path is the contract's own word
        # for where the files land. Without it there is no pin, and the
        # out-of-set question never arises.
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Writer",
            title="write the pack", final=True,
            spec={
                "output_path": f"jobs/{self.task.id}/migration-guide.md",
                "deliverable_spec": {
                    "required_files": ["migration-guide.md",
                                       "cutover-checklist.md"],
                    "entry": "migration-guide.md",
                },
            },
        )
        self.store.save_subtask(self.sub)
        self.written: set[str] = set()
        self.attempts: dict[str, int] = {}
        self.rejected: set[str] = set()

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

    # -- helpers -----------------------------------------------------

    def _ctx(self) -> ToolContext:
        return ToolContext(
            role="Writer",
            company_id="c1",
            bus=self.bus,
            tasks=self.store,
            state=_StubState(),
            meter=None,
            current_task_id=self.task.id,
            current_subtask_id=self.sub.id,
            turn_written_paths=self.written,
            turn_draft_attempts=self.attempts,
            turn_draft_rejected=self.rejected,
        )

    def _write(self, path: str, content: str) -> dict:
        # ``_write_file`` is a registered tool, so the coroutine is its
        # ``fn`` (the house convention -- see test_set_completion.py).
        loop = asyncio.new_event_loop()
        try:
            out = loop.run_until_complete(_write_file.fn(
                {"path": path, "content": content}, self._ctx()))
        finally:
            loop.close()
        return out if isinstance(out, dict) else {}

    def _job_dir(self) -> Path:
        return self.root / "companies" / "c1" / "workspace" / "jobs" / self.task.id

    def _write_one_file(self) -> None:
        """The set is half done: the guide is on disk, the checklist is not."""
        out = self._write(f"jobs/{self.task.id}/migration-guide.md",
                          "# Migration guide\n" + "text\n" * 40)
        self.assertNotIn("error", out, f"the first file was refused: {out}")

    @staticmethod
    def _scratch() -> str:
        """A scratch body that PASSES the role card's checks.

        A body that fails them is refused by keep-the-best (v2.2.32),
        so a test that used one would prove nothing about the redirect.
        """
        return "# scratch notes\n" + "scratch line\n" * 40

    # -- the defect --------------------------------------------------

    def test_an_out_of_set_write_is_not_landed_on_the_deliverable(self) -> None:
        """THE regression: a scratch file must not become the guide.

        Before this, the write was redirected onto the pinned
        deliverable, so the customer's file ended up holding the
        worker's scratch content.
        """
        self._write_one_file()
        before = (self._job_dir() / "migration-guide.md").read_text(
            encoding="utf-8")
        out = self._write(f"jobs/{self.task.id}/probe.txt", "scratch\n")
        after = (self._job_dir() / "migration-guide.md").read_text(
            encoding="utf-8")
        self.assertEqual(
            before, after,
            "the scratch write landed on the deliverable",
        )

    def test_an_out_of_set_write_is_refused_while_the_set_is_unfinished(self) -> None:
        """And it is refused, not silently written somewhere else."""
        self._write_one_file()
        out = self._write(f"jobs/{self.task.id}/probe.txt", "scratch\n")
        self.assertIn("error", out,
                      f"the out-of-set write was not refused: {out}")
        self.assertFalse(
            (self._job_dir() / "probe.txt").exists(),
            "the out-of-set file was written even though the set is unfinished",
        )

    def test_the_refusal_names_the_file_the_worker_still_owes(self) -> None:
        """ONE action, and it is an action the worker can take."""
        self._write_one_file()
        out = self._write(f"jobs/{self.task.id}/probe.txt", "scratch\n")
        note = str(out.get("error") or out.get("note") or "")
        self.assertIn(
            f"jobs/{self.task.id}/cutover-checklist.md", note,
            f"the refusal does not name the missing file: {note}",
        )

    def test_the_refusal_says_the_scratch_file_was_not_written(self) -> None:
        """A refusal that does not say what happened reads as a lost write."""
        self._write_one_file()
        out = self._write(f"jobs/{self.task.id}/probe.txt", "scratch\n")
        note = str(out.get("error") or out.get("note") or "")
        self.assertIn("NOT written", note,
                      f"the refusal does not say the file was not written: {note}")

    def test_the_refusal_does_not_claim_a_new_file_is_already_on_disk(self) -> None:
        """Two false claims in one refusal is two lies.

        The note said "X is already on disk" for a file that had never
        been written, because the refused path was added to the
        "already on disk" list whatever it was.
        """
        self._write_one_file()
        out = self._write(f"jobs/{self.task.id}/probe.txt", "scratch\n")
        note = str(out.get("error") or out.get("note") or "")
        self.assertNotIn("probe.txt is already on disk", note,
                         f"the refusal claims a new file is on disk: {note}")

    def test_an_out_of_set_write_does_not_create_the_deliverable(self) -> None:
        """THE corruption: a scratch write must not CREATE the guide.

        Before this, the out-of-set write was redirected onto the
        pinned path, so when the deliverable was not on disk yet the
        scratch CONTENT landed there -- and the missing-file check
        then said the guide was done. The customer would have received
        a migration guide that said "scratch".
        """
        out = self._write(f"jobs/{self.task.id}/probe.txt", self._scratch())
        self.assertIn("error", out,
                      f"the out-of-set write was not refused: {out}")
        self.assertFalse(
            (self._job_dir() / "migration-guide.md").exists(),
            "the scratch write CREATED the deliverable",
        )
        self.assertFalse(
            (self._job_dir() / "probe.txt").exists(),
            "the scratch file was written into the deliverable folder",
        )

    def test_an_out_of_set_write_does_not_overwrite_a_finished_deliverable(self) -> None:
        """And a FINISHED deliverable is not overwritten by a scratch write.

        The set is complete, so the set-incomplete guard does not
        fire -- and the redirect would have put the scratch content on
        top of the guide. A later turn is a new turn (the agent's
        written-path set is reset), so this is a real path.

        The scratch body PASSES the role card's checks on purpose: a
        body that fails them is refused by keep-the-best (v2.2.32) and
        would hide the defect.
        """
        self._write_one_file()
        out = self._write(f"jobs/{self.task.id}/cutover-checklist.md",
                          "# Cutover checklist\n" + "- [ ] item\n" * 6)
        self.assertNotIn("error", out, f"the second file was refused: {out}")
        before = (self._job_dir() / "migration-guide.md").read_text(
            encoding="utf-8")
        # A NEW turn: the agent's written-path set is reset per turn.
        self.written.clear()
        self._write(f"jobs/{self.task.id}/probe.txt", self._scratch())
        after = (self._job_dir() / "migration-guide.md").read_text(
            encoding="utf-8")
        self.assertEqual(
            before, after,
            "the scratch write landed on the finished deliverable",
        )

    def test_the_refusal_names_the_deliverable_it_does_contain(self) -> None:
        """The worker is told what the deliverable IS, not just what is not."""
        self._write_one_file()
        out = self._write(f"jobs/{self.task.id}/probe.txt", "scratch\n")
        note = str(out.get("error") or out.get("note") or "")
        self.assertIn("migration-guide.md", note,
                      f"the refusal does not name the deliverable: {note}")
        self.assertIn("cutover-checklist.md", note,
                      f"the refusal does not name the deliverable: {note}")

    def test_a_declared_file_is_still_written_at_its_own_path(self) -> None:
        """The OLD case must still work: each file of a set is its own."""
        self._write_one_file()
        out = self._write(f"jobs/{self.task.id}/cutover-checklist.md",
                          "# Cutover checklist\n" + "- [ ] item\n" * 6)
        self.assertNotIn("error", out, f"the second file was refused: {out}")
        self.assertTrue((self._job_dir() / "cutover-checklist.md").exists())
        self.assertTrue((self._job_dir() / "migration-guide.md").exists())

    def test_a_single_file_deliverable_still_takes_the_redirect(self) -> None:
        """The v2.2.13 rule: a GUESSED name lands on the pinned file.

        One file, not a set: there the redirect is the whole point --
        the worker wrote "deliverable.md" when the plan said
        "kestrel-scope-proposal.md", and the file the reviewer gets
        must be the file the plan asked for.
        """
        self.sub.spec = {"output_path": f"jobs/{self.task.id}/the-name.md"}
        self.store.save_subtask(self.sub)
        out = self._write(f"jobs/{self.task.id}/deliverable.md", "# The copy\n")
        self.assertNotIn("error", out, f"the write was refused: {out}")
        self.assertTrue(
            (self._job_dir() / "the-name.md").exists(),
            "the guessed name was not landed on the pinned file",
        )


class TestTheCopywriterCanRead(unittest.TestCase):
    """The Copywriter was the only worker that could not read a file."""

    def test_the_copywriter_can_read_a_file(self) -> None:
        self.assertIn(
            "read_file", ROLE_TOOL_ALLOWLIST["Copywriter"],
            "the Copywriter cannot read a file, so it cannot check what "
            "it wrote nor what the brief gave it",
        )

    def test_every_worker_role_can_read_a_file(self) -> None:
        """One worker without it is an oversight; the rest had it."""
        for role in ("Copywriter", "Writer", "Designer", "Engineer",
                     "Researcher", "Marketer", "Integrator", "Programmer",
                     "Report Writer", "Reconciler", "Categorizer"):
            self.assertIn(
                "read_file", ROLE_TOOL_ALLOWLIST.get(role, set()),
                f"{role} cannot read a file",
            )

    def test_the_card_advertises_the_same_tools_the_kernel_grants(self) -> None:
        """The card and the allowlist must not disagree.

        A tool in the card that the kernel refuses is a lie the model
        acts on (v2.2.43), and a tool in the allowlist that the card
        does not mention is a capability nobody uses.
        """
        card = (Path(__file__).resolve().parents[1] / "agentkernel"
                / "role_cards" / "copywriter.yaml").read_text(encoding="utf-8")
        granted = ROLE_TOOL_ALLOWLIST["Copywriter"]
        for tool in granted:
            self.assertIn(
                tool, card,
                f"the Copywriter may call {tool} but its card does not say so",
            )


if __name__ == "__main__":
    unittest.main()
