"""The hand-over depends on the FILES ON DISK, not on the model.

v3.9. THE LIVE DEFECT: the Tico Coffee landing page (task
``fd52ea79``), the revision piece ``bb885f64``, change request
``ba3edd28``.

The customer asked for ONE declaration: ``width: 100%`` on the
``.hero-cta`` rule in ``styles.css``. The worker made exactly that
change on disk -- with ``run_python``, a legitimate surgical edit --
and then never handed it to the QC. The turn ended at the tool cap,
the piece stayed ``running`` and the change request stayed ``working``
for ever. The change was correct and complete on disk the whole time.

WHY IT HAPPENED. The hand-over hung on the MODEL. The kernel only
handed a deliverable over from the ``write_file`` handler
(``tools.py``) or from the force-progress takeover, and the takeover
runs AFTER the turn's loop has ended. A worker that produced the
deliverable with any other tool, and did not itself call
``send_message(to="QC")``, left the piece running and the customer
with nothing.

WHAT THIS FILE PROVES. The kernel hands the deliverable over at the
END of the turn, from what is on disk -- and it does NOT do so when
the declared set is unfinished (the worker is told which files are
missing, by path), when the piece is already with the QC, or when the
role owns no deliverable at all.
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

# A set that HANGS TOGETHER: every class the page uses has a rule in
# the stylesheet and the page loads only files that are part of the
# deliverable. The reviewer is allowed to see this one.
INDEX_HTML = (
    '<html><body><div class="wrap">'
    '<h1 class="title">Tico</h1></div></body></html>'
)
STYLES_CSS = ".wrap { max-width: 1100px; }\n.title { font-size: 3rem; }"
APP_JS = "console.log('page');"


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


class _Harness:
    """A landing-page job whose deliverable is a SET of three files.

    The same shape the earlier set tests use: a temp data root, a REAL
    task store and a REAL bus, so the message the QC receives is the
    message the kernel really sends.
    """

    def __init__(self, tmp: str, role: str = "Programmer"):
        self.root = Path(tmp)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.role = role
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

    # -- the deliverable ------------------------------------------------
    def folder(self) -> Path:
        return (self.root / "companies" / self.cid / "workspace" / "jobs"
                / self.task.id)

    def path_of(self, name: str) -> str:
        return f"jobs/{self.task.id}/{name}"

    def put_on_disk(self, name: str, content: str) -> None:
        """Put a file on disk WITHOUT ``write_file``.

        This is the live shape: the worker made the change with
        ``run_python`` (a surgical edit), so the kernel never saw a
        ``write_file`` call -- but the bytes ARE there, which is what
        the deliverable contract is about.
        """
        folder = self.folder()
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(content, encoding="utf-8")

    def put_a_consistent_set(self) -> None:
        self.put_on_disk("index.html", INDEX_HTML)
        self.put_on_disk("styles.css", STYLES_CSS)
        self.put_on_disk("app.js", APP_JS)

    # -- the turn -------------------------------------------------------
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

    # -- what the kernel said -------------------------------------------
    def qc_messages(self) -> list[Message]:
        out: list[Message] = []
        while not self.qc_inbox.empty():
            out.append(self.qc_inbox.get_nowait())
        return out

    def worker_messages(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        while not self.worker_inbox.empty():
            msg = self.worker_inbox.get_nowait()
            if isinstance(msg.body, dict):
                out.append(msg.body)
        return out

    def worker_text(self) -> str:
        return " ".join(str(b.get("text") or "")
                        for b in self.worker_messages())

    def sub_state(self) -> str:
        cur = self.store.get_subtask(self.sub.id)
        state = getattr(cur, "state", "")
        return str(getattr(state, "value", state) or "")


class _HarnessCase(unittest.TestCase):
    """The shared set-up: a temp root, a real store, a real bus."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _Harness(self.tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self.tmp.cleanup()


