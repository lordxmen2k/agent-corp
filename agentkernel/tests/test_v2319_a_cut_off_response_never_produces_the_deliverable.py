"""A CUT-OFF RESPONSE MUST NEVER PRODUCE THE DELIVERABLE (v2.2.319).

Found LIVE on the customer's own job, measured on the deployed v2.2.318
build, 2026-11-22. The LumiGreet job
``44c4247c-b201-4c5f-aa68-6a773cb85135`` (Software Developer Corp
``b0882d0f5ac3``).

WHAT HAPPENED

Two of the thirty files the customer named do not compile. Measured in
the deployed container with the project's own typecheck::

    frontend/src/App.tsx(932,29): error TS1005: '</' expected.
    frontend/src/App.tsx(932,29): error TS1005: '}' expected.
    frontend/src/App.tsx(915,6): error TS17008: JSX element 'div' has no
      corresponding closing tag.
    tests/e2e/flows.spec.ts(968,81): error TS1005: '>' expected.

And the files say why, in their last lines::

    frontend/src/App.tsx        ...  value={token
    tests/e2e/flows.spec.ts     ...  const pwned = await page.evaluate(
                                      () => (window as unknown as
                                      Record<string,

Both stop in the middle of a LINE. The kernel wrote both.

**They were cut off.** The Programmer's ``write_file`` for the e2e spec
carried 35 648 bytes and the content stopped mid-expression -- and the
kernel's truncation guard did not fire, because the provider never said
the answer was cut off:

* the company's own log covers 00:47 to 10:45 and holds exactly ONE
  "cut off by the output limit" event, for a different call;
* the provider's OpenAI-compatible protocol ends every stream with a
  chunk carrying ``choices[0].finish_reason`` -- and
  ``model_client._minimax_stream_response`` leaves ``finish = ""`` when
  no chunk carries one, which the kernel reads as "not truncated".

So the kernel took a HALF answer for a whole one, wrote it, and the
package check -- which asks whether the file is THERE -- passed a broken
file to the customer. Nothing could see it.

THE RULE

A response the provider cut off does not produce the deliverable.

* The kernel now KNOWS: a stream that ends without a finish reason did
  not arrive whole.
* A cut-off response may not WRITE. v2.2.156 says "a call is not half a
  call" -- true for a READ (a half-read file is still the whole file),
  false for a WRITE (the arguments are exactly what the cut damaged).
  The write is REFUSED, and the refusal names the one thing to do.
* A long file is written in PARTS: the first part with ``write_file``,
  every part after it with ``write_file(..., append=true)``.

These tests fail on the old tree on the ASSERTION.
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
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

SET_FILES = ["index.html", "styles.css", "app.js"]


class _ScriptedModel:
    """A model that calls exactly the tools the test scripts.

    v2.2.319. It can be told that its FIRST answer is the way a provider
    answers when the connection died: with the call it was making, and NO
    finish reason -- which is what the kernel used to read as a finished
    answer. The answers after it are ordinary.
    """

    def __init__(self, batches: list[list[ToolCall]], cut_off: bool = False):
        self.batches = list(batches)
        self.cut_off = cut_off
        self.calls = 0

    async def call(self, *args: Any, **kwargs: Any) -> ModelResponse:
        batch = self.batches[self.calls] if self.calls < len(self.batches) else []
        first = self.calls == 0
        self.calls += 1
        return ModelResponse(
            text="",
            tool_calls=list(batch),
            usage=Usage(input_tokens=10, output_tokens=5),
            model="mock",
            finish_reason="incomplete" if (self.cut_off and first) else "stop",
        )


class _Harness:
    """A job whose deliverable is a SET of three files."""

    def __init__(self, tmp: str, role: str = "Programmer",
                 files: list[str] | None = None):
        self.root = Path(tmp)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.role = role
        self.files = list(files if files is not None else SET_FILES)
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        spec: dict[str, Any] = {
            "brief": "Build the landing page.",
            "output_path": f"jobs/{self.task.id}/{self.files[0]}",
            "deliverable_spec": {
                "required_files": list(self.files),
                "entry": self.files[0],
            },
        }
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to=role,
            title="Build the page", final=True, spec=spec)
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(self.sub)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = self.cid
        self.worker_inbox = self.bus.subscribe(role)
        self.qc_inbox = self.bus.subscribe("QC")

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    def folder(self) -> Path:
        return (self.root / "companies" / self.cid / "workspace" / "jobs"
                / self.task.id)

    def path_of(self, name: str) -> str:
        return f"jobs/{self.task.id}/{name}"

    def run_turn(self, client: _ScriptedModel) -> Agent:
        cfg = AgentConfig(
            role=self.role, company_id=self.cid, system_prompt="worker",
            inbox=self.worker_inbox, preferred_model="mock",
            max_iterations=8,
            capabilities={"reasoning": ["mock-reasoning-v1"]},
        )
        agent = Agent(config=cfg, bus=self.bus, tasks=self.store,
                      meter=Meter(self.root / "meter.json"),
                      model_client=client)
        event = Message.new(
            from_role="HARNESS", to_role=self.role, kind=MessageKind.REQUEST,
            body={"subtask_id": self.sub.id, "task_id": self.task.id,
                  "spec": self.sub.spec},
            task_id=self.task.id, company_id=self.cid,
        )
        asyncio.run(agent.think_and_act(event))
        return agent

    def worker_messages(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        while not self.worker_inbox.empty():
            msg = self.worker_inbox.get_nowait()
            if isinstance(msg.body, dict):
                out.append(msg.body)
        return out


def _history_text(agent: Agent) -> str:
    """Everything the MODEL was told in this turn."""
    out: list[str] = []
    for msg in agent.history or []:
        content = msg.get("content")
        if isinstance(content, str):
            out.append(content)
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict):
                    out.append(str(part.get("text") or ""))
                else:
                    out.append(str(part))
    return " ".join(out)


class TestTheKernelKnowsACutOffAnswer(unittest.TestCase):
    """v2.2.319. THE KERNEL CAN SEE IT NOW."""

    def test_an_incomplete_finish_reason_is_a_cut_off(self) -> None:
        from agentkernel.agent import _is_truncated
        from agentkernel.model_client import _is_truncated_response
        self.assertTrue(
            _is_truncated("incomplete"),
            "the kernel does not recognise a response the provider cut off")
        self.assertTrue(
            _is_truncated_response(ModelResponse(text="half an answer",
                                                 finish_reason="incomplete")),
            "the model client does not recognise an incomplete answer")
        self.assertFalse(
            _is_truncated("stop"),
            "a finished answer is not a cut-off answer")

    def test_a_stream_that_ends_without_a_finish_reason_is_cut_off(self) -> None:
        """THE FIX, where it happens: the provider's stream.

        The provider's OpenAI-compatible protocol ends every stream with a
        chunk carrying ``choices[0].finish_reason``. A stream that
        produced an answer and NO finish reason was cut off -- and the
        kernel used to read that as a finished answer.
        """
        import asyncio as _asyncio

        from agentkernel.model_client import RealModelClient

        class _FakeStream:
            def __init__(self, frames: list[Any]):
                self._frames = frames

            def __aiter__(self) -> Any:
                async def _gen() -> Any:
                    for frame in self._frames:
                        yield frame
                return _gen()

        class _FakeCompletions:
            def __init__(self, frames: list[Any]):
                self._frames = frames

            async def create(self, **kwargs: Any) -> Any:
                return _FakeStream(self._frames)

        class _FakeChat:
            def __init__(self, frames: list[Any]):
                self.completions = _FakeCompletions(frames)

        class _FakeClient:
            def __init__(self, frames: list[Any]):
                self.chat = _FakeChat(frames)

        frames = [
            {"model": "m", "choices": [{"delta": {"content": "half an "}}]},
            {"model": "m", "choices": [{"delta": {"content": "answer"}}]},
        ]
        client = RealModelClient()
        resp = _asyncio.run(client._minimax_stream_response(
            "m", {"messages": [], "model": "m"}, _FakeClient(frames)))
        self.assertEqual("incomplete", resp.finish_reason,
                         "a stream that ended without a finish reason was "
                         "read as a finished answer: %r" % (resp.finish_reason,))
        self.assertEqual("half an answer", resp.text)

    def test_a_stream_that_ends_with_a_finish_reason_is_finished(self) -> None:
        """The old case still works: a finished answer is finished."""
        import asyncio as _asyncio

        from agentkernel.model_client import RealModelClient

        class _FakeStream:
            def __init__(self, frames: list[Any]):
                self._frames = frames

            def __aiter__(self) -> Any:
                async def _gen() -> Any:
                    for frame in self._frames:
                        yield frame
                return _gen()

        class _FakeCompletions:
            def __init__(self, frames: list[Any]):
                self._frames = frames

            async def create(self, **kwargs: Any) -> Any:
                return _FakeStream(self._frames)

        class _FakeChat:
            def __init__(self, frames: list[Any]):
                self.completions = _FakeCompletions(frames)

        class _FakeClient:
            def __init__(self, frames: list[Any]):
                self.chat = _FakeChat(frames)

        frames = [
            {"model": "m", "choices": [{"delta": {"content": "a whole "}}]},
            {"model": "m", "choices": [{"delta": {"content": "answer"},
                                        "finish_reason": "stop"}]},
        ]
        client = RealModelClient()
        resp = _asyncio.run(client._minimax_stream_response(
            "m", {"messages": [], "model": "m"}, _FakeClient(frames)))
        self.assertEqual("stop", resp.finish_reason,
                         "a finished answer was read as cut off: %r"
                         % (resp.finish_reason,))


class TestACutOffResponseDoesNotProduceTheDeliverable(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _Harness(self._tmp.name)
        self.addCleanup(self.h.close)
        self.addCleanup(self._tmp.cleanup)

    def test_a_cut_off_write_does_not_produce_the_file(self) -> None:
        """THE FIX. The file the customer receives is never half a file."""
        rel = self.h.path_of("index.html")
        client = _ScriptedModel(
            [[ToolCall(name="write_file",
                       arguments={"path": rel,
                                  "content": "<html><body><div class=\"wrap\">"})]],
            cut_off=True)
        self.h.run_turn(client)
        on_disk = self.h.folder() / "index.html"
        self.assertFalse(
            on_disk.exists(),
            "the cut-off content was written to the customer's deliverable: "
            "%r" % (on_disk.read_text(encoding="utf-8")
                    if on_disk.exists() else "",))

    def test_the_worker_is_told_the_file_was_not_written(self) -> None:
        """A refusal that names a DIFFERENT action is a loop being bought
        (v2.2.142), so this one names the one thing to do."""
        rel = self.h.path_of("index.html")
        client = _ScriptedModel(
            [[ToolCall(name="write_file",
                       arguments={"path": rel, "content": "<html>cut"})]],
            cut_off=True)
        agent = self.h.run_turn(client)
        text = _history_text(agent)
        self.assertTrue(text, "the model was told nothing at all")
        self.assertIn("NOT written", text,
                      "the model was not told the file was not written: %r"
                      % (text,))
        self.assertIn(rel, text,
                      "the refusal does not name the path: %r" % (text,))
        self.assertIn("append", text,
                      "the refusal does not say how to write a long file: %r"
                      % (text,))

    def test_a_cut_off_read_still_works(self) -> None:
        """v2.2.156 stands: a call is not half a call, and a half-read
        file is still the whole file. Only a WRITE is refused."""
        self.h.folder().mkdir(parents=True, exist_ok=True)
        (self.h.folder() / "styles.css").write_text(
            ".wrap { max-width: 1100px; }", encoding="utf-8")
        client = _ScriptedModel(
            [[ToolCall(name="read_file",
                       arguments={"path": self.h.path_of("styles.css")})]],
            cut_off=True)
        agent = self.h.run_turn(client)
        text = _history_text(agent)
        self.assertNotIn("cut_off_by_the_provider", text,
                         "a read was refused as if it were a write: %r"
                         % (text[:400],))
        self.assertIn("styles.css", text,
                      "the cut-off read did not happen: %r" % (text[:400],))


class TestALongFileIsWrittenInParts(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _Harness(self._tmp.name)
        self.addCleanup(self.h.close)
        self.addCleanup(self._tmp.cleanup)

    def _write(self, path: str, content: str, append: bool = False) -> dict:
        from agentkernel.tools import ToolContext, _write_file
        ctx = ToolContext(
            role="Programmer", company_id=self.h.cid, bus=self.h.bus,
            tasks=self.h.store, state=None, meter=None,
            current_task_id=self.h.task.id,
            current_subtask_id=self.h.sub.id)
        args: dict[str, Any] = {"path": path, "content": content}
        if append:
            args["append"] = True
        return asyncio.run(_write_file.fn(args, ctx))

    def test_a_long_file_can_be_written_in_parts(self) -> None:
        """The action the refusal names has to EXIST."""
        rel = self.h.path_of("index.html")
        first = self._write(rel, "PART ONE\n")
        self.assertNotIn("error", first,
                         "the first part was refused: %r" % (first,))
        second = self._write(rel, "PART TWO\n", append=True)
        self.assertNotIn("error", second,
                         "the second part was refused: %r" % (second,))
        text = (self.h.folder() / "index.html").read_text(encoding="utf-8")
        self.assertEqual("PART ONE\nPART TWO\n", text,
                         "the parts did not join up: %r" % (text,))

    def test_an_append_is_not_a_way_around_the_contract(self) -> None:
        """The gates are the gates: an append is not a way past them."""
        out = self._write(self.h.path_of("elsewhere/secret.txt"), "x",
                          append=True)
        self.assertIn("error", out,
                      "an append wrote a file that is not the deliverable's: "
                      "%r" % (out,))
        self.assertFalse(
            (self.h.folder() / "elsewhere" / "secret.txt").exists(),
            "the file was written anyway: %r" % (out,))

    def test_an_append_never_hands_a_half_file_to_the_qc(self) -> None:
        """An append is by definition not the whole file, so the QC must
        not be given half of it."""
        rel = self.h.path_of("index.html")
        self._write(rel, "PART ONE\n")
        self.h.qc_inbox  # the QC's inbox
        out = self._write(rel, "PART TWO\n", append=True)
        self.assertTrue(out.get("appended"),
                        "the append was not reported as an append: %r"
                        % (out,))
        self.assertTrue(self.h.qc_inbox.empty(),
                        "the QC was handed a half-written file")


class TestTheOldCasesStillHold(unittest.TestCase):
    """A change that widens a feature must also prove the old case works."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _Harness(self._tmp.name, files=["index.html"])
        self.addCleanup(self.h.close)
        self.addCleanup(self._tmp.cleanup)

    def _write(self, path: str, content: str) -> dict:
        from agentkernel.tools import ToolContext, _write_file
        ctx = ToolContext(
            role="Programmer", company_id=self.h.cid, bus=self.h.bus,
            tasks=self.h.store, state=None, meter=None,
            current_task_id=self.h.task.id,
            current_subtask_id=self.h.sub.id)
        return asyncio.run(_write_file.fn(
            {"path": path, "content": content}, ctx))

    def test_a_normal_write_still_replaces_the_file(self) -> None:
        """The old case still works: a write replaces the file."""
        rel = self.h.path_of("index.html")
        self._write(rel, "FIRST\n")
        out = self._write(rel, "SECOND\n")
        self.assertNotIn("error", out, "the write was refused: %r" % (out,))
        text = (self.h.folder() / "index.html").read_text(encoding="utf-8")
        self.assertEqual("SECOND\n", text,
                         "the write did not replace the file: %r" % (text,))

    def test_a_normal_response_still_writes_the_file(self) -> None:
        """The old case still works: a finished answer's write lands."""
        rel = self.h.path_of("index.html")
        client = _ScriptedModel(
            [[ToolCall(name="write_file",
                       arguments={"path": rel, "content": "<html>whole</html>"})]])
        self.h.run_turn(client)
        on_disk = self.h.folder() / "index.html"
        self.assertTrue(on_disk.exists(),
                        "a finished answer's write did not land")
        self.assertEqual("<html>whole</html>",
                         on_disk.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
