"""A shipped job is final: the archive, the files, and the worker agree.

v2.2.71. Live job ``690829a3`` (Tico Coffee Roasters landing page) shipped
at 20:51:27 -- the CEO told the owner "Shipped: ... QC passed on all four
must-fixes". The Programmer's turn was still running, and it kept writing
until 20:54:52.

What that broke:

* ``styles.css`` was rewritten at 20:53:40 and ``app.js`` at 20:54:54 --
  AFTER the customer had been told the job shipped. The "settled file"
  guard refused ``index.html`` (it is the ENTRY, and the guard knew about
  the entry) and let the other two through, because a set has exactly one
  deliverable path and the guard only knew that one.
* The archive and the manifest were built at HAND-OFF (20:49:27). The
  worker then wrote a better draft of ``index.html`` at 20:50:58. The QC
  ruled on the NEW file, but the archive still held the OLD one: all three
  sha256 values in the manifest disagreed with the files on disk.

Three rules now hold:

* a worker whose subtask is SETTLED (the QC ruled on it, or it was
  replaced by a revision) ends its turn -- there is nothing left to do;
* the settled-file guard covers the whole declared SET, not just the
  entry;
* the package is rebuilt when the job SHIPS, so the archive always
  describes the files the customer is downloading.

These tests fail on the old code.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
import tempfile
import unittest
import zipfile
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


class _AlwaysWrites:
    """A model that only ever writes. It never stops on its own."""

    def __init__(self) -> None:
        self.calls = 0

    async def call(self, *args: Any, **kwargs: Any) -> ModelResponse:
        self.calls += 1
        return ModelResponse(
            text="",
            tool_calls=[ToolCall(name="write_file", arguments={
                "path": "index.html",
                "content": f"<html>draft {self.calls}</html>",
            })],
            usage=Usage(input_tokens=10, output_tokens=5),
            model="mock",
            finish_reason="stop",
        )


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class _Harness:
    """A landing-page job: index.html + styles.css + app.js."""

    def __init__(self, tmp: str):
        self.root = Path(tmp)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = self.cid
        self.task = Task.new("job", spec={"brief": "Build the page."},
                              created_by="OWNER")
        self.store.save(self.task)
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="Build the landing page", final=True,
            spec={
                "brief": "Build the page.",
                "output_path": f"jobs/{self.task.id}/index.html",
                "package_format": "zip",
                "deliverable_spec": {
                    "required_files": ["index.html", "styles.css", "app.js"],
                    "entry": "index.html",
                },
            },
        )
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(self.sub)
        self.folder = (self.root / "companies" / self.cid / "workspace"
                       / "jobs" / self.task.id)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.written: set = set()

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def write_set(self, version: int = 1) -> None:
        (self.folder / "index.html").write_text(
            f"<html><body><h1>Page {version}</h1></body></html>",
            encoding="utf-8")
        (self.folder / "styles.css").write_text(
            ".container { max-width: 1100px; }", encoding="utf-8")
        (self.folder / "app.js").write_text(
            "console.log('page %d');" % version, encoding="utf-8")

    def ctx(self, role: str = "Programmer") -> ToolContext:
        return ToolContext(
            role=role, company_id=self.cid, bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=self.sub.id, turn_written_paths=self.written,
        )

    def agent(self) -> tuple[Agent, _AlwaysWrites]:
        client = _AlwaysWrites()
        inbox = self.bus.subscribe("Programmer")
        cfg = AgentConfig(
            role="Programmer", company_id=self.cid, system_prompt="worker",
            inbox=inbox, preferred_model="mock", max_iterations=8,
            capabilities={"reasoning": ["mock-reasoning-v1"]},
        )
        agent = Agent(config=cfg, bus=self.bus, tasks=self.store,
                      meter=Meter(self.root / "meter.json"),
                      model_client=client)
        agent.current_task_id = self.task.id
        agent.current_subtask_id = self.sub.id
        return agent, client

    def event(self) -> Message:
        return Message.new(
            from_role="HARNESS", to_role="Programmer", kind=MessageKind.REQUEST,
            body={"subtask_id": self.sub.id, "task_id": self.task.id,
                  "spec": self.sub.spec},
            task_id=self.task.id, company_id=self.cid,
        )

    def manifest(self) -> dict[str, Any]:
        sidecar = self.folder / "deliverable.zip.manifest.json"
        return json.loads(sidecar.read_text(encoding="utf-8"))

    def archive(self) -> Path:
        return self.folder / "deliverable.zip"


class TestTheTurnEndsWhenTheSubtaskIsSettled(unittest.TestCase):
    """A worker whose subtask is settled has nothing left to do."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name)

    def tearDown(self):
        self.h.close()
        self._tmp.cleanup()

    def _settle(self, state: SubtaskState) -> None:
        self.h.sub.transition(state, by="QC")
        self.h.store.save_subtask(self.h.sub)

    def test_a_passed_subtask_ends_the_turn(self):
        self._settle(SubtaskState.PASSED)
        agent, client = self.h.agent()
        asyncio.run(agent.think_and_act(self.h.event()))
        self.assertEqual(0, client.calls,
                         "a worker whose subtask already passed must not "
                         "spend another model call on it")

    def test_a_failed_subtask_ends_the_turn(self):
        self._settle(SubtaskState.FAILED)
        agent, client = self.h.agent()
        asyncio.run(agent.think_and_act(self.h.event()))
        self.assertEqual(0, client.calls,
                         "a worker whose subtask was rejected must not keep "
                         "writing")

    def test_a_superseded_subtask_ends_the_turn(self):
        self._settle(SubtaskState.SUPERSEDED)
        agent, client = self.h.agent()
        asyncio.run(agent.think_and_act(self.h.event()))
        self.assertEqual(0, client.calls,
                         "a worker whose subtask was replaced must not keep "
                         "writing")

    def test_a_live_subtask_does_not_end_the_turn(self):
        """The rule must not fire on work that is still going."""
        agent, client = self.h.agent()
        asyncio.run(agent.think_and_act(self.h.event()))
        self.assertGreater(client.calls, 0,
                           "a worker whose subtask is still running must be "
                           "allowed to work")

    def test_an_agent_without_a_subtask_is_unaffected(self):
        """The CEO ships a task and THEN tells the owner it shipped."""
        agent, client = self.h.agent()
        agent.current_subtask_id = None
        asyncio.run(agent.think_and_act(self.h.event()))
        self.assertGreater(client.calls, 0,
                           "an agent with no subtask must not be stopped")

    def test_another_agents_settled_subtask_does_not_stop_this_one(self):
        """An agent adopts the subtask id from whatever event woke it.

        The CEO inherits the QC's subtask id from the QC's reply -- and
        that subtask is PASSED by then. If the rule were "is the subtask
        id I am holding settled?", the CEO would never ship.
        """
        self._settle(SubtaskState.PASSED)
        agent, client = self.h.agent()
        agent.config.role = "CEO"
        asyncio.run(agent.think_and_act(self.h.event()))
        self.assertGreater(client.calls, 0,
                           "an agent must not be stopped by a subtask that "
                           "belongs to somebody else")