class TestTheHandOverComesFromTheDisk(_HarnessCase):
    """THE FIX: the kernel hands the deliverable over without the model."""

    def test_the_qc_gets_the_deliverable_the_model_never_handed_over(self) -> None:
        """THE LIVE DEFECT: the change was on disk and nobody saw it.

        The worker wrote the set with ``run_python`` and never called
        ``send_message(to="QC")``. The reviewer must still get it.
        """
        self.h.put_a_consistent_set()
        client = _ScriptedModel([[]])       # the model says nothing at all
        self.h.run_turn(client)

        msgs = self.h.qc_messages()
        self.assertEqual(1, len(msgs),
                         f"the QC must receive exactly one hand-over: {msgs}")
        body = msgs[0].body
        self.assertEqual(self.h.path_of("index.html"),
                         str(body.get("deliverable_path") or ""),
                         f"the hand-over must point at the deliverable: {body}")
        self.assertEqual(MessageKind.REQUEST, msgs[0].kind,
                         "the reviewer must be asked to review")

    def test_the_piece_moves_to_in_qc(self) -> None:
        """The piece must not stay ``running`` while the work is done."""
        self.h.put_a_consistent_set()
        self.h.run_turn(_ScriptedModel([[]]))
        self.assertEqual("in_qc", self.h.sub_state(),
                         "the piece must move to IN_QC once the reviewer "
                         "has the files")

    def test_the_model_never_called_send_message(self) -> None:
        """The point of the test: the MODEL did not hand it over."""
        self.h.put_a_consistent_set()
        client = _ScriptedModel([[]])
        self.h.run_turn(client)
        self.assertEqual(1, client.calls,
                         "the model must have been asked exactly once")
        self.assertEqual(0, len(client.batches[0]),
                         "the model must not have called any tool -- it "
                         "never called send_message(to=\"QC\")")


class TestTheHandOverDoesNotFireWhenItMustNot(_HarnessCase):
    """The three cases where the kernel must keep its hands off."""

    def test_a_piece_already_with_the_qc_is_not_handed_over_twice(self) -> None:
        """The reviewer must not be asked to look at the same files twice."""
        self.h.put_a_consistent_set()
        self.h.sub.transition(SubtaskState.IN_QC, by="harness")
        self.h.sub.deliverable_path = self.h.path_of("index.html")
        self.h.store.save_subtask(self.h.sub)

        self.h.run_turn(_ScriptedModel([[]]))

        self.assertEqual([], self.h.qc_messages(),
                         "the QC must not be asked twice")
        self.assertEqual("in_qc", self.h.sub_state(),
                         "the piece must stay with the QC")

    def test_a_finished_piece_is_not_handed_over(self) -> None:
        """A piece the reviewer already ruled on is not sent back."""
        self.h.put_a_consistent_set()
        self.h.sub.transition(SubtaskState.IN_QC, by="harness")
        self.h.sub.transition(SubtaskState.PASSED, by="qc")
        self.h.store.save_subtask(self.h.sub)

        self.h.run_turn(_ScriptedModel([[]]))

        self.assertEqual([], self.h.qc_messages(),
                         "a settled piece must not be handed over again")
        self.assertEqual("passed", self.h.sub_state(),
                         "a settled piece must stay settled")

    def test_an_unfinished_set_is_not_handed_over(self) -> None:
        """The set is missing two files: the worker is told WHICH.

        This is the behaviour that must be preserved: the ask names the
        next file by path instead of the reviewer getting a broken page.
        """
        self.h.put_on_disk("index.html", INDEX_HTML)
        self.h.run_turn(_ScriptedModel([[]]))

        self.assertEqual([], self.h.qc_messages(),
                         "an unfinished set must not reach the reviewer")
        self.assertNotEqual("in_qc", self.h.sub_state(),
                            "an unfinished set must not move to IN_QC")
        text = self.h.worker_text()
        self.assertIn(self.h.path_of("styles.css"), text,
                      f"the worker must be told the next file by path: {text}")

    def test_a_role_that_owns_no_deliverable_does_not_hand_over(self) -> None:
        """The QC reviews; it does not produce files to review."""
        self.h.put_a_consistent_set()
        cfg = AgentConfig(
            role="QC", company_id=self.h.cid, system_prompt="reviewer",
            inbox=self.h.worker_inbox, preferred_model="mock",
            max_iterations=8,
            capabilities={"reasoning": ["mock-reasoning-v1"]},
        )
        agent = Agent(config=cfg, bus=self.h.bus, tasks=self.h.store,
                      meter=Meter(self.h.root / "meter.json"),
                      model_client=_ScriptedModel([[]]))
        event = Message.new(
            from_role="HARNESS", to_role="QC", kind=MessageKind.REQUEST,
            body={"subtask_id": self.h.sub.id, "task_id": self.h.task.id,
                  "spec": self.h.sub.spec},
            task_id=self.h.task.id, company_id=self.h.cid,
        )
        asyncio.run(agent.think_and_act(event))

        self.assertEqual([], self.h.qc_messages(),
                         "the QC must not hand a deliverable over to itself")
        self.assertNotEqual("in_qc", self.h.sub_state(),
                            "the QC must not move its own piece to IN_QC")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
