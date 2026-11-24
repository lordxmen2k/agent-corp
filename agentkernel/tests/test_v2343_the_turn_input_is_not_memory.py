"""v2.2.343: THE TURN'S INPUT IS NOT MEMORY.

THE DEFECT. The kernel builds a QC request with the deliverable's text in
it -- up to ``MAX_REVIEW_EVENT_CHARS`` (120,000) -- and then, on the way to
the model, threw it away.

The compaction in ``_compact_context`` drops the OLDEST part of the context,
and the kernel's ceiling is 60,000 characters. A review request is BIGGER
than that ceiling by construction, so the compaction dropped the request and
kept the spec blocks: the piece's brief, the shared brief, the requirements
and the risks.

The reviewer then said, in its own words, exactly what it had:

    "the QC request body carried the brief, shared brief, requirements and
     risks, but the deliverable_content field was empty/absent, so no text
     of the finished section is available to review"

and it was RIGHT: it had never seen the file. It refused to certify a
document it was not shown, and the kernel refused the verdict because it
named no defect. The piece could not pass and the job ran out of time.

Live proof -- the neuragreet job (0c84157d) on the v2.2.342 build,
2026-11-23. The requests that job sent to its reviewer, measured as
published:

    70,439 / 70,576 / 70,576 / 70,895 / 101,986 / 105,266 characters

Eight of the nine lost their deliverable to the compaction.

THE RULE. The memory may be dropped; the turn's INPUT may not. The request
that woke the agent, the piece's assignment and the job's requirement are
the reason the turn exists. And a provider whose window is too small gets
the FILE cut -- marked as a cut -- rather than the request dropped whole.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from agentkernel.agent import Agent, AgentConfig, _history_chars
from agentkernel.bus import MessageBus
from agentkernel.message import Message, MessageKind
from agentkernel.task import Subtask, Task
from agentkernel.task_store import TaskStore

#: A distinctive line of the deliverable. The probe has no newline in it,
#: because the context holds the deliverable JSON-escaped and a newline
#: would never match the escaped copy.
MARK = "DISTINCTIVE-MARKER-LINE-OF-THE-FINISHED-SECTION"

#: A deliverable big enough to be BIGGER than the kernel's 60,000-character
#: history ceiling -- which is what every real review request of this job
#: was (70,439 to 105,266 characters as published).
BIG = (MARK + "\n\n"
       + "The per-stream-minute unit cost is derived from the marginal "
         "cost of one inference minute. " * 1300)

#: A deliverable small enough to fit the ceiling.
SMALL = (MARK + "\n\nA short section that fits inside the ceiling.\n")


class TurnInputIsNotMemory(unittest.TestCase):
    """The reviewer must still have the file after the compaction."""

    def _setup(self, tmp: str, model: str = "minimax-MiniMax-M3"):
        store = TaskStore(Path(tmp) / "tasks.json")
        bus = MessageBus(Path(tmp) / "messages.jsonl")
        agent = Agent(
            AgentConfig(role="QC", company_id="c1", system_prompt="",
                        inbox=bus.subscribe("QC"), preferred_model=model,
                        max_iterations=2),
            bus, store, None, None,
        )
        task = Task.new("job", spec={"text": "Write the section."},
                        created_by="test")
        store.save(task)
        sub = Subtask.new(
            parent_id=task.id, assigned_to="Engineer",
            title="system architecture and unit cost derivation",
            spec={"assignment": "Write the unit cost derivation.",
                  "brief": "The brief of the job.",
                  "shared_brief": "The shared brief of the job.",
                  "requirements": "1,800-2,600 words of prose.",
                  "risks": "Do not invent numbers.",
                  "output_path": f"jobs/{task.id}/section.md"},
            final=False,
        )
        store.save_subtask(sub)
        # The agent is already on this task: a task SWITCH resets the
        # history (the agent's own memory belongs to the previous task),
        # and this test needs the memory to still be there.
        agent.current_task_id = task.id
        return agent, bus, task, sub

    def _review_request(self, task, sub, deliverable: str) -> Message:
        return Message.new(
            from_role="HARNESS", to_role="QC", kind=MessageKind.REQUEST,
            body={
                "text": "Deliverable ready for review.",
                "deliverable_path": f"jobs/{task.id}/section.md",
                "subtask_id": sub.id,
                "brief": "The brief of the job.",
                "requirements": "1,800-2,600 words of prose.",
                "auto_handoff": True,
                "deliverable_content": deliverable,
                "deliverable_manifest": {"files": [
                    {"path": "section.md", "size": len(deliverable)}]},
                "deliverable_files_content": {},
            },
            task_id=task.id,
        )

    def _context(self, agent, event: Message):
        ctx = agent._build_context(event)
        agent._compact_context(ctx)
        return ctx

    @staticmethod
    def _text_of(ctx) -> str:
        return "\n".join(str(m.get("content") or "") for m in ctx)

    # ------------------------------------------------------------------
    # THE DEFECT
    # ------------------------------------------------------------------
    def test_the_reviewer_still_has_the_file_after_the_compaction(self) -> None:
        """The deliverable must survive the compaction.

        This is the assertion that was false on the v2.2.342 tree: the
        review request was bigger than the kernel's own ceiling, so the
        compaction dropped it and the reviewer was left with the spec.
        """
        with tempfile.TemporaryDirectory() as tmp:
            agent, bus, task, sub = self._setup(tmp)
            try:
                event = self._review_request(task, sub, BIG)
                self.assertGreater(len(BIG), 60000,
                                   "the probe must be BIGGER than the "
                                   "kernel's ceiling, or it proves nothing")
                ctx = self._context(agent, event)
                self.assertIn(
                    MARK, self._text_of(ctx),
                    "the compaction dropped the reviewer's file: the "
                    "deliverable is no longer in the context")
            finally:
                bus.close()

    def test_a_small_request_still_works(self) -> None:
        """The old case still works: a request that fits, still fits."""
        with tempfile.TemporaryDirectory() as tmp:
            agent, bus, task, sub = self._setup(tmp)
            try:
                event = self._review_request(task, sub, SMALL)
                ctx = self._context(agent, event)
                self.assertIn(MARK, self._text_of(ctx))
            finally:
                bus.close()

    def test_the_spec_the_reviewer_asked_for_is_still_there(self) -> None:
        """The fields the reviewer named are still in the context.

        The reviewer said it had "the brief, shared brief, requirements and
        risks". Those are the spec fields, so they must survive too -- the
        fix may not trade the file for the spec, or the other way round.
        """
        with tempfile.TemporaryDirectory() as tmp:
            agent, bus, task, sub = self._setup(tmp)
            try:
                event = self._review_request(task, sub, BIG)
                ctx = self._context(agent, event)
                text = self._text_of(ctx)
                self.assertIn("The shared brief of the job.", text)
                self.assertIn("1,800-2,600 words of prose.", text)
                self.assertIn("Do not invent numbers.", text)
            finally:
                bus.close()

    # ------------------------------------------------------------------
    # THE COMPACTION IS NOT DISABLED
    # ------------------------------------------------------------------
    def test_the_memory_is_still_compacted(self) -> None:
        """The fix may not turn the compaction off.

        A big MEMORY with a small request must still be compacted: the
        point is that the INPUT is protected, not that the context grows.
        """
        with tempfile.TemporaryDirectory() as tmp:
            agent, bus, task, sub = self._setup(tmp)
            try:
                agent.history = [
                    {"role": "assistant", "content": "old reasoning " * 4000}
                    for _ in range(20)
                ]
                event = self._review_request(task, sub, SMALL)
                ctx = agent._build_context(event)
                before = _history_chars(ctx)
                agent._compact_context(ctx)
                after = _history_chars(ctx)
                self.assertLess(after, before,
                                 "the memory must still be compacted")
                self.assertIn(MARK, self._text_of(ctx),
                              "the input must survive the compaction")
            finally:
                bus.close()

    # ------------------------------------------------------------------
    # THE SECOND CALL OF THE TURN
    # ------------------------------------------------------------------
    def test_the_input_survives_the_second_call_of_the_turn(self) -> None:
        """The fix must survive the NEXT model call in the same turn.

        ``_compact_context`` runs on EVERY model call: the context grows
        as the model works, and every call re-sends all of it. So the
        compaction runs again -- on a context the FIRST compaction has
        already rebuilt.

        A boundary that is a REMEMBERED INDEX goes stale the moment the
        compaction rebuilds the context, and a stale boundary points at
        the wrong message: the request is then classified as MEMORY, and
        the memory is what the compaction drops. That is the original
        defect, one call later.

        So the memory here is big on purpose -- MANY small messages, so
        that the first compaction really shortens the context (one big
        message would be kept whole and the context would not shrink at
        all) -- and the second call is made after the model has worked
        and the context has grown.
        """
        with tempfile.TemporaryDirectory() as tmp:
            agent, bus, task, sub = self._setup(tmp)
            try:
                agent.history = [
                    {"role": "assistant", "content": "old reasoning " * 20}
                    for _ in range(200)
                ]
                event = self._review_request(task, sub, BIG)
                ctx = agent._build_context(event)
                agent._compact_context(ctx)
                # The model worked: it declared a tool call and the
                # kernel answered it, so the context grew.
                agent._append_history(ctx, {
                    "role": "assistant",
                    "content": "checking the file",
                    "tool_calls": [{"id": "call_0_0", "name": "read_file",
                                    "arguments": {"path": "section.md"}}],
                })
                agent._append_history(ctx, {
                    "role": "tool", "tool_call_id": "call_0_0",
                    "content": "the file is there",
                })
                agent._compact_context(ctx)
                self.assertIn(
                    MARK, self._text_of(ctx),
                    "the compaction dropped the reviewer's file on the "
                    "SECOND call of the turn: the boundary between the "
                    "memory and the input went stale when the first "
                    "compaction rebuilt the context")
            finally:
                bus.close()

    # ------------------------------------------------------------------
    # A PROVIDER WITH A SMALL WINDOW
    # ------------------------------------------------------------------
    def test_a_small_provider_gets_a_cut_file_and_not_no_file(self) -> None:
        """A small window gets a CUT file, never no file at all.

        v2.2.343. The local server has a 16,384-token window. A review
        request of 70,000 characters cannot fit it, and the old behaviour
        (drop the request) left the reviewer with nothing. Now the FILE is
        cut -- and the cut says it is a cut.
        """
        previous = os.environ.get("CUSTOM_CONTEXT_TOKENS")
        os.environ["CUSTOM_CONTEXT_TOKENS"] = "4096"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                agent, bus, task, sub = self._setup(
                    tmp, model="custom:local-model")
                try:
                    event = self._review_request(task, sub, BIG)
                    ctx = self._context(agent, event)
                    text = self._text_of(ctx)
                    self.assertIn(
                        MARK, text,
                        "a small provider must still get the file, cut to "
                        "fit -- not no file at all")
                    self.assertIn(
                        "CUT BY THE KERNEL", text,
                        "a cut file must SAY that it is a cut")
                finally:
                    bus.close()
        finally:
            if previous is None:
                os.environ.pop("CUSTOM_CONTEXT_TOKENS", None)
            else:
                os.environ["CUSTOM_CONTEXT_TOKENS"] = previous


if __name__ == "__main__":
    unittest.main()
