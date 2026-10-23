"""Regression tests: no false "stuck", and a worker writes its file once.

Two live bugs found while verifying the six deliverable jobs (v2.2.9).

1. FALSE STUCK RESPONSE. The run loop auto-publishes a
   "(COO) could not make progress: think_and_act exited via stuck
   detection with no tool calls completed. Auto-failing the request."
   response when think_and_act exits with task_complete=False and no new
   messages. But the COO's submit_plan dispatches the workers DIRECTLY
   (no new messages) and then force-ends the turn -- so the condition
   fired on a perfectly good plan and told the CEO the COO had failed.
   The CEO would then escalate a healthy job to the OWNER.

   Live trace (task 5441bfc7):
       23:48:57  COO -> Copywriter request     <- the plan worked
       23:48:57  turn stopped: submit_plan succeeded
       23:48:57  (COO could not make progress ... Auto-fail)   <- FALSE

   Fix: _ActResult carries made_progress, set whenever a tool call in
   the turn returned a non-error result. The run loop only publishes
   the stuck response when the turn made NO progress.

2. WRITE ONCE. Every worker prompt says "Write the file ONCE. Your
   first draft IS the deliverable. Do NOT rewrite the file." The model
   did not comply: on task 5441bfc7 the Copywriter called write_file
   SIX times with six different drafts before finally reporting to QC.
   Each rewrite is a full document generation, so the job burned minutes
   and thousands of tokens re-drafting a file that was already fine.

   Fix: a second write to the same path in the SAME turn is refused.
   A genuine revision is a NEW turn (a revision subtask carries
   spec.qc_feedback), so this never blocks a legitimate rewrite.
"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


class _StubTasks:
    def get_subtask(self, _sid: str) -> None:
        return None


class _StubState:
    def __init__(self) -> None:
        self.calls: list = []


class TestWriteOncePerTurn(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self.tmp.name
        self.bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")
        self.written: set[str] = set()
        self.ctx = ToolContext(
            role="Copywriter",
            company_id="c1",
            bus=self.bus,
            tasks=_StubTasks(),
            state=_StubState(),
            meter=None,
            current_task_id="t-1",
            turn_written_paths=self.written,
        )

    def tearDown(self) -> None:
        self.bus.close()
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

    def _write(self, path: str, content: str):
        from agentkernel.tools import _write_file
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                _write_file.fn({"path": path, "content": content}, self.ctx))
        finally:
            loop.close()

    def test_first_write_succeeds(self) -> None:
        out = self._write("deliverable.md", "# Draft\n\nbody")
        self.assertNotIn("error", out)
        self.assertIn("deliverable.md", out["path"])

    def test_second_write_to_same_path_is_refused(self) -> None:
        self._write("deliverable.md", "# Draft one")
        out = self._write("deliverable.md", "# Draft two, different")
        # v2.2.13: the refusal is NOT an error. Returning {"error": ...}
        # made the model retry, four refused rewrites in a row tripped
        # the stuck-on-errors guard, and the worker's turn was stopped
        # before it handed the file to QC.
        self.assertNotIn("error", out)
        self.assertTrue(out.get("already_written"))
        self.assertIn("Do NOT call", str(out.get("note", "")))
        self.assertEqual(self.bus.crutch_counters["duplicate_write_blocked"], 1)

    def test_different_path_is_allowed(self) -> None:
        self._write("a.md", "one")
        out = self._write("b.md", "two")
        self.assertNotIn("error", out)

    def test_a_new_turn_can_rewrite(self) -> None:
        """A revision is a new turn with spec.qc_feedback."""
        self._write("deliverable.md", "# Draft one")
        # New turn: the agent resets the per-turn set.
        self.written.clear()
        out = self._write("deliverable.md", "# Revised draft")
        self.assertNotIn("error", out)

    def test_the_file_keeps_the_first_draft(self) -> None:
        self._write("deliverable.md", "# Draft one")
        self._write("deliverable.md", "# Draft two")
        base = Path(self.tmp.name) / "companies" / "c1" / "workspace"
        target = base / "jobs" / "t-1" / "deliverable.md"
        self.assertTrue(target.exists())
        self.assertIn("Draft one", target.read_text(encoding="utf-8"))


class TestMadeProgressSignal(unittest.TestCase):
    def test_act_result_has_made_progress(self) -> None:
        from agentkernel.agent import _ActResult
        r = _ActResult(new_messages=[], task_complete=False)
        self.assertFalse(r.made_progress)
        r2 = _ActResult(new_messages=[], task_complete=False, made_progress=True)
        self.assertTrue(r2.made_progress)

    def test_run_loop_does_not_publish_stuck_after_progress(self) -> None:
        """A turn that succeeded must not produce a 'stuck' response.

        v2.2.102: the check reads the whole Agent class, not just
        ``Agent.run``. The run loop now lives in ``Agent._run_forever``
        (so the inbox can be released when the LOOP ends), and the guard
        moved with it.
        """
        import inspect

        from agentkernel.agent import Agent
        src = inspect.getsource(Agent)
        self.assertIn("not result.made_progress", src,
                      "the stuck-response guard must check made_progress")


if __name__ == "__main__":
    unittest.main()
