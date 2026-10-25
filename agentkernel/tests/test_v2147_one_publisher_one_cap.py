"""v2.2.147: ONE PUBLISHER, ONE CAP, AND THE CAP SURVIVES A RESTART.

THE LIVE DEFECT
---------------
v2.2.146 shipped a cap on the "which file is owed" ask: three asks per
FILE, counted on the JOB. The live stress run on the deployed v2.2.146
build showed the cap was real -- the Tico Coffee brew calculator shipped
its three files and scored 1.000 -- and then showed it was the WRONG
ask.

There are TWO publishers of that message:

* the AGENT's force-progress gate (``agent.py``), which publishes to
  itself when a turn ends with the set unfinished; and
* the BUS (``bus.py``), whose ``request_incomplete_set`` publishes the
  same words to the worker.

v2.2.146 capped the AGENT's copy. The BUS's copy had only
``MAX_SET_ASKS`` -- a per-subtask counter held **in memory** on the bus
instance -- and the bus is recreated, so the counter RESET.

The live proof is the old job's own message log (task ``1ae2a1bb``):
**1,311 bus asks**, every one of them naming the same impossible path:

    jobs/1ae2a1bb-.../index.html and jobs/1ae2a1bb-.../app.js (plus a
    work report at work/1ae2a1bb/app-build.md). The page must open and
    work by double-clicking index.html from disk (file://)

``MAX_SET_ASKS`` is 5. The counter reset 262 times, and the runaway was
never bounded. The v2.2.146 run stopped because the worker finally
wrote the file -- NOT because the cap stopped the ask.

THE RULE
--------
* **ONE publisher.** The bus publishes the ask; the agent's gate
  delegates to it. The worker is told one thing, once.
* **ONE counter, on the JOB.** A cap that resets when a process
  restarts is not a cap.
* **Counted per FILE, per ROUND.** The turn is the unit of work: the
  live job got five messages and only three rounds, so a counter that
  counted messages charged the worker twice for one instruction.

These tests fail on the pre-fix tree (v2.2.146).
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "agentkernel"))

from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.meter import Meter  # noqa: E402
from agentkernel.model_client import RealModelClient  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

PARENT_BRIEF = (
    "Build the Tico Coffee brew calculator.\n"
    "\n"
    "Deliverable contract:\n"
    "  files: index.html, styles.css, app.js\n"
    "  entry: index.html\n"
    "  contains: Calculate, Brew ratio, Dose, Water, Brew time, Grind\n"
    "  package: zip\n"
)

try:
    from agentkernel.agent import _SET_NUDGE_MAX  # noqa: E402
except ImportError:  # pragma: no cover - the pre-v2.2.147 tree
    _SET_NUDGE_MAX = 3


class _SetJob:
    """A job whose deliverable is a SET of three files."""

    def __init__(self, tmp: str):
        self.root = Path(tmp)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("the brew calculator", spec={}, created_by="test")
        self.store.save(self.task)
        spec: dict[str, Any] = {
            "brief": PARENT_BRIEF,
            "output_path": f"jobs/{self.task.id}/index.html",
            "deliverable_spec": {
                "required_files": ["index.html", "styles.css", "app.js"],
                "entry": "index.html",
            },
        }
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="Build the page", final=True, spec=spec)
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(self.sub)
        self.bus = self.new_bus()
        self.worker_inbox = self.bus.subscribe("Programmer")

    def new_bus(self) -> MessageBus:
        """A FRESH bus on the same data.

        This is the point of the test: the bus is recreated, so a
        counter held in the bus's memory starts again from zero.
        """
        bus = MessageBus(self.root / "messages.jsonl")
        bus.set_task_store(self.store)
        bus.set_task_lookup(self.store.get)
        bus._company_id = self.cid
        return bus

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

    def put(self, name: str, content: str) -> None:
        self.folder().mkdir(parents=True, exist_ok=True)
        (self.folder() / name).write_text(content, encoding="utf-8")

    def agent(self) -> Agent:
        cfg = AgentConfig(
            role="Programmer",
            company_id=self.cid,
            system_prompt="test",
            inbox=asyncio.Queue(),
            model_chain=[],
            thinking_mode_override="off",
            max_tool_calls_per_turn=8,
            max_iterations=8,
            preferred_model="MiniMax-M3",
        )
        agent = Agent(
            config=cfg,
            bus=self.bus,
            tasks=self.store,
            meter=Meter(self.root / "meter.json"),
            model_client=RealModelClient(),
        )
        agent.current_task_id = self.task.id
        agent.current_subtask_id = self.sub.id
        return agent

    def event(self) -> Message:
        return Message.new(
            from_role="OWNER", to_role="Programmer", kind=MessageKind.REQUEST,
            body={"text": "build it", "task_id": self.task.id,
                  "subtask_id": self.sub.id},
            task_id=self.task.id, company_id=self.cid,
        )

    def asks(self) -> list[str]:
        """Every ask the kernel sent to the worker."""
        out: list[str] = []
        while not self.worker_inbox.empty():
            msg = self.worker_inbox.get_nowait()
            body = msg.body if isinstance(msg.body, dict) else {}
            text = str(body.get("text") or "")
            if "is a SET of" in text:
                out.append(text)
        return out

    def ask_bodies(self) -> list[dict[str, Any]]:
        """The bodies of every ask the kernel sent to the worker."""
        out: list[dict[str, Any]] = []
        while not self.worker_inbox.empty():
            msg = self.worker_inbox.get_nowait()
            body = msg.body if isinstance(msg.body, dict) else {}
            if "is a SET of" in str(body.get("text") or ""):
                out.append(body)
        return out

    def nudge_notes(self) -> list[dict[str, Any]]:
        task = self.store.get(self.task.id)
        return [n for n in (getattr(task, "notes", None) or [])
                if isinstance(n, dict) and n.get("kind") == "set_nudge"]


class TestTheRunawayIsBounded(unittest.TestCase):
    """THE defect: the cap must survive the bus being recreated."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.job = _SetJob(self.tmp.name)
        self.addCleanup(self.job.close)
        # The declared set is read from the DISK, so the two files that
        # are written are the two that are not missing.
        self.job.put("index.html", "<html></html>")
        self.job.put("styles.css", "body{}")

    def _ask_with_a_fresh_bus(self, missing: list[str],
                              round_id: str | None = None) -> bool:
        """Ask for the missing files over a bus that did not exist before.

        The bus is recreated every round, exactly as it is in the running
        company: a counter that lives in the bus's memory starts again
        from zero, and only a counter on the JOB survives.
        """
        bus = self.job.new_bus()
        try:
            return asyncio.run(bus.request_incomplete_set(
                self.job.task.id, self.job.sub, missing, round_id=round_id))
        except TypeError:
            # The pre-v2.2.147 tree has no round: the ask is made the
            # old way, so the old behaviour is what gets measured.
            return asyncio.run(bus.request_incomplete_set(
                self.job.task.id, self.job.sub, missing))
        finally:
            try:
                bus.close()
            except Exception:  # noqa: BLE001
                pass

    def test_the_ask_stops_when_the_bus_is_recreated(self) -> None:
        """THE runaway. A cap that resets is not a cap.

        On the pre-fix tree this asked 20 times and never stopped: the
        in-memory ``MAX_SET_ASKS`` was 5, and it reset every round.
        """
        asked = 0
        for _ in range(20):
            if self._ask_with_a_fresh_bus(["app.js"]):
                asked += 1
        self.assertLessEqual(
            asked, _SET_NUDGE_MAX,
            f"the kernel asked {asked} time(s) for a file the worker never "
            f"produced; the cap is {_SET_NUDGE_MAX} per file and it must "
            f"survive the bus being recreated",
        )

    def test_the_count_lives_on_the_job(self) -> None:
        """The counter is on the JOB, not in the bus's memory."""
        self._ask_with_a_fresh_bus(["app.js"])
        notes = self.job.nudge_notes()
        self.assertEqual(len(notes), 1,
                         f"the ask was not counted on the job: {notes}")
        self.assertIn("app.js", str(notes[0].get("file") or ""),
                      f"the ask was counted against the wrong file: {notes}")

    def test_the_cap_is_per_file(self) -> None:
        """A set of two missing files needs one ask per file.

        A cap that counted ASKS would fail every legitimate multi-file
        deliverable -- so this is the case the cap must NOT catch.
        """
        # A FOURTH declared file: the cap is per FILE, so the ask moves
        # on to it once the first one has been asked for too often.
        self.job.sub.spec["deliverable_spec"] = {
            "required_files": ["index.html", "styles.css", "app.js", "extra.md"],
            "entry": "index.html",
        }
        self.job.store.save_subtask(self.job.sub)
        asked = 0
        for _ in range(_SET_NUDGE_MAX + 1):
            if self._ask_with_a_fresh_bus(["app.js", "extra.md"]):
                asked += 1
        self.assertGreater(
            asked, _SET_NUDGE_MAX,
            "the cap counted asks instead of files: a two-file set was "
            "given one ask per FILE, not one ask in total",
        )
        files = {str(n.get("file") or "") for n in self.job.nudge_notes()}
        self.assertTrue(
            any(f.endswith("app.js") for f in files)
            and any(f.endswith("extra.md") for f in files),
            f"the ask did not move on to the second file: {files}",
        )

    def test_two_publishers_in_one_round_count_once(self) -> None:
        """The agent and the bus fire in the SAME turn.

        The live job received five messages for two files and only three
        rounds, so a counter that counted messages charged the worker
        twice for one instruction. One ask per FILE per ROUND counts
        once.
        """
        first = self._ask_with_a_fresh_bus(["app.js"], round_id="round-1")
        second = self._ask_with_a_fresh_bus(["app.js"], round_id="round-1")
        self.assertTrue(first, "the first ask in the round was not sent")
        self.assertFalse(
            second,
            "the second publisher in the same round sent the same ask "
            "again -- the worker is charged twice for one instruction",
        )
        notes = self.job.nudge_notes()
        self.assertEqual(
            len(notes), 1,
            f"one round, one ask, one count -- got {len(notes)}: {notes}",
        )

    def test_a_later_round_may_ask_again(self) -> None:
        """The old case: a LATER round is a different ask.

        The cap is per round, so the next turn may ask again -- that is
        what the wake-up is for.
        """
        first = self._ask_with_a_fresh_bus(["app.js"], round_id="round-1")
        second = self._ask_with_a_fresh_bus(["app.js"], round_id="round-2")
        self.assertTrue(first, "the first ask in the round was not sent")
        self.assertTrue(second, "a later round was not allowed to ask")
        self.assertEqual(
            len(self.job.nudge_notes()), 2,
            "two rounds, two asks, two counts",
        )

    def test_the_ask_names_the_file_that_is_really_missing(self) -> None:
        """The STATE is what is true, not what the caller believes.

        The declared set is read from the DISK. A caller that believes
        wrong must not make the kernel ask for a file that is already
        there -- and it must not make it ask for nothing either.
        """
        # The caller names a file that is NOT the missing one.
        asked = self._ask_with_a_fresh_bus(["not-the-file.md"])
        self.assertTrue(asked, "the ask for the really-missing file was not sent")
        notes = self.job.nudge_notes()
        self.assertEqual(len(notes), 1,
                         f"the ask was not counted once: {notes}")
        self.assertIn(
            "app.js", str(notes[0].get("file") or ""),
            f"the ask was counted against the wrong file: {notes}",
        )

    def test_a_complete_set_is_not_asked_about(self) -> None:
        """The old case: when the set is COMPLETE there is no ask.

        The declared set says nothing is missing, so the kernel must not
        ask -- whatever the caller believes.
        """
        self.job.put("app.js", "console.log(1)")
        asked = self._ask_with_a_fresh_bus(["app.js"])
        self.assertFalse(asked,
                         "the kernel asked about a set that is complete")
        self.assertEqual(
            self.job.nudge_notes(), [],
            "an ask about a complete set was counted on the job",
        )


