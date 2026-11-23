"""v2.2.162: the recording tool is not another contribution.

Two defects, one rule. Both found LIVE, by the v2.2.161 measurement, on
the deployed v2.2.161 build -- on job ``122636d1``, the Tico Coffee brew
calculator, which timed out at 2400 s with a COMPLETE, correct
deliverable on disk (index.html 5237 B, styles.css 3996 B,
app.js 8386 B, deliverable.zip + manifest) and the job still sitting in
``qc_review``.

1. THE VERDICT WAS THROWN AWAY.

   The QC called ``qc_verdict(verdict="pass")`` and the kernel answered::

       turn already stopped (role contribution sent (response -> CEO));
       you must end your turn NOW. Do not call more tools.

   because the QC had ALSO sent a ``send_message`` to the CEO first,
   and the send ends the turn. The verdict was ANNOUNCED and never
   RECORDED: the piece stayed ``in_qc`` with no verdict on it, and the
   job sat for 16.6 minutes until the stall watchdog re-asked the QC.
   The Programmer noticed and had to ask the QC to rule again, and the
   CEO's own closing note says it: "QC's first qc_verdict call was
   rejected by the kernel ('turn already stopped'), so the verdict was
   not recorded at that moment."

2. THE PLAN WAS NEVER ASKED FOR.

   The COO called ``submit_plan({})`` and the kernel answered
   ``submit_plan requires 'task_id'`` -- which names no job, no piece
   and no file. The COO then spent eight minutes reading files that
   had nothing to do with the job (TASK.md, README.md, a folder,
   ANOTHER job's manifest), never planned, and the kernel had to take
   the planning over on the agent's behalf twenty-one minutes into the
   job.

THE RULE: the tool that RECORDS a role's contribution is not another
contribution. The guard that stops a role doing MORE work must not
throw the recording away -- and a missing task id is a CORRECTION the
kernel can answer, because the kernel knows the job.

The old cases must keep working:

* a second verdict on unchanged content is still refused (the tool is
  idempotent, so letting it through cannot double a verdict);
* a plan for a task with NO failed piece still gets the bare error --
  the kernel must not invent a way out where there is none;
* a plan for ANOTHER job is still refused.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.meter import Meter, Usage  # noqa: E402
from agentkernel.model_client import ModelResponse, ToolCall  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


class _StubState:
    def __init__(self) -> None:
        self.calls: list = []


class _ScriptedModel:
    """A model that calls exactly the tools the test scripts.

    One batch per model iteration. An empty batch is a model that has
    nothing left to call, which is how a turn ends normally.
    """

    def __init__(self, batches: list[list[ToolCall]]):
        self.batches = list(batches)
        self.calls = 0

    async def call(self, *args: Any, **kwargs: Any) -> ModelResponse:
        batch = self.batches[self.calls] if self.calls < len(self.batches) else []
        self.calls += 1
        return ModelResponse(
            text="",
            tool_calls=list(batch),
            usage=Usage(input_tokens=10, output_tokens=5),
            model="mock",
            finish_reason="stop",
        )


class _V2162Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.task.transition(TaskState.IN_PROGRESS, by="kernel")
        self.store.save(self.task)
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="Build the page", final=True,
            spec={"brief": "Build the landing page.",
                  "output_path": f"jobs/{self.task.id}/index.html"})
        self.sub.transition(SubtaskState.RUNNING, by="worker")
        self.sub.transition(SubtaskState.IN_QC, by="worker")
        self.sub.deliverable_path = f"jobs/{self.task.id}/index.html"
        self.store.save_subtask(self.sub)
        # the deliverable really is on disk: the live job had it there
        folder = self.root / "companies" / self.cid / "workspace" / "jobs" / self.task.id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "index.html").write_text("<html><body>ok</body></html>",
                                           encoding="utf-8")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = self.cid
        self.bus.subscribe("OWNER")
        self.bus.subscribe("CEO")
        # A company staffs the roles its plan assigns to: the live job had
        # a Programmer, and the plan is refused when the role has no
        # agent -- so the test must staff it too.
        self.bus.subscribe("Programmer")
        self.qc_inbox = self.bus.subscribe("QC")
        self.ctx = ToolContext(
            role="COO", company_id=self.cid, bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=None,
        )

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        self.tmp.cleanup()
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    def _plan(self, args: dict) -> dict:
        from agentkernel.tools import _submit_plan
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_submit_plan.fn(args, self.ctx))
        finally:
            loop.close()


class TestTheVerdictIsRecorded(_V2162Base):
    """THE live defect: the QC's verdict was thrown away."""

    def _qc_turn(self, batch: list[ToolCall]) -> None:
        cfg = AgentConfig(
            role="QC", company_id=self.cid, system_prompt="reviewer",
            inbox=self.qc_inbox, preferred_model="mock",
            max_iterations=8,
            capabilities={"reasoning": ["mock-reasoning-v1"]},
        )
        agent = Agent(config=cfg, bus=self.bus, tasks=self.store,
                      meter=Meter(self.root / "meter.json"),
                      model_client=_ScriptedModel([batch]))
        agent.current_task_id = self.task.id
        agent.current_subtask_id = self.sub.id
        event = Message.new(
            from_role="HARNESS", to_role="QC", kind=MessageKind.REQUEST,
            body={"subtask_id": self.sub.id, "task_id": self.task.id,
                  "deliverable_path": self.sub.deliverable_path,
                  "spec": self.sub.spec},
            task_id=self.task.id, company_id=self.cid,
        )
        asyncio.run(agent.think_and_act(event))

    def test_the_verdict_is_recorded_after_the_qc_sends_its_answer(self) -> None:
        """The QC sends its verdict AND calls qc_verdict: BOTH must land.

        This is the live shape. The QC called ``send_message`` to the
        CEO (which ends the turn) and then ``qc_verdict`` -- and the
        kernel REJECTED the recording with "turn already stopped", so
        the piece never got a verdict and the job sat for 16.6 minutes
        until the stall watchdog asked again.
        """
        self._qc_turn([
            ToolCall(name="send_message", arguments={
                "to": "CEO", "kind": "response", "task_id": self.task.id,
                "body": {"text": "VERDICT: pass. The page is correct."},
            }),
            ToolCall(name="qc_verdict", arguments={
                "verdict": "pass", "notes": "the page is correct",
                "subtask_id": self.sub.id,
                "deliverable_path": self.sub.deliverable_path,
            }),
        ])
        sub = self.store.get_subtask(self.sub.id)
        self.assertEqual(
            sub.state, SubtaskState.PASSED,
            "the QC's verdict must be RECORDED on the piece, not rejected "
            "by the turn-stop guard (state is %r)" % (sub.state,))
        self.assertEqual(sub.last_verdict, "pass",
                         "the piece must carry the verdict the QC gave")

    def test_the_guard_is_the_one_that_rejected_it(self) -> None:
        """The rejection was the turn-stop guard, and it must exempt
        the tool that records the verdict."""
        import inspect

        from agentkernel import agent as agent_mod
        src = inspect.getsource(agent_mod.Agent.think_and_act)
        self.assertIn("_RECORDING_TOOLS", src,
                      "the turn-stop guard must exempt the recording tools")
        self.assertIn("tc.name not in _RECORDING_TOOLS", src,
                      "the exemption must be on the tool NAME")


