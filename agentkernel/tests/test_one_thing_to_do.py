"""ONE thing to do: the NEXT file, and the turn that ends on a loop.

v2.2.105. THE LIVE DEFECT: the landing-page job ``c2dc804d``.

The deliverable was a SET of three files -- ``index.html``,
``styles.css``, ``app.js``. The worker wrote ``index.html`` and then
wrote it AGAIN, three more times, and the kernel refused it three more
times. Every refusal was a whole document generation (a 6 KB HTML
page) spent on an action the kernel had already refused, and the two
files that were missing were never written.

Two things were wrong, and this file proves both are fixed:

1. the message never said WHICH file to write next, so the model picked
   the one it already had. The message now names ONE file -- the FIRST
   missing one, by path -- and the ``write_file`` refusal and the bus's
   ask are the SAME string, so they cannot drift;
2. a refusal the model REPEATS is not information. The second refusal
   of the same action ends the turn, so the next wake-up -- the queued
   missing-files message -- drives a DIFFERENT action.

The existing behaviour still holds: a re-draft of a file that is on disk
is still refused, the file on disk is still untouched, and a complete
set may still be rewritten.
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
from agentkernel.tools import ToolContext  # noqa: E402


SET_FILES = ["index.html", "styles.css", "app.js"]

# The two drafts. The second one is LONGER on purpose: a draft that is
# strictly WORSE than the one already on disk is parked as a sidecar
# instead of being refused, and this file is about the refusal.
FIRST_DRAFT = "FIRST DRAFT"
SECOND_DRAFT = "SECOND DRAFT, LONGER AND BETTER THAN THE FIRST ONE"
THIRD_DRAFT = "THIRD DRAFT, LONGER AGAIN AND STILL BETTER THAN THE FIRST ONE"


class _Stub:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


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


class _SetHarness:
    """A subtask whose deliverable is a SET of three files.

    v2.2.105. The same shape the earlier set tests use: a temp data
    root, a REAL task store and a REAL bus, so the message the worker
    reads is the message the kernel really sends.
    """

    def __init__(self, tmp: str):
        self.root = Path(tmp)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        spec: dict[str, Any] = {
            "brief": "Build the landing page.",
            "output_path": f"jobs/{self.task.id}/index.html",
            "deliverable_spec": {
                "required_files": list(SET_FILES),
                "entry": "index.html",
            },
        }
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="Build the page", final=True, spec=spec)
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(self.sub)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = self.cid
        self.worker_inbox = self.bus.subscribe("Programmer")
        self.written: set[str] = set()

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    def ctx(self, new_turn: bool = False) -> ToolContext:
        """The context of a TURN.

        ``new_turn`` gives the turn a fresh set of written paths, which
        is what a new turn gets: the "already written" rule is scoped
        to the turn, and the live re-drafts were spread over several
        turns.
        """
        if new_turn:
            self.written = set()
        return ToolContext(
            role="Programmer", company_id=self.cid, bus=self.bus,
            tasks=self.store, state=_Stub(), meter=None,
            current_task_id=self.task.id, current_subtask_id=self.sub.id,
            turn_written_paths=self.written,
        )

    def folder(self) -> Path:
        return (self.root / "companies" / self.cid / "workspace" / "jobs"
                / self.task.id)

    def path_of(self, name: str) -> str:
        return f"jobs/{self.task.id}/{name}"

    def put(self, name: str, content: str) -> None:
        """Put a file on disk, the way the worker's write_file does."""
        folder = self.folder()
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(content, encoding="utf-8")

    def on_disk(self, name: str) -> Path:
        return self.folder() / name

    def write(self, name: str, content: str = "x", *,
              new_turn: bool = False) -> dict[str, Any]:
        from agentkernel.tools import _write_file
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_write_file.fn(
                {"path": self.path_of(name), "content": content},
                self.ctx(new_turn=new_turn)))
        finally:
            loop.close()

    def worker_messages(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        while not self.worker_inbox.empty():
            msg = self.worker_inbox.get_nowait()
            if isinstance(msg.body, dict):
                out.append(msg.body)
        return out

    def ask_text(self) -> str:
        """Everything the kernel queued for the worker, as one text."""
        return " ".join(str(b.get("text") or "")
                        for b in self.worker_messages())


class _HarnessCase(unittest.TestCase):
    """The shared set-up: a temp root, a real store, a real bus."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _SetHarness(self.tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self.tmp.cleanup()


class TestTheMessageNamesOneFileAsTheAction(_HarnessCase):
    """D1: the message names ONE file, and it is the FIRST missing one."""

    def _the_ask(self) -> str:
        """Write the entry file, then read the ask the kernel queued.

        This is the live shape: the worker writes ``index.html``, the
        hand-off finds the set unfinished, and the kernel asks the
        worker for the files it still owes.
        """
        self.h.write("index.html", FIRST_DRAFT)
        return self.h.ask_text()

    def test_the_first_missing_file_is_the_action(self) -> None:
        text = self._the_ask()
        self.assertIn(f"THE NEXT FILE IS: {self.h.path_of('styles.css')}",
                      text,
                      f"the message must name the NEXT file: {text}")

    def test_the_message_never_says_write_the_file_again(self) -> None:
        """"The file" is the file the worker already has."""
        text = self._the_ask()
        self.assertNotIn("write the file again", text.lower(),
                         f"the worker was told to rewrite what it has: {text}")

    def test_the_message_never_calls_a_declared_file_an_outside_file(self) -> None:
        """A declared file that is missing is a file that does not exist YET."""
        text = self._the_ask()
        self.assertNotIn("not part of the deliverable", text,
                         f"a declared file was called an outside file: {text}")

    def test_the_rest_of_the_set_is_listed_after_that(self) -> None:
        """The other file is named -- but as what comes AFTER the action."""
        text = self._the_ask()
        self.assertIn(f"After that one is on disk: {self.h.path_of('app.js')}",
                      text,
                      f"the rest of the set must be named: {text}")

    def test_the_file_on_disk_is_named_as_done(self) -> None:
        """The model must not be able to pick the file it already wrote."""
        text = self._the_ask()
        self.assertIn(self.h.path_of("index.html"), text,
                      f"the file that is on disk must be named: {text}")


class TestTheRefusalIsTheSameMessage(_HarnessCase):
    """D3: the refusal is the prompt the model needs -- and it is the
    SAME prompt the bus's ask is, so the two cannot drift."""

    def _refusal(self) -> dict[str, Any]:
        self.h.write("index.html", FIRST_DRAFT)
        return self.h.write("index.html", SECOND_DRAFT, new_turn=True)

    def test_the_refusal_says_the_file_does_not_exist_yet(self) -> None:
        out = self._refusal()
        self.assertIn("does not exist yet", str(out.get("error") or ""),
                      f"the next file must be named as missing: {out}")

    def test_the_refusal_names_the_next_file_exactly(self) -> None:
        out = self._refusal()
        self.assertIn(f"THE NEXT FILE IS: {self.h.path_of('styles.css')}",
                      str(out.get("error") or ""),
                      f"the refusal must name the NEXT file: {out}")

    def test_the_refusal_says_the_file_on_disk_was_not_changed(self) -> None:
        out = self._refusal()
        self.assertIn("NOT changed", str(out.get("error") or ""),
                      f"the worker must know the file it has is intact: {out}")

    def test_the_refusal_and_the_ask_are_the_same_words(self) -> None:
        """ONE builder, so the two messages cannot drift."""
        self.h.write("index.html", FIRST_DRAFT)
        ask = self.h.ask_text()
        out = self.h.write("index.html", SECOND_DRAFT, new_turn=True)
        self.assertEqual(ask, str(out.get("error") or ""),
                         "the write refusal and the bus's ask must be the "
                         "same message")

    def test_the_same_turn_duplicate_write_says_the_next_file(self) -> None:
        """The OTHER refusal: the same file, drafted again in the same turn.

        It is the same trap as the cross-turn one -- "do not write this
        one again" is only half the message, and the half the model
        acted on was "write it again".
        """
        self.h.write("index.html", FIRST_DRAFT)
        out = self.h.write("index.html", SECOND_DRAFT)
        note = str(out.get("note") or "")
        self.assertTrue(out.get("already_written"),
                        f"the duplicate write must be refused: {out}")
        self.assertIn(f"THE NEXT FILE IS: {self.h.path_of('styles.css')}",
                      note,
                      f"the note must name the NEXT file: {note}")
        self.assertNotIn("write the file again", note.lower(),
                         f"the worker was told to rewrite what it has: {note}")


class TestARepeatedRefusalEndsTheTurn(_HarnessCase):
    """D2: a refusal the model REPEATS is not information."""

    def _run(self, client: _ScriptedModel) -> Agent:
        inbox = self.h.bus.subscribe("Programmer")
        cfg = AgentConfig(
            role="Programmer", company_id=self.h.cid, system_prompt="worker",
            inbox=inbox, preferred_model="mock", max_iterations=8,
            capabilities={"reasoning": ["mock-reasoning-v1"]},
        )
        agent = Agent(config=cfg, bus=self.h.bus, tasks=self.h.store,
                      meter=Meter(self.h.root / "meter.json"),
                      model_client=client)
        agent.current_task_id = self.h.task.id
        agent.current_subtask_id = self.h.sub.id
        event = Message.new(
            from_role="HARNESS", to_role="Programmer", kind=MessageKind.REQUEST,
            body={"subtask_id": self.h.sub.id, "task_id": self.h.task.id,
                  "spec": self.h.sub.spec},
            task_id=self.h.task.id, company_id=self.h.cid,
        )
        asyncio.run(agent.think_and_act(event))
        return agent

    def test_two_refusals_of_the_same_action_end_the_turn(self) -> None:
        """The live loop: the same write, refused, and refused again."""
        self.h.put("index.html", FIRST_DRAFT)
        client = _ScriptedModel([[
            ToolCall(name="write_file",
                     arguments={"path": self.h.path_of("index.html"),
                                "content": SECOND_DRAFT}),
            ToolCall(name="write_file",
                     arguments={"path": self.h.path_of("index.html"),
                                "content": SECOND_DRAFT}),
        ]])
        agent = self._run(client)
        self.assertTrue(agent._turn_stopped,
                        "the turn must end when the same action is refused "
                        "twice")
        self.assertEqual(
            f"the same action was refused twice "
            f"(write_file {self.h.path_of('index.html')})",
            str(agent._turn_stop_reason or ""),
            "the turn must say WHY it ended")
        self.assertEqual(1, client.calls,
                         "the turn must end at once -- every extra model "
                         "iteration is a whole document generation")

    def test_the_same_path_refused_again_with_new_content_ends_the_turn(self) -> None:
        """The live shape: the model REGENERATES the file every time.

        The repeat guard does not fire here (the arguments differ, so it
        is not "the same call 3x in a row"), and neither did the
        4-consecutive-errors tripwire, because a refusal is not always
        an error. The action is the PATH, and the path is the same.
        """
        self.h.put("index.html", FIRST_DRAFT)
        client = _ScriptedModel([
            [ToolCall(name="write_file",
                      arguments={"path": self.h.path_of("index.html"),
                                 "content": SECOND_DRAFT})],
            [ToolCall(name="write_file",
                      arguments={"path": self.h.path_of("index.html"),
                                 "content": THIRD_DRAFT})],
        ])
        agent = self._run(client)
        self.assertTrue(agent._turn_stopped,
                        "the turn must end when the same PATH is refused "
                        "again")
        self.assertEqual(
            f"the same action was refused twice "
            f"(write_file {self.h.path_of('index.html')})",
            str(agent._turn_stop_reason or ""),
            "the turn must say WHY it ended")

    def test_the_log_says_why_the_turn_ended(self) -> None:
        """A turn that ends has to say so where a human can read it."""
        self.h.put("index.html", FIRST_DRAFT)
        client = _ScriptedModel([[
            ToolCall(name="write_file",
                     arguments={"path": self.h.path_of("index.html"),
                                "content": SECOND_DRAFT}),
            ToolCall(name="write_file",
                     arguments={"path": self.h.path_of("index.html"),
                                "content": SECOND_DRAFT}),
        ]])
        with self.assertLogs("agentkernel", level="WARNING") as caught:
            self._run(client)
        text = "\n".join(caught.output)
        self.assertIn(
            f"turn ended after stop reason: the same action was refused "
            f"twice (write_file {self.h.path_of('index.html')}) "
            f"(Programmer)",
            text,
            f"the log must say why the turn ended: {text}")

    def test_one_refusal_does_not_end_the_turn(self) -> None:
        """One correction is a correction, not a loop."""
        self.h.put("index.html", FIRST_DRAFT)
        client = _ScriptedModel([
            [ToolCall(name="write_file",
                      arguments={"path": self.h.path_of("index.html"),
                                 "content": SECOND_DRAFT})],
            [ToolCall(name="write_file",
                      arguments={"path": self.h.path_of("styles.css"),
                                 "content": "body { color: #2b1b12; }"})],
        ])
        agent = self._run(client)
        self.assertTrue(self.h.on_disk("styles.css").is_file(),
                        "the turn must go on after the FIRST refusal")
        self.assertNotIn("refused twice", str(agent._turn_stop_reason or ""),
                         "one refusal must not end the turn")

    def test_a_refusal_of_a_different_action_does_not_end_the_turn(self) -> None:
        """Two files refused, TWO DIFFERENT actions: the turn goes on.

        A worker that writes the stylesheet after being refused for the
        page is making progress, and the count is per action.
        """
        self.h.put("index.html", FIRST_DRAFT)
        self.h.put("styles.css", "body { color: #2b1b12; }")
        client = _ScriptedModel([[
            ToolCall(name="write_file",
                     arguments={"path": self.h.path_of("index.html"),
                                "content": SECOND_DRAFT}),
            ToolCall(name="write_file",
                     arguments={"path": self.h.path_of("styles.css"),
                                "content": "body { color: #000; } /* v2 */"}),
        ]])
        agent = self._run(client)
        self.assertNotIn("refused twice", str(agent._turn_stop_reason or ""),
                         "two refusals of two DIFFERENT actions are not a "
                         "loop")
        self.assertGreaterEqual(client.calls, 2,
                                "the turn must go on after a refusal")


class TestTheExistingBehaviourStillHolds(_HarnessCase):
    """The rules the kernel already had must not have moved."""

    def test_a_redraft_of_a_file_on_disk_is_still_refused(self) -> None:
        self.h.write("index.html", FIRST_DRAFT)
        out = self.h.write("index.html", SECOND_DRAFT, new_turn=True)
        self.assertEqual("redraft_while_set_incomplete", out.get("refused"),
                         f"the re-draft was not refused: {out}")

    def test_the_file_on_disk_is_untouched(self) -> None:
        self.h.write("index.html", FIRST_DRAFT)
        before = self.h.on_disk("index.html").read_bytes()
        self.h.write("index.html", SECOND_DRAFT, new_turn=True)
        self.assertEqual(before, self.h.on_disk("index.html").read_bytes(),
                         "the file on disk must not change")

    def test_writing_a_file_that_is_still_missing_is_still_allowed(self) -> None:
        """The refusal must not stop the worker from finishing."""
        self.h.write("index.html", FIRST_DRAFT)
        out = self.h.write("app.js", "console.log('Tico');", new_turn=True)
        self.assertNotEqual("redraft_while_set_incomplete",
                             out.get("refused"))
        self.assertTrue(self.h.on_disk("app.js").is_file())

    def test_a_complete_set_may_still_be_rewritten(self) -> None:
        """A revision worker must still be able to rewrite a delivered file."""
        self.h.write("index.html", FIRST_DRAFT)
        self.h.write("styles.css", "body { color: #2b1b12; }")
        self.h.write("app.js", "console.log('Tico');")
        out = self.h.write("index.html", SECOND_DRAFT, new_turn=True)
        self.assertNotEqual("redraft_while_set_incomplete",
                             out.get("refused"),
                             f"a complete set must still be re-draftable: {out}")
        self.assertEqual(SECOND_DRAFT,
                         self.h.on_disk("index.html").read_text(
                             encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