class TestOnePublisher(unittest.TestCase):
    """The worker is told ONE thing, once."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.job = _SetJob(self.tmp.name)
        self.addCleanup(self.job.close)
        self.job.put("index.html", "<html></html>")
        self.job.put("styles.css", "body{}")

    def test_the_agent_and_the_bus_send_one_ask(self) -> None:
        """The agent's gate delegates to the bus; the worker sees one ask.

        On the pre-fix tree the worker got TWO messages for the same
        missing file in the same turn: the agent's own publish and the
        bus's.
        """
        agent = self.job.agent()
        asyncio.run(agent._hand_off_code_deliverable(self.job.event()))
        asks = self.job.asks()
        self.assertEqual(
            len(asks), 1,
            f"the worker was told {len(asks)} time(s) about the same set: "
            f"{asks}",
        )
        self.assertIn("app.js", asks[0],
                      f"the ask did not name the missing file: {asks[0]}")

    def test_the_agent_still_counts_the_ask_on_the_job(self) -> None:
        """The counter did not move to the bus and leave the job behind."""
        agent = self.job.agent()
        asyncio.run(agent._hand_off_code_deliverable(self.job.event()))
        notes = self.job.nudge_notes()
        self.assertEqual(len(notes), 1,
                         f"the ask was not counted on the job: {notes}")
        self.assertIn("app.js", str(notes[0].get("file") or ""),
                      f"the ask was counted against the wrong file: {notes}")

    def test_the_ask_the_worker_reads_is_the_buss(self) -> None:
        """ONE publisher: the bus's, not the agent's own copy.

        The bus's ask carries the set it is about (``missing_files`` and
        ``missing_paths``); the agent's own publish carried only the
        text. On the pre-fix tree the worker read the AGENT's copy, and
        the bus published a second one beside it -- the live job's five
        messages for two files.
        """
        agent = self.job.agent()
        asyncio.run(agent._hand_off_code_deliverable(self.job.event()))
        bodies = self.job.ask_bodies()
        self.assertEqual(len(bodies), 1,
                         f"the worker was told {len(bodies)} time(s): {bodies}")
        self.assertIn(
            "missing_files", bodies[0],
            "the ask the worker read was the agent's own publish, not the "
            "bus's -- there are two publishers of one instruction",
        )

    def test_a_complete_set_is_still_handed_over(self) -> None:
        """The old case: a finished set is not asked about."""
        self.job.put("app.js", "console.log(1)")
        agent = self.job.agent()
        handed = asyncio.run(
            agent._hand_off_code_deliverable(self.job.event()))
        self.assertTrue(handed, "a complete set was not handed over")
        self.assertEqual(self.job.asks(), [],
                         "a complete set was still asked about")


if __name__ == "__main__":
    unittest.main()
