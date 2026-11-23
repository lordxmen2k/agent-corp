"""A REVISION WITH NOTHING TO ANSWER IS NOT OWED A REWORK.

v2.2.335. Live proof -- the customer's LumiGreet job
(``44c4247c-b201-4c5f-aa68-6a773cb85135``), measured on the deployed
v2.2.334 build, 2026-11-23.

The v2.2.334 rule gave the BRIEF four states: the file is not on disk,
the file is INCOMPLETE, the file is whole and something is wrong with it,
the file is whole and nothing is wrong with it. The NOTE it builds says
the truth. But the HAND-OVER GATE was a THIRD reader, and it still held
the old rule: it refused the hand-over of ANY revision whose worker wrote
nothing this turn, and of ANY revision whose file was still the rejected
bytes -- even when the reviewer had named no defect at all.

FIVE pieces were exhausted by that gate -- README.md, the maskable icon,
the Caddyfile, compose.production.yaml and the Dockerfile -- and NOT ONE
of them carried a reviewer's note. The company log said, for the
Dockerfile::

    hand-off on disk REFUSED for 44c4247c: the piece e0560f67 is a
    revision and the worker wrote nothing this turn, so the file at
    .../Dockerfile is the old one.

The worker was asked to change bytes for a defect nobody had named. It
could not do that, so the piece failed, so the file was planned again --
and the job reached 1,314 pieces for one deliverable.

The rule: a revision is OWED a rework only when the reviewer named a
defect FOR ITS OWN FILE. When there is nothing to answer, nothing may
refuse the hand-over: the file on disk is the deliverable and the
reviewer is the one who decides whether it is good.

ONE reader answers it -- ``paths.piece_has_work_to_answer`` -- and the
brief, the auto hand-over gate and the message hand-over gate all ask it.

These tests fail on the old tree on ASSERTIONS: the reader is checked
for FIRST, so a missing function proves "the function is missing", not
"the rule is wrong".
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from agentkernel.agent import Agent, AgentConfig
from agentkernel import paths as job_paths
from agentkernel.task import Subtask, SubtaskState, Task, TaskState
from agentkernel.task_store import TaskStore


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class _Harness(unittest.TestCase):
    """One job, one file, one rejected piece and one revision over it."""

    CID = "co-test"
    JOB = "job-1"
    NAME = "kestrel-scope-proposal.md"
    REL = "jobs/%s/%s" % (JOB, NAME)

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.base = self.root / "companies" / self.CID
        self.job_dir = self.base / "workspace" / "jobs" / self.JOB
        self.job_dir.mkdir(parents=True, exist_ok=True)
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        self.store = TaskStore(self.base / "tasks.json")
        self.task = Task(
            id=self.JOB,
            title="Kestrel scope proposal",
            spec={"output_path": self.REL,
                  "brief": "write the scope proposal"},
            state=TaskState.IN_PROGRESS,
            created_at=0.0,
            updated_at=0.0,
            created_by="OWNER",
        )
        self.store.save(self.task)

    def tearDown(self) -> None:
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

    # -- the fixture ------------------------------------------------------

    def _write_file(self, text: str) -> None:
        _write(self.job_dir / self.NAME, text)

    def _agent(self) -> Agent:
        from agentkernel.bus import MessageBus
        bus = MessageBus(self.root / "messages.jsonl")
        bus._company_id = self.CID
        bus.set_task_store(self.store)
        bus.set_task_lookup(self.store.get)
        cfg = AgentConfig(
            role="Writer",
            company_id=self.CID,
            system_prompt="",
            inbox=asyncio.Queue(),
            preferred_model="test-model",
        )
        ag = Agent(config=cfg, bus=bus, tasks=self.store,
                   meter=None, model_client=_NeverModel())
        ag.current_task_id = self.JOB
        return ag

    def _revision(self, feedback: str | None = None,
                  on_disk: str = "REJECTED",
                  judged: bool = True,
                  ancestor_notes: str | None = None,
                  worker_wrote_nothing: bool = True) -> Subtask:
        """A revision piece over a file that is ALREADY on disk.

        ``feedback`` is the reviewer's verdict on the piece: ``None`` means
        the reviewer named NO defect, and a string means it named one.

        ``on_disk`` is what the file on disk holds: ``"REJECTED"`` makes it
        byte-for-byte the version the QC refused, and anything else makes
        it different bytes.

        ``ancestor_notes`` puts the reviewer's verdict on the piece the
        reviewer RULED ON -- which is where a rejection really lives, and
        where the live job keeps it.

        ``worker_wrote_nothing`` says the worker did not touch the file
        this turn -- which is what the live failure was.
        """
        if on_disk == "REJECTED":
            body = "Short draft. " * 30
        else:
            body = "A different version. " * 30
        self._write_file(body)

        old = Subtask.new(parent_id=self.JOB, assigned_to="Writer",
                          title="Kestrel scope proposal",
                          spec={"output_path": self.REL})
        old.state = SubtaskState.FAILED
        old.deliverable_path = self.REL
        if judged:
            from agentkernel.tools import _deliverable_fingerprint
            digest = _deliverable_fingerprint(
                self.CID, self.JOB, self.REL, old.spec)
            old.qc_content_hash = digest
        if ancestor_notes:
            old.last_verdict = "fail"
            old.last_notes = ancestor_notes
        self.store.save_subtask(old)

        spec: dict = {"output_path": self.REL, "revision_of": old.id}
        if feedback:
            spec["qc_feedback"] = feedback
        piece = Subtask.new(parent_id=self.JOB, assigned_to="Writer",
                            title="Kestrel scope proposal (revision)",
                            spec=spec, final=True)
        piece.state = SubtaskState.RUNNING
        if worker_wrote_nothing:
            # The file's mtime is OLDER than the piece, so the kernel
            # knows the worker did not write it this turn.
            piece.created_at = time.time() + 30.0
        self.store.save_subtask(piece)
        return piece

    def _hand_off(self, ag: Agent) -> tuple[bool, list]:
        """Run the AUTO hand-over gate and say what it did."""
        sent: list = []

        async def _fake_execute(tool_call, event=None):
            sent.append(tool_call)
            return {}

        ag._execute_tool = _fake_execute  # type: ignore[assignment]
        with patch.object(ag, "_publish_to_self",
                          new=AsyncMock(return_value=None)):
            handed = asyncio.run(ag._hand_off_code_deliverable(None))
        return handed, sent

    # -- the reader -------------------------------------------------------

    def _has_work(self, piece: Subtask, name: str | None = None):
        """The ONE reader, asked through a safe lookup.

        On the old tree the reader does not exist, so the lookup returns
        ``None`` and the assertion below fires -- an AssertionError, never
        an AttributeError.
        """
        reader = getattr(job_paths, "piece_has_work_to_answer", None)
        self.assertIsNotNone(
            reader,
            "there is no reader of what a piece has to answer")
        return bool(reader(piece, self.store, self.JOB,
                           self.NAME if name is None else name))


class TestTheReader(_Harness):
    """ONE READER ANSWERS: IS THERE SOMETHING TO ANSWER?"""

    def test_the_reader_exists(self) -> None:
        """THE FIX. The reader is in ``paths``."""
        self.assertTrue(
            hasattr(job_paths, "piece_has_work_to_answer"),
            "there is no reader of what a piece has to answer")

    def test_a_revision_with_a_defect_in_its_own_file_HAS_work(self) -> None:
        """THE OLD CASE. A real rejection of this file is work to do."""
        piece = self._revision(
            feedback="LENGTH: ~200 words, below the 320-word floor.")
        self.assertTrue(
            self._has_work(piece),
            "a revision whose reviewer named a defect in its own file "
            "must be owed a rework")

    def test_a_revision_with_a_defect_in_its_own_file_named_has_work(self) -> None:
        """THE OLD CASE. The notes NAME this file."""
        piece = self._revision(
            feedback="FAIL -- %s does not close the bracket it opens."
                     % self.NAME)
        self.assertTrue(
            self._has_work(piece),
            "a revision whose reviewer named a defect in its own file "
            "must be owed a rework")

    def test_a_revision_with_NO_notes_has_nothing_to_answer(self) -> None:
        """THE FIX. Nobody named a defect, so nothing is owed."""
        piece = self._revision(feedback=None)
        self.assertFalse(
            self._has_work(piece),
            "a revision with no reviewer's note must not be owed a rework")

    def test_a_revision_whose_notes_are_about_ANOTHER_file_has_nothing(self) -> None:
        """THE FIX. This piece owns ONE file, and it is not that one."""
        piece = self._revision(
            feedback="FAIL -- frontend/vite.config.ts DOES NOT EXIST on disk")
        self.assertFalse(
            self._has_work(piece),
            "a rejection of another file must not owe this piece a rework")

    def test_a_plain_piece_has_nothing_to_answer(self) -> None:
        """THE OLD CASE. A first draft is not a revision at all."""
        plain = Subtask.new(parent_id=self.JOB, assigned_to="Writer",
                            title="write it", spec={"output_path": self.REL})
        self.store.save_subtask(plain)
        self.assertFalse(
            self._has_work(plain),
            "a piece that was planned to WRITE the file owes nothing")

    def test_a_rejection_that_lives_on_the_ANCESTOR_is_still_work(self) -> None:
        """THE OLD CASE, measured. The rejection lives where it really lives.

        A revision only NAMES the piece the reviewer ruled on
        (``spec.revision_of``), and the reviewer's verdict and notes are on
        THAT piece. So the reader has to walk the chain -- or it reads a
        real rejection as "nothing to answer", and the hand-over gate hands
        the rejected bytes to the reviewer. That is the defect v2.2.129
        closed, and it must stay closed.
        """
        piece = self._revision(
            feedback=None,
            ancestor_notes="the reviewer rejected %s: the contrast ratios "
                           "are wrong." % self.NAME)
        self.assertTrue(
            self._has_work(piece),
            "a rejection that lives on the piece the reviewer ruled on is "
            "work to answer")

    def test_the_ancestor_rejection_still_refuses_the_hand_over(self) -> None:
        """THE OLD CASE. The gate still refuses the rejected bytes."""
        piece = self._revision(
            feedback=None,
            ancestor_notes="the reviewer rejected %s: the contrast ratios "
                           "are wrong." % self.NAME)
        ag = self._agent()
        ag.current_subtask_id = piece.id
        handed, sent = self._hand_off(ag)
        self.assertFalse(
            handed,
            "the hand-over of a revision with a rejection to answer must "
            "still be refused")
        self.assertEqual(sent, [])

    def test_the_brief_and_the_gate_ask_the_SAME_reader(self) -> None:
        """ONE reader. The brief and the gate cannot disagree."""
        piece = self._revision(feedback=None)
        ag = self._agent()
        ag.current_subtask_id = piece.id
        ag._piece_file_piece = piece
        ag._piece_file_rel = self.REL
        self.assertFalse(
            ag._piece_has_work_to_answer(),
            "the agent's reader and the shared reader must agree")
        piece2 = self._revision(
            feedback="LENGTH: ~200 words, below the 320-word floor.")
        ag._piece_file_piece = piece2
        self.assertTrue(
            ag._piece_has_work_to_answer(),
            "the agent's reader and the shared reader must agree")


class TestTheAutoHandOverGate(_Harness):
    """THE AUTO HAND-OVER GATE MAY NOT REFUSE WHAT IS NOT OWED."""

    def test_a_revision_with_nothing_to_answer_HANDS_OVER(self) -> None:
        """THE FIX. The file on disk is the deliverable.

        This is the live failure: the piece is a revision, the reviewer
        named no defect, and the gate refused the hand-over anyway.
        """
        piece = self._revision(feedback=None)
        ag = self._agent()
        ag.current_subtask_id = piece.id
        handed, sent = self._hand_off(ag)
        self.assertTrue(
            handed,
            "the hand-over of a revision with nothing to answer must not "
            "be refused")
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0].name, "send_message")

    def test_a_revision_with_nothing_to_answer_hands_over_when_the_worker_wrote_nothing(self) -> None:
        """THE FIX, exactly as it happened live.

        The file on disk is NOT the rejected bytes and the worker wrote
        nothing this turn. The old gate refused it with "the worker wrote
        nothing this turn, so the file at ... is the old one" -- for a
        piece with no reviewer's note to answer.
        """
        piece = self._revision(feedback=None, on_disk="different")
        ag = self._agent()
        ag.current_subtask_id = piece.id
        handed, sent = self._hand_off(ag)
        self.assertTrue(
            handed,
            "the hand-over of a revision with nothing to answer must not "
            "be refused, even when the worker wrote nothing")
        self.assertEqual(len(sent), 1)

    def test_a_revision_WITH_something_to_answer_is_still_refused(self) -> None:
        """THE OLD CASE. A real rejection still demands the redo."""
        piece = self._revision(
            feedback="LENGTH: ~200 words, below the 320-word floor.")
        ag = self._agent()
        ag.current_subtask_id = piece.id
        handed, sent = self._hand_off(ag)
        self.assertFalse(
            handed,
            "the hand-over of a revision with a rejection to answer must "
            "still be refused")
        self.assertEqual(
            sent, [],
            "nothing may be handed to the QC when the file is the version "
            "the QC rejected")

    def test_a_first_draft_is_unaffected(self) -> None:
        """THE OLD CASE. A first draft on disk hands over as before."""
        plain = Subtask.new(parent_id=self.JOB, assigned_to="Writer",
                            title="write it",
                            spec={"output_path": self.REL}, final=True)
        plain.state = SubtaskState.RUNNING
        self.store.save_subtask(plain)
        self._write_file("A first draft. " * 30)
        ag = self._agent()
        ag.current_subtask_id = plain.id
        handed, sent = self._hand_off(ag)
        self.assertTrue(handed)
        self.assertEqual(len(sent), 1)


class TestTheMessageHandOverGate(_Harness):
    """THE MESSAGE PATH IS THE SAME GATE."""

    def test_the_message_hand_over_of_a_revision_with_nothing_to_answer_is_NOT_refused(self) -> None:
        """THE FIX. The worker may hand its own piece over."""
        from agentkernel.tools import _refuse_rejected_handoff
        piece = self._revision(feedback=None)
        ctx = _Ctx(self, piece)
        out = asyncio.run(_refuse_rejected_handoff(
            ctx, {"deliverable_path": self.REL}, piece.id))
        self.assertIsNone(
            out,
            "the message hand-over of a revision with nothing to answer "
            "must not be refused: %r" % (out,))

    def test_the_message_hand_over_of_a_revision_WITH_work_is_still_refused(self) -> None:
        """THE OLD CASE. A real rejection still refuses."""
        from agentkernel.tools import _refuse_rejected_handoff
        piece = self._revision(
            feedback="LENGTH: ~200 words, below the 320-word floor.")
        ctx = _Ctx(self, piece)
        out = asyncio.run(_refuse_rejected_handoff(
            ctx, {"deliverable_path": self.REL}, piece.id))
        self.assertIsNotNone(
            out,
            "the message hand-over of a revision with a rejection to "
            "answer must still be refused")
        self.assertTrue(out.get("refused"))


class TestTheRejectedBytesReader(_Harness):
    """THE REJECTED BYTES DO NOT HOLD A GATE THAT HAS NO REASON."""

    def test_the_rejected_bytes_do_not_hold_a_gate_without_a_reason(self) -> None:
        """THE FIX. ``rejected_bytes_on_disk`` is asked by four gates."""
        from agentkernel.tools import rejected_bytes_on_disk
        piece = self._revision(feedback=None)
        out = rejected_bytes_on_disk(self.store, self.CID, self.JOB,
                                     piece, self.REL)
        self.assertEqual(
            out, "",
            "the rejected bytes must not hold a gate when there is "
            "nothing to answer")

    def test_the_rejected_bytes_still_hold_a_gate_with_a_reason(self) -> None:
        """THE OLD CASE. A real rejection still holds the gate."""
        from agentkernel.tools import rejected_bytes_on_disk
        piece = self._revision(
            feedback="LENGTH: ~200 words, below the 320-word floor.")
        out = rejected_bytes_on_disk(self.store, self.CID, self.JOB,
                                     piece, self.REL)
        self.assertTrue(
            out,
            "the rejected bytes must still hold a gate when the reviewer "
            "named a defect in that file")


class TestTheCapReArms(_Harness):
    """THE CAP IS NOT LOST: IT RE-ARMS UNDER THE CURRENT RULE."""

    def test_the_current_rule_is_v2235(self) -> None:
        """THE FIX. The rule moves, because the rule changed."""
        self.assertEqual(
            str(job_paths.REVISION_REFUSAL_RULE), "v2.2.335",
            "the refusal rule must be the current one")

    def test_the_mark_of_the_previous_rule_is_history(self) -> None:
        """THE FIX. A refusal made under the OLD rule is not this debt."""
        piece = self._revision(feedback=None)
        piece.notes = [{"kind": "revision_exhausted", "rule": "v2.2.334",
                        "at": time.time()}]
        self.store.save_subtask(piece)
        self.assertFalse(
            job_paths.piece_is_exhausted(piece),
            "a mark made under the previous rule must be history under the "
            "current one")

    def test_the_mark_of_the_current_rule_is_debt(self) -> None:
        """THE OLD CASE. The cap still holds under the current rule."""
        piece = self._revision(feedback=None)
        piece.notes = [{"kind": "revision_exhausted",
                        "rule": job_paths.REVISION_REFUSAL_RULE,
                        "at": time.time()}]
        self.store.save_subtask(piece)
        self.assertTrue(
            job_paths.piece_is_exhausted(piece),
            "a mark made under the current rule must still be debt")


class _Ctx:
    """The little context the message-path gate reads."""

    def __init__(self, harness: _Harness, piece: Subtask) -> None:
        self.tasks = harness.store
        self.current_task_id = harness.JOB
        self.company_id = harness.CID
        self.current_subtask_id = piece.id
        self.role = "Writer"
        self.turn_provider_refused = False
        self.bus = _Bus()


class _Bus:
    crutch_counters: dict = {}


class _NeverModel:
    """A model client that must never be called by these tests."""

    async def call(self, *a, **kw):  # pragma: no cover - never called
        raise AssertionError("the model must not be called in this test")

    async def image_generate(self, *a, **kw):  # pragma: no cover
        raise AssertionError("no image in this test")


if __name__ == "__main__":
    unittest.main()
