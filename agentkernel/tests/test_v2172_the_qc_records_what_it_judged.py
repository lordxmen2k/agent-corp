"""THE QC MUST RECORD THE CONTENT IT JUDGED.

v2.2.172. Live proof, on the deployed product.

The Tico Coffee brew calculator job ``020b839b`` (the run's own brief
one, ``ticoshop-roast-calculator``). The Designer's visual spec was
auto-failed by the DETERMINISTIC check at 13:20:18::

    deterministic check failed: contains banned phrase: 'placeholder';
    missing required section: 'dimensions'; missing required section:
    'on-asset text'

and the piece's ``qc_content_hash`` was EMPTY -- while the piece the
MODEL QC passed in the same job carried one::

    f00b585e  qc_content_hash = '2d6b8e33264a03d9fa2a83d51e2f58a1'
    fb05f41d  qc_content_hash = ''                       <-- the hole

The hash is not decoration. It is the answer to "did the worker redo
the work?" -- the reader that asks that question (v2.2.129) compares
the file on disk with the hash the QC recorded. With no hash the
reader had nothing to compare, said "I cannot tell", and let the
hand-over gate hand the REJECTED bytes straight back to the QC.

What happened next, on the live job:

    13:20:18  the visual spec is auto-failed (23972 bytes on disk)
    13:22:52  the revision is dispatched
    13:23:07  the file is handed to the QC -- UNCHANGED, mtime 13:20:18
    13:27:26  the second revision is dispatched
    13:27:37  the SAME bytes are handed to the QC again

The revision never wrote anything, because nobody told it to: the
kernel handed the file over instead of telling the worker that the
file it was about to hand over was the file that was rejected. The
piece then burned every revision it had and the job could not ship.

So the rule is: a check that judges content RECORDS the content it
judged. The deterministic check is a QC too.

These tests fail on the old tree, on ASSERTIONS: the old code wrote
no hash at all, so the guard had nothing to compare and the hand-over
went through.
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


class _State:
    calls: list = []


class TestTheQcRecordsWhatItJudged(unittest.TestCase):
    """The live job, reduced to the smallest shape that still breaks."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-test"
        self.base = self.root / "companies" / self.cid
        self.job_id = "020b839b-1026-4682-bfaf-06a578269937"
        self.job_dir = self.base / "workspace" / "jobs" / self.job_id
        self.job_dir.mkdir(parents=True, exist_ok=True)
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        from agentkernel.bus import MessageBus
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.store = TaskStore(self.base / "tasks.json")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)

        # The job's brief declares a SET (the live one did), and the
        # Designer's visual spec is a NOTE, not a member of the set.
        # This is the shape that makes the fingerprint a set
        # fingerprint: the piece's own spec carries no contract, so the
        # effective spec falls back to the JOB's.
        self.task = Task.new(
            "Tico Coffee brew calculator",
            spec={
                "brief": "Build the Tico Coffee brew calculator.",
                "output_path": f"jobs/{self.job_id}/index.html",
                "deliverable_spec": {
                    "required_files": ["index.html", "styles.css", "app.js"],
                    "entry": "index.html",
                },
            },
            created_by="OWNER",
        )
        self.task.id = self.job_id
        self.store.save(self.task)

        # The Designer's piece, and the file it wrote.
        self.visual = "jobs/%s/_notes/visual-spec.md" % self.job_id
        self.rejected_text = (
            "# Visual spec\n\nA placeholder idea with no dimensions.\n"
        )
        _write(self.job_dir / "_notes" / "visual-spec.md", self.rejected_text)

        self.piece = Subtask.new(
            parent_id=self.job_id,
            assigned_to="Designer",
            title="the visual spec",
            spec={"output_path": self.visual,
                  "brief": "Write the visual spec."},
            final=False,
        )
        self.piece.state = SubtaskState.RUNNING
        self.store.save_subtask(self.piece)

        # The live plan ALSO had a final piece: the Programmer's page.
        # Only the final piece delivers the declared set, so the
        # Designer's note is not asked for index.html, styles.css and
        # app.js. That is what the live job looked like, and it is why
        # the live hand-over was not refused for an incomplete set.
        self.page = Subtask.new(
            parent_id=self.job_id,
            assigned_to="Programmer",
            title="the page",
            spec={"output_path": "jobs/%s/index.html" % self.job_id},
            final=True,
        )
        self.page.state = SubtaskState.BLOCKED
        self.store.save_subtask(self.page)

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

    # -- helpers ---------------------------------------------------------

    def _ctx(self, role: str = "Designer",
             subtask_id: str | None = None):
        from agentkernel.tools import ToolContext
        return ToolContext(
            role=role, company_id=self.cid, bus=self.bus,
            tasks=self.store, state=_State(), meter=None,
            current_task_id=self.job_id,
            current_subtask_id=subtask_id or self.piece.id,
        )

    def _hand_off(self):
        """The worker hands the file to the QC, as the live worker did."""
        from agentkernel.tools import _send_message
        ctx = self._ctx()
        return asyncio.run(_send_message.fn(
            {
                "to": "QC",
                "kind": "request",
                "body": {
                    "subtask_id": self.piece.id,
                    "deliverable_path": self.visual,
                    "summary": "the visual spec",
                },
            },
            ctx,
        ))

    def _revision(self) -> Subtask:
        """The REVISION piece: spec.revision_of names the rejected one."""
        revision = Subtask.new(
            parent_id=self.job_id,
            assigned_to="Designer",
            title="the visual spec (revision)",
            spec={
                "output_path": self.visual,
                "revision_of": self.piece.id,
                "qc_feedback": "contains banned phrase: 'placeholder'",
            },
            final=False,
        )
        revision.state = SubtaskState.RUNNING
        self.store.save_subtask(revision)
        return revision

    def _agent(self, revision: Subtask) -> Agent:
        cfg = AgentConfig(
            role="Designer",
            company_id=self.cid,
            system_prompt="",
            inbox=asyncio.Queue(),
            preferred_model="test-model",
        )
        ag = Agent(config=cfg, bus=self.bus, tasks=self.store,
                   meter=None, model_client=_NeverModel())
        ag.current_task_id = self.job_id
        ag.current_subtask_id = revision.id
        return ag

    # -- the checks ------------------------------------------------------

    def test_the_deterministic_check_still_auto_fails_the_piece(self):
        """The old case must keep working: the check still fails it."""
        result = self._hand_off()
        self.assertTrue(result.get("auto_failed"),
                        "the deterministic check did not auto-fail the piece: %s"
                        % result)
        self.assertIn("placeholder", " ".join(result.get("failures") or []))
        self.assertEqual(self.store.get_subtask(self.piece.id).state,
                         SubtaskState.FAILED)

    def test_the_deterministic_check_RECORDS_the_content_it_judged(self):
        """THE FIX: the auto-fail writes the hash of what it judged.

        This is the assertion that fails on the old tree: the old
        auto-fail wrote no hash, so the reader had nothing to compare.
        """
        self._hand_off()
        failed = self.store.get_subtask(self.piece.id)
        self.assertTrue(
            getattr(failed, "qc_content_hash", ""),
            "the deterministic check judged the content and recorded NO "
            "fingerprint of it: the reader cannot tell whether the worker "
            "redid the work",
        )

    def test_the_recorded_hash_is_the_hash_of_the_judged_file(self):
        """The hash names the CONTENT, not the piece."""
        self._hand_off()
        failed = self.store.get_subtask(self.piece.id)
        from agentkernel.tools import (_deliverable_fingerprint,
                                       effective_deliverable_spec)
        expected = _deliverable_fingerprint(
            self.cid, self.job_id, self.visual,
            effective_deliverable_spec(
                self.cid, self.job_id, self.piece.spec, self.store),
        )
        self.assertEqual(
            failed.qc_content_hash, expected,
            "the recorded fingerprint is not the fingerprint of the file the "
            "check judged, so the reader would compare two different things",
        )

    # -- the consequence -------------------------------------------------

    def test_the_guard_sees_the_rejected_bytes_as_unchanged(self):
        """THE CONSEQUENCE: the reader can now answer the question."""
        self._hand_off()
        rejected = self.store.get_subtask(self.piece.id).qc_content_hash
        revision = self._revision()
        ag = self._agent(revision)
        unchanged = ag._revision_file_is_unchanged(revision, self.visual)
        self.assertTrue(
            unchanged,
            "the guard could not recognise the rejected bytes: it had "
            "nothing to compare them against",
        )
        self.assertEqual(
            unchanged, rejected,
            "the guard did not recognise the rejected bytes as unchanged",
        )

    def test_the_hand_over_of_the_unchanged_revision_is_REFUSED(self):
        """THE FIX, end to end: the rejected bytes are NOT handed over.

        This is the live bug, reproduced: on the old tree the gate
        checked only that the file EXISTED, so it sent the rejected
        bytes to the QC, the revision never rewrote the file, and the
        same check failed on the same bytes until the revision cap.
        """
        self._hand_off()
        revision = self._revision()
        ag = self._agent(revision)
        sent: list = []

        async def _fake_execute(tool_call, event=None):
            sent.append(tool_call)
            return {}

        ag._execute_tool = _fake_execute  # type: ignore[assignment]

        published = _async_noop()
        with patch.object(ag, "_publish_to_self", new=published):
            handed = asyncio.run(ag._hand_off_code_deliverable(None))

        self.assertFalse(
            handed,
            "the hand-over of an UNCHANGED revision must be refused",
        )
        self.assertEqual(
            sent, [],
            "nothing may be handed to the QC when the file is the version "
            "the check already rejected",
        )
        published.assert_called_once()
        self.assertIn(
            "REJECTED", str(published.call_args[0][0]),
            "the worker must be told that the file is the rejected version, "
            "or it will hand the same file over again",
        )

    def test_a_rewritten_revision_STILL_hands_over(self):
        """The old case must keep working: real new work goes through."""
        self._hand_off()
        revision = self._revision()
        _write(self.job_dir / "_notes" / "visual-spec.md",
               "# Visual spec\n\n## concept\n\n## dimensions\n\n"
               "## palette\n\n## typography\n\n## on-asset text\n\n"
               "A concrete design with real dimensions.\n")
        ag = self._agent(revision)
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

    def test_a_first_draft_is_unaffected(self):
        """The normal path: a first draft on disk hands over as before."""
        revision = self._revision()
        revision.spec = dict(revision.spec)
        revision.spec.pop("revision_of", None)
        self.store.save_subtask(revision)
        ag = self._agent(revision)
        sent: list = []

        async def _fake_execute(tool_call, event=None):
            sent.append(tool_call)
            return {}

        ag._execute_tool = _fake_execute  # type: ignore[assignment]

        with patch.object(ag, "_publish_to_self", new=_async_noop()):
            handed = asyncio.run(ag._hand_off_code_deliverable(None))

        self.assertTrue(handed)
        self.assertEqual(len(sent), 1)

    # -- the other QC ----------------------------------------------------

    def test_the_model_qc_still_records_the_SAME_hash(self):
        """The old case must not change: the model's QC is untouched.

        The fingerprint implementation was extracted so the two QCs
        would agree. The value the model's QC writes must not move, or
        every verdict already on disk stops being comparable.
        """
        from agentkernel.tools import (_deliverable_fingerprint,
                                       _record_qc_verdict,
                                       effective_deliverable_spec)
        ctx = self._ctx(role="QC")
        piece = self.store.get_subtask(self.piece.id)
        # The OLD inline formula, copied verbatim.
        old_value = _deliverable_fingerprint(
            ctx.company_id, str(ctx.current_task_id or ""), self.visual,
            effective_deliverable_spec(
                ctx.company_id,
                str(getattr(piece, "parent_id", "") or "")
                or str(ctx.current_task_id or ""),
                getattr(piece, "spec", None),
                getattr(ctx, "tasks", None)),
            extra_job_ids=[ctx.current_task_id, self.job_id], bus=ctx.bus)
        asyncio.run(_record_qc_verdict(
            piece, "pass", "looks good", self.visual, ctx))
        self.assertEqual(
            self.store.get_subtask(self.piece.id).qc_content_hash,
            old_value,
            "the model's QC now records a DIFFERENT fingerprint than before",
        )


if __name__ == "__main__":
    unittest.main()
