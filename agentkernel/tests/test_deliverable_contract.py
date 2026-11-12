"""Regression tests: the deliverable contract is enforced by the kernel (v2.2.13).

Live failure on the six-job verification run, 2026-10-21. One job
(50d7dde7, the FlowSync landing page) reached DELIVERED with nothing
reviewed. The chain:

1. The worker's assignment was rendered into the prompt through
   ``_format_event``, which truncated the body at 4000 chars. The
   dispatch body is title + spec + subtask_id, and ``subtask_id`` was
   the LAST key, so it was exactly what got cut.

2. The worker reported "No subtask_id was included in the request
   payload" and called ``update_task`` on the PARENT task with
   status="delivered". The job shipped while the subtask was still
   "running" and QC had never seen the file.

3. The worker wrote the file and then tried to rewrite it. The
   write-once guard returned ``{"error": ...}``; four refused
   rewrites in a row tripped the stuck-on-errors guard and the worker's
   turn was force-stopped BEFORE it handed the file to QC.

4. Two other jobs wrote to the wrong file: the Bolt job wrote
   "deliverable.md" and the MiraTent job wrote
   "mirentent-translation.md" (a misspelling of "miratent"), both
   outside the path the plan pinned.

Fixes:

* The event body is no longer truncated at 4000 chars, and the
  dispatch body puts the ids FIRST so a truncated render still carries
  them.
* ``write_file`` writes to the PINNED output path.
* ``write_file`` hands the deliverable to QC itself, so the hand-off
  does not depend on the model making two more tool calls.
* The write-once refusal is not an error any more.
* A task may only be delivered once QC has passed every final
  subtask.
* The kernel resolves the subtask a message is about, so a worker (or
  the QC) that omits the subtask id still produces an attributable
  message.
"""
import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class _Harness:
    """A store + bus + task with one worker subtask."""

    def __init__(self, tmp: str, out_path: str = ""):
        self.store = TaskStore(Path(tmp) / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        # v2.2.44: the deliverable folder IS the task id.
        #
        # The kernel pins ``jobs/<parent id>/<declared filename>`` and
        # rewrites a bare filename to ``jobs/<current task id>/<file>``.
        # The old fixture used a literal "T-1" folder while the task id
        # was a generated uuid -- a world the kernel cannot produce, and
        # one in which a write into another job's folder went unnoticed.
        self.pinned_path = ""
        if out_path:
            self.pinned_path = f"jobs/{self.task.id}/{Path(out_path).name}"
            out_path = self.pinned_path
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Copywriter",
            title="Write the copy",
            spec={"output_path": out_path} if out_path else {},
            final=True,
        )
        self.store.save_subtask(self.sub)
        self.bus = MessageBus(Path(tmp) / "messages.jsonl")
        self.qc_q = self.bus.subscribe("QC")

    def ctx(self, role: str = "Copywriter") -> ToolContext:
        return ToolContext(
            role=role, company_id="c1", bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None,
            current_task_id=self.task.id,
            current_subtask_id=self.sub.id,
            turn_written_paths=set(),
        )