class TestTheWholeSetIsFinal(unittest.TestCase):
    """A shipped SET cannot be rewritten -- not just its entry."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name)
        self.h.write_set(1)

    def tearDown(self):
        self.h.close()
        self._tmp.cleanup()

    def _write(self, path: str, content: str) -> dict:
        from agentkernel.tools import _write_file
        ctx = self.h.ctx()
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                _write_file.fn({"path": path, "content": content}, ctx))
        finally:
            loop.close()

    def _pass_the_subtask(self) -> None:
        self.h.sub.deliverable_path = f"jobs/{self.h.task.id}/index.html"
        self.h.sub.transition(SubtaskState.IN_QC, by="Programmer")
        self.h.sub.transition(SubtaskState.PASSED, by="QC")
        self.h.store.save_subtask(self.h.sub)

    def test_the_entry_cannot_be_overwritten(self):
        self._pass_the_subtask()
        out = self._write(f"jobs/{self.h.task.id}/index.html", "<html>new</html>")
        self.assertIn("refused", out, out)
        self.assertEqual("<html><body><h1>Page 1</h1></body></html>",
                         (self.h.folder / "index.html").read_text(encoding="utf-8"))

    def test_a_sibling_of_the_entry_cannot_be_overwritten(self):
        """styles.css is not the entry, and it shipped too.

        The live proof: the guard knew about index.html and let
        styles.css and app.js through, and the customer's archive stopped
        matching the files.
        """
        self._pass_the_subtask()
        out = self._write(f"jobs/{self.h.task.id}/styles.css", ".x { color: red; }")
        self.assertIn("refused", out, out)
        self.assertEqual(".container { max-width: 1100px; }",
                         (self.h.folder / "styles.css").read_text(encoding="utf-8"))

    def test_a_revision_may_still_rewrite_the_set(self):
        """A FAILED subtask's file is not final -- the revision writes it."""
        self.h.sub.transition(SubtaskState.FAILED, by="QC")
        self.h.store.save_subtask(self.h.sub)
        out = self._write(f"jobs/{self.h.task.id}/styles.css", ".x { color: red; }")
        self.assertNotIn("refused", out, out)


