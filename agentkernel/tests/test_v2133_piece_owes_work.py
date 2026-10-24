"""A WORKER THAT ANSWERS WITH PROSE HAS NOT DONE ITS PIECE.

v2.2.133. Found by the re-run spread, live, on the deployed product.

The Kestrel scope proposal (task c07df582). The COO dispatched the piece
to the Writer; the Writer picked the assignment up; the model replied
with TEXT -- "action: respond", at iteration 0 -- and the turn ended.
The piece stayed ``running``, no file was written, and the job sat there
for forty minutes until the stall watchdog's forty-minute threshold
noticed it. The customer got nothing, and the job could neither finish
nor fail.

Two things were wrong with that:

* the kernel KNEW, at the end of the turn, that the piece was still
  owing work -- the piece was RUNNING, it had no ``deliverable_path``,
  the worker called no ``write_file``, and there was no file on disk.
  It said nothing;
* the force-progress gate could not catch it, because that gate needs
  six iterations and this turn ended at iteration ZERO.

So the kernel now says so: it corrects the model in-turn (once, then
twice), and if the model keeps answering with prose it re-dispatches the
piece with a fresh assignment, and when that cap is reached it FAILS
the piece so the job can move on instead of hanging.

These tests fail on the old code: the model was never corrected and the
piece was never re-dispatched.
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path

from agentkernel.agent import Agent, AgentConfig
from agentkernel.model_client import ModelResponse, ToolCall
from agentkernel.task import Subtask, SubtaskState, Task, TaskState
from agentkernel.task_store import TaskStore

try:
    # The constant is NEW in v2.2.133. It is imported defensively so
    # this test file LOADS on the old code and FAILS on its assertions
    # -- a collection error proves nothing about the defect.
    from agentkernel.agent import _PIECE_CORRECTION_MAX
except ImportError:  # pragma: no cover - the old code
    _PIECE_CORRECTION_MAX = 2


class _Usage:
    input_tokens = 1
    output_tokens = 1
    total_tokens = 2


class _Meter:
    def record(self, *a, **kw):
        pass

    def snapshot(self):
        return ""


class _ProseModel:
    """A model that ALWAYS answers with prose and never calls a tool.

    This is the live failure: the model reads the assignment and replies
    with a paragraph instead of writing the file.
    """

    def __init__(self) -> None:
        self.calls: list[list[dict]] = []

    async def call(self, model=None, messages=None, tools=None, **kw):
        self.calls.append([dict(m) for m in (messages or [])])
        return ModelResponse(
            text='{"action": "respond", "message": "Here is the proposal you asked for."}',
            model="m", usage=_Usage(),
        )


class _WriterModel(_ProseModel):
    """A model that answers with prose the FIRST time, then writes."""

    def __init__(self) -> None:
        super().__init__()
        self.written = False

    async def call(self, model=None, messages=None, tools=None, **kw):
        self.calls.append([dict(m) for m in (messages or [])])
        if len(self.calls) == 1:
            return ModelResponse(
                text='{"action": "respond", "message": "On it."}',
                model="m", usage=_Usage(),
            )
        return ModelResponse(
            text="",
            tool_calls=[ToolCall(name="write_file",
                                 arguments={
                                     "path": "jobs/job-1/out.md",
                                     "content": (
                                         "# The proposal\n\n"
                                         "This is the finished deliverable "
                                         "the customer asked for, written to "
                                         "the pinned path in one call.\n")})],
            model="m", usage=_Usage(),
        )


class TestAWorkerThatAnswersWithProse(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-test"
        self.base = self.root / "companies" / self.cid
        self.job_dir = self.base / "workspace" / "jobs" / "job-1"
        self.job_dir.mkdir(parents=True, exist_ok=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        self.store = TaskStore(self.base / "tasks.json")
        self.task = Task(
            id="job-1", title="t", spec={"output_path": "jobs/job-1/out.md"},
            state=TaskState.IN_PROGRESS, created_at=0.0, updated_at=0.0,
            created_by="OWNER")
        self.store.save(self.task)
        self.sub = Subtask.new(
            parent_id="job-1", assigned_to="Copywriter", title="t",
            spec={"output_path": "jobs/job-1/out.md"}, final=True)
        self.sub.state = SubtaskState.RUNNING
        self.store.save_subtask(self.sub)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self.tmp.cleanup()

    def _drive(self, model) -> tuple[Agent, object]:
        from agentkernel.bus import MessageBus
        from agentkernel.message import Message, MessageKind

        bus = MessageBus(self.root / "messages.jsonl")
        bus._company_id = self.cid
        bus.set_task_store(self.store)
        bus.set_task_lookup(self.store.get)
        cfg = AgentConfig(
            role="Copywriter", company_id=self.cid, system_prompt="",
            inbox=asyncio.Queue(), preferred_model="m")
        ag = Agent(config=cfg, bus=bus, tasks=self.store,
                   meter=_Meter(), model_client=model)
        ag.current_task_id = "job-1"
        ag.current_subtask_id = self.sub.id
        event = Message.new(
            from_role="HARNESS", to_role="Copywriter", kind=MessageKind.REQUEST,
            body={"text": "do the work", "task_id": "job-1",
                  "subtask_id": self.sub.id},
            task_id="job-1", company_id=self.cid)
        result = asyncio.run(ag.think_and_act(event))
        return ag, result

    # ---- the fix -------------------------------------------------------

    def test_the_model_is_told_that_its_piece_is_not_done(self) -> None:
        """THE FIX. The model is corrected INSIDE the turn.

        On the old code the turn ended the moment the model replied with
        prose: the model was never told that the deliverable is a file
        and that a file was never written.
        """
        model = _ProseModel()
        self._drive(model)
        self.assertGreaterEqual(
            len(model.calls), 2,
            "the test did not drive a second iteration: the turn ended on "
            "the first prose answer, which is exactly the live bug")
        blob = json.dumps(model.calls[1])
        self.assertIn(
            "write_file", blob,
            "the model was never told that its next tool call must be "
            "write_file: it answered with prose and the kernel let it")

    def test_the_piece_is_re_dispatched_when_the_turn_ends_with_nothing(self) -> None:
        """THE FIX. The piece is handed to the worker again.

        A piece that is RUNNING with no file is a piece nobody is
        working on. The kernel re-dispatches it -- the same recovery the
        stall watchdog uses -- instead of waiting forty minutes for a
        rule that only fires at the job level.
        """
        model = _ProseModel()
        _ag, result = self._drive(model)
        redispatch = [m for m in (result.new_messages or [])
                      if isinstance(getattr(m, "body", None), dict)
                      and m.body.get("redispatch")]
        self.assertTrue(
            redispatch,
            "the piece was NEVER re-dispatched: the worker answered with "
            "prose, wrote nothing, and the piece was left 'running' -- "
            "the job can neither finish nor fail")
        body = redispatch[0].body
        self.assertEqual(body.get("subtask_id"), self.sub.id,
                         "the re-dispatch does not name the piece")
        self.assertEqual(body.get("task_id"), "job-1",
                         "the re-dispatch does not name the job")

    def test_the_piece_is_failed_when_the_re_dispatch_cap_is_reached(self) -> None:
        """THE FIX. A piece that cannot be done FAILS; it does not hang.

        On the old code the piece stayed RUNNING for ever. A failed
        piece is a piece the COO re-plans, and a job with a failed piece
        can still finish.
        """
        # The piece has already had its chances.
        self.sub.notes = [
            {"kind": "piece_redispatch", "at": 1.0, "by": "Copywriter",
             "attempt": 1},
            {"kind": "piece_redispatch", "at": 2.0, "by": "Copywriter",
             "attempt": 2},
        ]
        self.store.save_subtask(self.sub)
        model = _ProseModel()
        _ag, result = self._drive(model)
        piece = self.store.get_subtask(self.sub.id)
        self.assertEqual(
            piece.state, SubtaskState.FAILED,
            "the piece was NOT failed after the re-dispatch cap: it is "
            "still '%s', so the job hangs for ever" % piece.state.value)
        to_coo = [m for m in (result.new_messages or [])
                  if getattr(m, "to_role", "") == "COO"]
        self.assertTrue(
            to_coo,
            "the COO was not told that the piece failed: nobody owes the "
            "job a new plan, so the job stays stuck")

    def test_the_correction_is_capped(self) -> None:
        """A correction the model ignores is not information.

        The kernel says it at most twice in a turn; after that it stops
        saying it and moves on to the re-dispatch.
        """
        model = _ProseModel()
        ag, _result = self._drive(model)
        corrections = [h for h in ag.history
                       if h.get("role") == "user"
                       and "write_file" in str(h.get("content") or "")]
        self.assertLessEqual(
            len(corrections), _PIECE_CORRECTION_MAX,
            "the kernel corrected the model %d times in one turn: a "
            "correction the model ignores is a loop" % len(corrections))

    # ---- the guards: the fix must not fire when there is nothing to do

    def test_a_worker_that_wrote_the_file_is_not_chased(self) -> None:
        """A piece with a file on disk is the hand-over's business."""
        (self.job_dir / "out.md").write_text("the deliverable", encoding="utf-8")
        model = _ProseModel()
        _ag, result = self._drive(model)
        redispatch = [m for m in (result.new_messages or [])
                      if isinstance(getattr(m, "body", None), dict)
                      and m.body.get("redispatch")]
        self.assertFalse(
            redispatch,
            "the piece was re-dispatched even though its file IS on disk: "
            "the worker did the work and the kernel did not notice")

    def test_a_piece_already_with_the_qc_is_not_chased(self) -> None:
        """A piece that is IN_QC is with the reviewer, not with the worker."""
        self.sub.state = SubtaskState.IN_QC
        self.store.save_subtask(self.sub)
        model = _ProseModel()
        _ag, result = self._drive(model)
        redispatch = [m for m in (result.new_messages or [])
                      if isinstance(getattr(m, "body", None), dict)
                      and m.body.get("redispatch")]
        self.assertFalse(
            redispatch,
            "a piece that is already with the QC was re-dispatched to the "
            "worker: the reviewer has it, the worker must not touch it")

    def test_the_fix_works_end_to_end(self) -> None:
        """Prose first, then the write: the piece is done and not chased.

        This is the shape of the live run once the model has been told
        what it owes.
        """
        model = _WriterModel()
        _ag, result = self._drive(model)
        piece = self.store.get_subtask(self.sub.id)
        self.assertNotEqual(
            piece.state, SubtaskState.FAILED,
            "the piece failed even though the worker wrote the file")
        redispatch = [m for m in (result.new_messages or [])
                      if isinstance(getattr(m, "body", None), dict)
                      and m.body.get("redispatch")]
        self.assertFalse(
            redispatch,
            "the piece was re-dispatched even though the worker wrote the "
            "file: the fix fires on the wrong thing")


if __name__ == "__main__":
    unittest.main()