class TestEventIsNotTruncated(unittest.TestCase):
    def test_a_long_assignment_keeps_its_subtask_id(self) -> None:
        from agentkernel.agent import _format_event

        body = {
            "subtask_id": "sub-abc-123",
            "task_id": "task-xyz",
            "title": "Write the copy",
            "spec": {"brief": "x" * 20000, "requirements": ["y" * 2000]},
        }
        rendered = _format_event(Message.new(
            from_role="COO", to_role="Copywriter", kind=MessageKind.REQUEST,
            body=body, task_id="task-xyz",
        ))
        self.assertIn("sub-abc-123", rendered)
        self.assertIn("task-xyz", rendered)

    def test_the_dispatch_body_puts_the_ids_first(self) -> None:
        """Even a truncated render must carry the ids."""
        import ast
        import inspect

        from agentkernel import tools
        # v2.2.192. ONE PUBLISHER, ONE ASSIGNMENT.
        #
        # The plan used to build its own dispatch body, so this test
        # read BOTH publishers. There is ONE publisher now -- the
        # kernel's ``_dispatch`` -- and the plan calls it. The rule is
        # unchanged: the ids come before the bulky spec, so a truncated
        # render still carries them.
        for fn in (tools._dispatch,):
            src = inspect.getsource(fn)
            self.assertIn('"subtask_id": sub.id', src)
            # the ids must come before the bulky spec in the body dict.
            #
            # v2.2.118: the rule is the ORDER OF THE KEYS in the body
            # dict, so it is read off the parsed source and not off a
            # substring: the spec is no longer the raw ``sub.spec``
            # (the dispatch drops the kernel's own capture of the
            # original brief), and a source that mentions "spec" in a
            # comment must not be mistaken for the body.
            keys = None
            for node in ast.walk(ast.parse(src)):
                if not isinstance(node, ast.Dict):
                    continue
                names = [k.value for k in node.keys
                         if isinstance(k, ast.Constant)]
                if "subtask_id" in names and "spec" in names:
                    keys = names
                    break
            self.assertIsNotNone(
                keys, "the dispatch body must carry the ids and the spec")
            self.assertLess(keys.index("subtask_id"), keys.index("spec"),
                            "the ids must come before the bulky spec")
        # The plan must NOT build a body of its own any more: two
        # publishers meant two assignments, and the one the plan built
        # was missing the DRAFT the assignment promises.
        #
        # The test looks for the BODY -- a dict with both the subtask id
        # and the spec -- and not for the text of a key: the plan's own
        # record carries a subtask id too, and that has nothing to do
        # with the message.
        plan_src = inspect.getsource(tools._submit_plan.fn)
        for node in ast.walk(ast.parse(plan_src)):
            if not isinstance(node, ast.Dict):
                continue
            names = [k.value for k in node.keys
                     if isinstance(k, ast.Constant)]
            if "subtask_id" in names and "spec" in names:
                self.fail(
                    "the plan must dispatch through the ONE publisher, or "
                    "the worker gets an assignment without the draft it "
                    "was promised")


class TestPinnedOutputPath(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_the_file_lands_on_the_pinned_path(self) -> None:
        import os
        from unittest import mock

        h = _Harness(self.tmp.name, out_path="declared-name.md")
        try:
            with mock.patch.dict(os.environ, {"AGENT_CORP_DATA": self.tmp.name}):
                out = _write(h.ctx(), "some-other-name.md",
                             "# Title\n\n" + ("word " * 40))
            self.assertTrue(
                str(out["path"]).replace("\\", "/").endswith(
                    h.pinned_path),
                f"wrote to {out['path']}")
            self.assertIn("written_to_pinned_path", out)
        finally:
            h.bus.close()

    def test_no_pinned_path_means_no_rewrite(self) -> None:
        import os
        from unittest import mock

        h = _Harness(self.tmp.name)
        try:
            with mock.patch.dict(os.environ, {"AGENT_CORP_DATA": self.tmp.name}):
                out = _write(h.ctx(), "deliverable.md",
                             "# Title\n\n" + ("word " * 40))
            self.assertNotIn("written_to_pinned_path", out)
        finally:
            h.bus.close()


def _write(ctx, path: str, content: str) -> dict:
    from agentkernel.tools import _write_file
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(
            _write_file.fn({"path": path, "content": content}, ctx))
    finally:
        loop.close()


class TestKernelHandsOffToQc(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self.tmp.name, out_path="declared-name.md")

    def tearDown(self) -> None:
        self.h.bus.close()
        self.tmp.cleanup()

    def test_writing_the_deliverable_notifies_qc(self) -> None:
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {"AGENT_CORP_DATA": self.tmp.name}):
            out = _write(self.h.ctx(), self.h.pinned_path,
                         "# Title\n\n" + ("word " * 40))
        self.assertTrue(out.get("qc_notified"),
                        f"QC was not notified: {out}")
        self.assertFalse(self.h.qc_q.empty(),
                         "the QC inbox must hold the review request")
        msg = self.h.qc_q.get_nowait()
        self.assertEqual(msg.to_role, "QC")
        self.assertEqual(msg.body["subtask_id"], self.h.sub.id)
        self.assertEqual(msg.body["deliverable_path"], self.h.pinned_path)

    def test_the_subtask_is_marked_as_with_qc(self) -> None:
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {"AGENT_CORP_DATA": self.tmp.name}):
            _write(self.h.ctx(), self.h.pinned_path,
                   "# Title\n\n" + ("word " * 40))
        sub = self.h.store.get_subtask(self.h.sub.id)
        self.assertEqual(sub.state, SubtaskState.IN_QC)
        self.assertEqual(sub.deliverable_path, self.h.pinned_path)

    def test_a_second_write_is_refused_without_an_error(self) -> None:
        import os
        from unittest import mock

        ctx = self.h.ctx()
        with mock.patch.dict(os.environ, {"AGENT_CORP_DATA": self.tmp.name}):
            _write(ctx, self.h.pinned_path, "# Title\n\n" + ("word " * 40))
            out = _write(ctx, self.h.pinned_path, "# Title\n\n" + ("word " * 80))
        self.assertNotIn("error", out)
        self.assertTrue(out.get("already_written"))