class TestAMissingTaskIdIsACorrection(_V2162Base):
    """submit_plan with no task id must be answered, not refused."""

    def test_a_missing_task_id_is_answered_from_the_current_job(self) -> None:
        out = self._plan({"subtasks": [
            {"title": "build it", "assigned_to": "Programmer",
             "spec": {"output_path": f"jobs/{self.task.id}/index.html"},
             "final": True},
        ]})
        self.assertTrue(out.get("submitted"),
                        "the plan must be recorded, not refused: %r" % (out,))
        self.assertEqual(out.get("task_id"), self.task.id,
                         "the plan must land on the job being planned")
        self.assertTrue(out.get("task_id_was_filled_in"),
                        "the answer must say the id was filled in")

    def test_a_missing_task_id_and_no_pieces_is_still_a_correction(self) -> None:
        """The v2.2.159 empty-plan correction applies to the SAME call.

        The live COO called ``submit_plan({})``: no task id AND no
        pieces. The v2.2.159 correction is for the empty plan; the
        v2.2.162 correction is for the missing id. One call must get
        both.

        v2.2.337. THE FAILED PIECE OWNS A FILE OF ITS OWN.

        The harness's own piece is IN_QC for ``index.html``, so that file
        is IN FLIGHT: a piece that is not over owns its file, and a plan
        that writes it would give one file two owners. So the failed
        piece writes ``app.js`` -- a file nothing else owns, that is on
        disk, and that the reviewer rejected and whose bytes on disk are
        still the ones they judged.
        """
        (self.root / "companies" / self.cid / "workspace" / "jobs"
         / self.task.id / "app.js").write_text(
            "const grind = 'hard-coded';\n", encoding="utf-8")
        sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="build it", final=True,
            spec={"output_path": f"jobs/{self.task.id}/app.js"})
        sub.transition(SubtaskState.RUNNING, by="worker")
        sub.transition(SubtaskState.IN_QC, by="worker")
        sub.transition(SubtaskState.FAILED, by="QC",
                       note="ESPRESSO GRIND IS STILL HARD-CODED")
        sub.last_verdict = "fail"
        sub.last_notes = "ESPRESSO GRIND IS STILL HARD-CODED"
        self.store.save_subtask(sub)

        out = self._plan({})
        self.assertIn("error", out, "an empty plan is still an error")
        self.assertTrue(out.get("correctable"),
                        "an empty plan must be a CORRECTION: %r" % (out,))
        self.assertIn("note", out, "the correction must say what to do")
        self.assertNotIn("requires 'task_id'", str(out.get("error")),
                         "the error must not be the dead-end task_id message")
        self.assertEqual(out.get("failed_subtask_ids"), [sub.id],
                         "the correction must name the piece that failed")

    def test_a_job_with_no_failed_piece_still_gets_the_bare_error(self) -> None:
        """The old case (v2.2.159): nothing failed, so nothing to correct.

        The kernel must not invent a way out where there is none.
        """
        out = self._plan({})
        self.assertIn("error", out)
        self.assertFalse(out.get("correctable"),
                         "there is nothing to correct when nothing failed")
        self.assertFalse(out.get("replacements"),
                         "the kernel must not invent a replacement")
        self.assertFalse(out.get("subtasks"),
                         "the kernel must not invent a plan")

    def test_no_task_id_and_no_current_job_is_a_named_dead_end(self) -> None:
        self.ctx.current_task_id = None
        out = self._plan({"subtasks": [
            {"title": "x", "assigned_to": "Programmer", "spec": {}},
        ]})
        self.assertIn("error", out)
        self.assertTrue(out.get("correctable"),
                        "the dead end must still be a CORRECTION")
        self.assertIn("note", out, "the dead end must say what to do")

    def test_a_plan_for_another_task_is_still_refused(self) -> None:
        """The old guard against a mis-routed plan must keep working."""
        other = Task.new("Another job", spec={"brief": "x"}, created_by="test")
        self.store.save(other)
        out = self._plan({"task_id": other.id, "subtasks": [
            {"title": "build it", "assigned_to": "Programmer",
             "spec": {"output_path": f"jobs/{other.id}/index.html"},
             "final": True},
        ]})
        self.assertIn("error", out,
                      "a plan for another job must still be refused")
        self.assertIn("mismatch", str(out.get("error", "")))


if __name__ == "__main__":
    unittest.main()