class TestThePackageMatchesTheFilesAtDelivery(unittest.TestCase):
    """The archive the customer downloads must BE the deliverable."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name)
        self.h.write_set(1)

    def tearDown(self):
        self.h.close()
        self._tmp.cleanup()

    def _build_the_stale_package(self) -> None:
        """What the hand-off does: pack the folder as it is right now."""
        from agentkernel import package as pkg
        pkg.package_directory(self.h.folder, self.h.archive(), "zip",
                              exclude=["deliverable.zip",
                                       "deliverable.zip.manifest.json"])

    def _deliver(self) -> dict:
        from agentkernel.tools import _update_task
        ctx = self.h.ctx("CEO")
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                _update_task.fn({"task_id": self.h.task.id,
                                 "status": "delivered"}, ctx))
        finally:
            loop.close()

    def _pass_the_subtask(self) -> None:
        self.h.sub.deliverable_path = f"jobs/{self.h.task.id}/index.html"
        self.h.sub.transition(SubtaskState.IN_QC, by="Programmer")
        self.h.sub.transition(SubtaskState.PASSED, by="QC")
        self.h.store.save_subtask(self.h.sub)

    def test_the_package_is_rebuilt_when_the_job_ships(self):
        """The live sequence, reproduced.

        The package is built at hand-off. The worker then writes a better
        draft. The QC rules on the NEW file. The job ships. The archive
        must describe the NEW file.
        """
        self._build_the_stale_package()
        # the worker finds a better draft AFTER the hand-off
        (self.h.folder / "index.html").write_text(
            "<html><body><h1>The better page</h1></body></html>",
            encoding="utf-8")
        self._pass_the_subtask()
        self.h.task.transition(TaskState.CEO_REVIEW, by="kernel")
        self.h.store.save(self.h.task)

        out = self._deliver()
        self.assertNotIn("error", out, out)

        manifest = self.h.manifest()
        listed = {f["path"]: f for f in manifest["files"]}
        self.assertIn("index.html", listed)
        on_disk = (self.h.folder / "index.html").read_bytes()
        self.assertEqual(
            hashlib.sha256(on_disk).hexdigest(), listed["index.html"]["sha256"],
            "the manifest must describe the file the customer downloads")

    def test_the_archive_contains_the_files_as_they_are(self):
        self._build_the_stale_package()
        (self.h.folder / "index.html").write_text(
            "<html><body><h1>The better page</h1></body></html>",
            encoding="utf-8")
        self._pass_the_subtask()
        self.h.task.transition(TaskState.CEO_REVIEW, by="kernel")
        self.h.store.save(self.h.task)
        self._deliver()

        self.assertTrue(self.h.archive().is_file(),
                        "the job must ship with an archive")
        with zipfile.ZipFile(self.h.archive()) as zf:
            self.assertIsNone(zf.testzip(), "the archive must be readable")
            inside = zf.read("index.html")
        on_disk = (self.h.folder / "index.html").read_bytes()
        self.assertEqual(
            on_disk, inside,
            "the archive must contain the file that is on disk, not the one "
            "that was there when the QC was called")


if __name__ == "__main__":
    unittest.main()