class TestSubtaskAttribution(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self.tmp.name)

    def tearDown(self) -> None:
        self.h.bus.close()
        self.tmp.cleanup()

    def _send(self, role: str, to: str, kind: str, body: dict,
              current_subtask_id: str | None = None) -> dict:
        from agentkernel.tools import _send_message
        ctx = ToolContext(
            role=role, company_id="c1", bus=self.h.bus, tasks=self.h.store,
            state=_StubState(), meter=None, current_task_id=self.h.task.id,
            current_subtask_id=current_subtask_id,
        )
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                _send_message.fn({"to": to, "kind": kind, "body": body}, ctx))
        finally:
            loop.close()

    def test_a_worker_qc_request_without_a_subtask_id_is_attributed(self) -> None:
        self._send("Copywriter", "QC", "request", {"text": "ready for review"},
                   current_subtask_id=self.h.sub.id)
        msg = self.h.qc_q.get_nowait()
        self.assertEqual(msg.body["subtask_id"], self.h.sub.id)
        self.assertEqual(self.h.store.get_subtask(self.h.sub.id).state,
                         SubtaskState.IN_QC)

    def test_a_qc_verdict_without_a_subtask_id_is_attributed(self) -> None:
        self.h.sub.transition(SubtaskState.IN_QC, by="Copywriter")
        self.h.store.save_subtask(self.h.sub)
        self._send("QC", "CEO", "response",
                   {"verdict": "pass",
                    "notes": "the copy meets the brief"},
                   current_subtask_id=self.h.sub.id)
        self.assertEqual(self.h.store.get_subtask(self.h.sub.id).state,
                         SubtaskState.PASSED)


class TestDeliveryRequiresQc(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self.tmp.name)

    def tearDown(self) -> None:
        self.h.bus.close()
        self.tmp.cleanup()

    def _deliver(self, role: str = "CEO") -> dict:
        from agentkernel.tools import _update_task
        ctx = ToolContext(
            role=role, company_id="c1", bus=self.h.bus, tasks=self.h.store,
            state=_StubState(), meter=None, current_task_id=self.h.task.id,
        )
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                _update_task.fn({"task_id": self.h.task.id, "status": "delivered"},
                                 ctx))
        finally:
            loop.close()

    def test_a_running_subtask_blocks_delivery(self) -> None:
        out = self._deliver()
        self.assertIn("error", out)
        self.assertEqual(self.h.store.get(self.h.task.id).state, TaskState.SUBMITTED)

    def test_an_in_qc_subtask_blocks_delivery(self) -> None:
        self.h.sub.transition(SubtaskState.IN_QC, by="Copywriter")
        self.h.store.save_subtask(self.h.sub)
        out = self._deliver()
        self.assertIn("error", out)

    def test_delivery_is_allowed_once_qc_passed(self) -> None:
        self.h.sub.transition(SubtaskState.PASSED, by="QC")
        self.h.store.save_subtask(self.h.sub)
        out = self._deliver()
        self.assertNotIn("error", out)
        self.assertEqual(self.h.store.get(self.h.task.id).state, TaskState.DELIVERED)

    def test_a_task_with_no_subtasks_may_be_delivered(self) -> None:
        from agentkernel.tools import _update_task
        ctx = ToolContext(
            role="CEO", company_id="c1", bus=self.h.bus, tasks=self.h.store,
            state=_StubState(), meter=None, current_task_id=self.h.task.id,
        )
        # Remove the subtask entirely.
        self.h.store._subtasks.pop(self.h.sub.id, None)
        loop = asyncio.new_event_loop()
        try:
            out = loop.run_until_complete(
                _update_task.fn({"task_id": self.h.task.id, "status": "delivered"},
                                 ctx))
        finally:
            loop.close()
        self.assertNotIn("error", out)


if __name__ == "__main__":
    unittest.main()
