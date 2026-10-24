"""A REVISION may not hand over the version the QC REJECTED.

v2.2.129. Live proof: the Kestrel scope proposal (task
``cbc59594-f0c8-4693-9426-76d1dd9addb7``, brief
``kestrel-scope-proposal``).

The QC rejected a draft and named four concrete fixes ("LENGTH: the
document is ~200 words, below the 320-word floor and far short of the
500-700 target", plus three more). The QC's feedback DID reach the
revision worker -- the dispatch body carried all 2371 characters of it,
verbatim. The model was not the problem.

What happened instead was a KERNEL path. The revision worker replied in
prose instead of calling ``write_file``, its turn ended, and the
end-of-turn hand-over gate found the deliverable on disk -- the
REJECTED draft, byte for byte (sha256 ``0c9012bd...``, 1368 bytes, 23
lines) -- and handed it to the QC as if it were new work. The QC
correctly said "byte-identical to the draft you already rejected". The
job then shipped it anyway, and the eval scored the brief 0.00.

The gate checked that the file EXISTS. It never checked that the file
CHANGED. "The deliverable is on disk" is not the same claim as "the
deliverable is new".

The rule: a revision's hand-over is refused when the file on disk is
byte-for-byte the version the QC rejected. The test is the CONTENT
HASH, because a verdict is about a piece of content and "did the work
change?" is a question about content.

These tests fail on the old code: the old gate handed the rejected file
to the QC.
"""
from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agentkernel.agent import Agent, AgentConfig
from agentkernel.task import Subtask, SubtaskState, Task, TaskState
from agentkernel.task_store import TaskStore


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class TestTheRevisionMustActuallyChangeSomething(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-test"
        self.base = self.root / "companies" / self.cid
        self.job_id = "job-1"
        self.job_dir = self.base / "workspace" / "jobs" / self.job_id
        self.job_dir.mkdir(parents=True, exist_ok=True)
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        self.store = TaskStore(self.base / "tasks.json")

        # The rejected draft. The QC rejected THIS content.
        self.rejected_text = "Short draft. " * 30
        _write(self.job_dir / "kestrel-scope-proposal.md", self.rejected_text)

        self.task = Task(
            id=self.job_id,
            title="Kestrel scope proposal",
            spec={"output_path": f"jobs/{self.job_id}/kestrel-scope-proposal.md",
                  "brief": "write the scope proposal"},
            state=TaskState.IN_PROGRESS,
            created_at=0.0,
            updated_at=0.0,
            created_by="OWNER",
        )
        self.store.save(self.task)

        # The piece the QC REJECTED.
        self.rejected = Subtask.new(
            parent_id=self.job_id,
            assigned_to="Writer",
            title="Kestrel scope proposal",
            spec={"output_path": f"jobs/{self.job_id}/kestrel-scope-proposal.md"},
            final=True,
        )
        self.rejected.state = SubtaskState.FAILED
        self.rejected.deliverable_path = (
            f"jobs/{self.job_id}/kestrel-scope-proposal.md")
        self.store.save_subtask(self.rejected)

        # The REVISION piece: spec.revision_of names the rejected piece.
        self.revision = Subtask.new(
            parent_id=self.job_id,
            assigned_to="Writer",
            title="Kestrel scope proposal (revision)",
            spec={
                "output_path": f"jobs/{self.job_id}/kestrel-scope-proposal.md",
                "revision_of": self.rejected.id,
                "qc_feedback": "LENGTH: ~200 words, below the 320-word floor.",
            },
            final=True,
        )
        self.revision.state = SubtaskState.RUNNING
        self.store.save_subtask(self.revision)

        # The hash the QC recorded for the content it judged.
        from agentkernel.tools import _deliverable_fingerprint
        self.rejected.qc_content_hash = _deliverable_fingerprint(
            self.cid, self.job_id,
            f"jobs/{self.job_id}/kestrel-scope-proposal.md",
            self.rejected.spec,
        )
        self.store.save_subtask(self.rejected)

    def tearDown(self) -> None:
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

    def _agent(self) -> Agent:
        from agentkernel.bus import MessageBus
        bus = MessageBus(self.root / "messages.jsonl")
        bus._company_id = self.cid
        bus.set_task_store(self.store)
        bus.set_task_lookup(self.store.get)
        cfg = AgentConfig(
            role="Writer",
            company_id=self.cid,
            system_prompt="",
            inbox=asyncio.Queue(),
            preferred_model="test-model",
        )
        ag = Agent(config=cfg, bus=bus, tasks=self.store,
                   meter=None, model_client=_NeverModel())
        ag.current_task_id = self.job_id
        ag.current_subtask_id = self.revision.id
        return ag

    def test_the_qc_hash_is_recorded_for_the_rejected_content(self) -> None:
        """The premise: the QC's verdict names the content it judged."""
        self.assertTrue(self.rejected.qc_content_hash)
        self.assertEqual(self.revision.spec.get("revision_of"),
                         self.rejected.id)

    def test_an_unchanged_revision_is_detected(self) -> None:
        """The file on disk IS the rejected version -> the gate must see it."""
        ag = self._agent()
        path = f"jobs/{self.job_id}/kestrel-scope-proposal.md"
        unchanged = ag._revision_file_is_unchanged(self.revision, path)
        self.assertEqual(
            unchanged, self.rejected.qc_content_hash,
            "the gate must recognise the rejected bytes as unchanged",
        )

    def test_a_rewritten_revision_is_NOT_flagged(self) -> None:
        """After the worker rewrites the file, it is new work -> not flagged."""
        _write(self.job_dir / "kestrel-scope-proposal.md",
               "A much longer revision that actually addresses the QC's "
               "four fixes. " * 40)
        ag = self._agent()
        path = f"jobs/{self.job_id}/kestrel-scope-proposal.md"
        self.assertEqual(
            ag._revision_file_is_unchanged(self.revision, path), "",
            "a rewritten file must NOT be treated as the rejected one",
        )

    def test_a_piece_that_is_not_a_revision_is_never_flagged(self) -> None:
        """Only a REVISION can be 'unchanged'. A first draft is not."""
        ag = self._agent()
        path = f"jobs/{self.job_id}/kestrel-scope-proposal.md"
        self.assertEqual(
            ag._revision_file_is_unchanged(self.rejected, path), "",
            "a non-revision piece has nothing to be unchanged against",
        )

    def test_the_hand_over_is_REFUSED_for_the_unchanged_revision(self) -> None:
        """THE FIX: the gate must not hand the rejected file to the QC.

        This is the assertion that fails on the old code: the old gate
        checked only that the file existed, so it sent the rejected
        bytes to the QC.
        """
        ag = self._agent()
        sent: list = []

        async def _fake_execute(tool_call, event=None):
            sent.append(tool_call)
            return {}

        ag._execute_tool = _fake_execute  # type: ignore[assignment]

        with patch.object(ag, "_publish_to_self",
                          new=_async_noop()) as published:
            handed = asyncio.run(ag._hand_off_code_deliverable(None))

        self.assertFalse(
            handed,
            "the hand-over of an UNCHANGED revision must be refused",
        )
        self.assertEqual(
            sent, [],
            "nothing may be handed to the QC when the file is the "
            "version the QC rejected",
        )
        published.assert_called_once()

    def test_the_hand_over_PROCEEDS_after_the_worker_rewrites(self) -> None:
        """The gate must not block a revision that DID the work."""
        _write(self.job_dir / "kestrel-scope-proposal.md",
               "A much longer revision that actually addresses the QC's "
               "four fixes. " * 40)
        ag = self._agent()
        sent: list = []

        async def _fake_execute(tool_call, event=None):
            sent.append(tool_call)
            return {}

        ag._execute_tool = _fake_execute  # type: ignore[assignment]

        with patch.object(ag, "_publish_to_self", new=_async_noop()):
            handed = asyncio.run(ag._hand_off_code_deliverable(None))

        self.assertTrue(
            handed,
            "a revision that rewrote the file must still hand over",
        )
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0].name, "send_message")

    def test_a_first_draft_is_unaffected(self) -> None:
        """The normal path: a first draft on disk hands over as before."""
        ag = self._agent()
        ag.current_subtask_id = self.rejected.id
        sent: list = []

        async def _fake_execute(tool_call, event=None):
            sent.append(tool_call)
            return {}

        ag._execute_tool = _fake_execute  # type: ignore[assignment]

        with patch.object(ag, "_publish_to_self", new=_async_noop()):
            handed = asyncio.run(ag._hand_off_code_deliverable(None))

        self.assertTrue(handed)
        self.assertEqual(len(sent), 1)


def _async_noop():
    """A patchable async no-op that records that it was called."""
    from unittest.mock import AsyncMock
    return AsyncMock(return_value=None)


class _NeverModel:
    """A model client that must never be called by these tests."""

    async def call(self, *a, **kw):  # pragma: no cover - never called
        raise AssertionError("the model must not be called in this test")

    async def image_generate(self, *a, **kw):  # pragma: no cover
        raise AssertionError("no image in this test")


if __name__ == "__main__":
    unittest.main()
