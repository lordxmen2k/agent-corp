"""v2.2.163: a compaction must never orphan a tool result.

LIVE PROOF -- the user's Neuragreet job (``7104eb60``) on the deployed
v2.2.161 build. The COO wrote a plan of **42,583 characters** (it had
repeated the whole brief into every piece) and the kernel refused it::

    subtasks[3] requires 'assigned_to'

That refusal was a tool result. The context was over the ceiling, so
``_compact_context`` ran before the next model call -- and the OLD
compaction walked the history MESSAGE BY MESSAGE. It could keep the
tool result and drop the assistant message that asked for it, and that
is not a cheaper context, it is a BROKEN one. The provider refuses it::

    invalid params, tool result's tool id(call_0_0) not found (2013)

The provider said that five times. The COO's turn died, the
four-consecutive-errors guard fired, the job auto-failed -- and it has
sat in ``coo_assigned`` with NO PIECES ever since.

THE RULE: an assistant message that ASKED for a tool call and the tool
result that ANSWERS it are one group. A compaction that splits a group
does not save money; it ends the turn.

And the second half: a refusal that says how to fix it is a
CORRECTION, not a dead end. "subtasks[3] requires 'assigned_to'" named
the piece and nothing else, while the kernel knows exactly which roles
this company staffs.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import (_compact_history, _history_chars,  # noqa: E402
                                max_history_chars)
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


class _StubState:
    def __init__(self) -> None:
        self.calls: list = []


def _assistant_with_a_huge_call() -> dict:
    """An assistant message whose tool call carries a 42 KB payload."""
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [{
            "id": "call_0_0",
            "type": "function",
            "function": {
                "name": "submit_plan",
                "arguments": "{\"brief\": \"" + ("x" * 42000) + "\"}",
            },
        }],
    }


def _tool_result() -> dict:
    return {"role": "tool", "tool_call_id": "call_0_0",
            "content": '{"error": "subtasks[3] requires \'assigned_to\'"}'}


class TestACompactionNeverOrphansAToolResult(unittest.TestCase):
    """The live defect."""

    def test_the_assistant_message_survives_with_its_tool_result(self) -> None:
        history = [
            {"role": "user", "content": "plan the job"},
            _assistant_with_a_huge_call(),
            _tool_result(),
        ]
        kept = _compact_history(history, max_chars=1000)
        roles = [str(m.get("role")) for m in kept]
        self.assertIn("assistant", roles,
                      "the assistant message that asked for the call must "
                      "survive the compaction")
        self.assertIn("tool", roles,
                      "the tool result must survive too")
        assistant_ids = [tc.get("id")
                         for m in kept if m.get("role") == "assistant"
                         for tc in (m.get("tool_calls") or [])]
        result_ids = [m.get("tool_call_id") for m in kept
                      if m.get("role") == "tool"]
        self.assertTrue(assistant_ids, "the kept assistant kept its call")
        self.assertTrue(result_ids, "the kept tool result kept its id")
        for rid in result_ids:
            self.assertIn(
                rid, assistant_ids,
                "every tool result must answer a tool call that is still "
                "in the context: %r is orphaned" % (rid,))

    def test_a_tool_result_never_ends_up_alone(self) -> None:
        """A tool result with no assistant before it is the shape the old
        compaction produced. The kept context must never start with one.

        v2.2.163. This test does NOT import the new grouping helper: a
        test that fails on an IMPORT proves nothing about the fix, and
        the old tree has no such name.
        """
        history = [
            {"role": "user", "content": "a"},
            _assistant_with_a_huge_call(),
            _tool_result(),
        ]
        kept = _compact_history(history, max_chars=100)
        self.assertNotEqual(
            str(kept[0].get("role")), "tool",
            "the kept context must not start with an orphaned tool result")

    def test_a_group_is_never_split(self) -> None:
        """An assistant message and the results that answer it travel
        together -- the rule the old docstring stated and the old code
        broke."""
        history = [
            {"role": "user", "content": "a"},
            {"role": "assistant", "content": "",
             "tool_calls": [{"id": "call_0_0", "type": "function",
                             "function": {"name": "x", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "call_0_0", "content": "r0"},
            {"role": "assistant", "content": "",
             "tool_calls": [{"id": "call_1_0", "type": "function",
                             "function": {"name": "y", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "call_1_0", "content": "r1"},
        ]
        for limit in (10, 40, 80, 120, 200, 400):
            kept = _compact_history(history, max_chars=limit)
            assistant_ids = [tc.get("id")
                             for m in kept if m.get("role") == "assistant"
                             for tc in (m.get("tool_calls") or [])]
            for m in kept:
                if m.get("role") == "tool":
                    self.assertIn(
                        m.get("tool_call_id"), assistant_ids,
                        "a tool result was orphaned at limit %d" % limit)

    def test_the_ceiling_is_still_a_ceiling(self) -> None:
        """The fix must not turn the compaction into a no-op."""
        history = [
            {"role": "user", "content": "x" * 5000},
            {"role": "assistant", "content": "",
             "tool_calls": [{"id": "call_0_0", "type": "function",
                             "function": {"name": "x", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "call_0_0", "content": "r"},
        ]
        kept = _compact_history(history, max_chars=1000)
        self.assertLess(
            _history_chars(kept), 6000,
            "the old, dropped messages must still be dropped")


class TestARefusedPlanNamesTheWayOut(unittest.TestCase):
    """A refusal that says how to fix it is a CORRECTION."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.task.transition(TaskState.IN_PROGRESS, by="kernel")
        self.store.save(self.task)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = "c1"
        for role in ("OWNER", "CEO", "COO", "Sales", "CFO", "Programmer", "QC"):
            self.bus.subscribe(role)
        self.ctx = ToolContext(
            role="COO", company_id="c1", bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=None)

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        self.tmp.cleanup()
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _plan(self, args: dict) -> dict:
        import asyncio
        from agentkernel.tools import _submit_plan
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_submit_plan.fn(args, self.ctx))
        finally:
            loop.close()

    def test_a_piece_without_a_role_names_the_roles(self) -> None:
        out = self._plan({"task_id": self.task.id, "subtasks": [
            {"title": "first", "assigned_to": "Programmer",
             "spec": {"output_path": f"jobs/{self.task.id}/index.html"}},
            {"title": "second", "spec": {"output_path": "x.md"}},
        ]})
        self.assertIn("error", out)
        self.assertTrue(out.get("correctable"),
                        "a piece with no role must be a CORRECTION: %r" % (out,))
        self.assertIn("assignable_roles", out,
                      "the correction must name the roles that exist")
        self.assertIn("Programmer", out.get("assignable_roles") or [],
                      "Programmer is staffed in this company")
        self.assertIn("note", out, "the correction must say what to do")

    def test_a_plan_with_every_role_still_lands(self) -> None:
        """The old case must not change."""
        out = self._plan({"task_id": self.task.id, "subtasks": [
            {"title": "first", "assigned_to": "Programmer",
             "spec": {"output_path": f"jobs/{self.task.id}/index.html"},
             "final": True},
        ]})
        self.assertTrue(out.get("submitted"), str(out)[:200])


if __name__ == "__main__":
    unittest.main()
