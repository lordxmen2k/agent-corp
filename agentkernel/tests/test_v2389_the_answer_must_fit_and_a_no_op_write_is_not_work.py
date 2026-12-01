"""THE ANSWER MUST FIT, AND A WRITE THAT CHANGES NOTHING IS NOT WORK (v2.2.389).

Found LIVE, 2026-12-01, on the operator's own Northwind Labs job
(``48f3ba8f``), round 3, measured on the deployed v2.2.387 build.

THE DEFECT
----------

The customer's change request (version 7) asked for ONE thing: the data
layer reads Yahoo's price one level too high. The crew was dispatched,
and the turn died like this::

    23:23:09  the revision piece a0eaeae8 is dispatched
    23:25:56  Engineer: the model response was cut off by the output
              token limit (truncation 1)
    23:25:56  Engineer: the answer was cut off (the provider reasoned:
              8847 tokens); the reasoning goes so the answer has room
              to land
    23:26:13  qc hand-over REFUSED for 48f3ba8f: the file at
              jobs/48f3ba8f/data/fetcher.py is the version the QC
              REJECTED (content hash 889b7f5b...)
    23:26:14  hand-off on disk REFUSED and CAPPED: the worker did not
              redo the work the QC asked for after 3 refusals -- failing
              the piece and ENDING this file's rework: it is not planned
              again
    23:26:15  auto-deliver: task 48f3ba8f has all 7 deliverable file(s)
              on disk ... Auto-delivering (kernel crutch).

Measured afterwards: the write the Engineer made was **3,741 bytes with
the sha256 the file already had**. The previous draft, sent back
unchanged.

TWO RULES WERE WRONG

1. **THE ROOM LADDER STARTED AT ZERO ON EVERY TURN.** The kernel
   REMEMBERS what this model's reasoning cost
   (``context_budget.provider_reasoning_tokens``) -- and it never READ
   it. So the first answer of every turn was asked with the FULL
   reasoning room, and a model that reasons 8,847 tokens was cut off
   before it got to the call. Every turn, the same way.
2. **A WRITE THAT CHANGES NOTHING WAS ALLOWED TO LAND.** The kernel
   wrote the previous draft back over the file, and only discovered the
   truth at the hand-over -- where the refusal was CHARGED to the
   file's refusal budget, and the third one ENDED the file's rework.
   And because the file had "moved", the failed piece stopped holding
   the job -- so the crutch SHIPPED the broken file to the customer.

THE RULE
--------

* **THE LADDER STARTS WHERE THE PROVIDER LEFT IT.** When the provider
  has been SEEN to reason, the reasoning goes from the FIRST answer.
* **A WRITE THAT CHANGES NOTHING IS REFUSED AT THE WRITE**, where the
  worker can still be told what to do -- and the file on disk does not
  move, so the rejected bytes keep holding the job and the job cannot
  ship them.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import context_budget  # noqa: E402
from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.meter import Meter  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext, _file_content_hash  # noqa: E402

MODEL = "custom:ternary-bonsai-2.5-27b"

#: What the provider said it spent thinking, measured on the live job.
REASONING_TOKENS = 8847

#: The file the customer's change was about.
THE_FILE = "data/fetcher.py"

#: The bytes on disk when the crew was dispatched -- the version the QC
#: rejected.
THE_REJECTED = (
    '"""Yahoo Finance quote data layer."""\n'
    "\n"
    "def _extract_quote(payload):\n"
    "    meta = (payload.get('chart') or {}).get('result', [None])[0] or {}\n"
    "    return {'price': meta.get('regularMarketPrice')}\n"
)

#: The note the QC wrote about that file: it names a defect, and it is
#: about THIS file.
THE_REJECTION = (
    "the data layer reads the price one level too high: the price is "
    "under chart.result[0].meta, and data/fetcher.py reads it from "
    "chart.result[0] instead"
)


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict] = []


class _Company(unittest.TestCase):
    """A company with a job, a store, a bus and one delivered file."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.addCleanup(self._restore_env)
        self.cid = "co-v2389"
        base = self.root / "companies" / self.cid
        (base / "workspace" / "jobs").mkdir(parents=True, exist_ok=True)
        self.base = base
        self.store = TaskStore(base / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.bus.set_task_store(self.store)
        self.task = Task.new("Create a stock dashboard", spec={},
                             created_by="OWNER")
        self.task.state = TaskState.IN_PROGRESS
        self.store.save(self.task)
        self.folder = base / "workspace" / "jobs" / self.task.id
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "data").mkdir(parents=True, exist_ok=True)
        # The kernel writes files with ``newline=""`` (byte-exact, LF),
        # so the fixture is written the SAME way: the bytes on disk are
        # exactly the text the worker sends.
        with open(self.folder / THE_FILE, "w", encoding="utf-8",
                  newline="") as _fh:
            _fh.write(THE_REJECTED)

    def tearDown(self) -> None:
        context_budget.forget_provider_reasoning(MODEL)
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        self.tmp.cleanup()

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _the_rejected_piece(self) -> Subtask:
        """The piece the QC rejected, carrying the hash it judged."""
        piece = Subtask.new(
            parent_id=self.task.id, assigned_to="Engineer",
            title="write %s" % THE_FILE,
            spec={"output_path": "jobs/%s/%s" % (self.task.id, THE_FILE)})
        piece.deliverable_path = "jobs/%s/%s" % (self.task.id, THE_FILE)
        piece.state = SubtaskState.FAILED
        piece.last_verdict = "fail"
        piece.last_notes = THE_REJECTION
        piece.qc_file_hash = _file_content_hash(
            self.cid, self.task.id, "jobs/%s/%s" % (self.task.id, THE_FILE))
        self.store.save_subtask(piece)
        return piece

    def _the_revision(self, old: Subtask) -> Subtask:
        """The revision the customer asked for."""
        piece = Subtask.new(
            parent_id=self.task.id, assigned_to="Engineer",
            title="write %s (customer change)" % THE_FILE,
            spec={"output_path": "jobs/%s/%s" % (self.task.id, THE_FILE),
                  "revision_of": old.id,
                  "change_request": "cr-0001"})
        piece.deliverable_path = "jobs/%s/%s" % (self.task.id, THE_FILE)
        piece.state = SubtaskState.RUNNING
        self.store.save_subtask(piece)
        return piece

    def _ctx(self, sub_id: str) -> ToolContext:
        return ToolContext(
            role="Engineer", company_id=self.cid, bus=self.bus,
            tasks=self.store, state=_StubState(), meter=None,
            current_task_id=self.task.id, current_subtask_id=sub_id)


class TestTheLadderStartsWhereTheProviderLeftIt(_Company):
    """THE REASONING GOES FROM THE FIRST ANSWER."""

    def _agent(self) -> Agent:
        cfg = AgentConfig(role="Engineer", company_id=self.cid,
                          system_prompt="", inbox=self.bus.subscribe("Engineer"),
                          preferred_model=MODEL, max_iterations=8)
        meter = Meter(self.root / "meter.json")
        return Agent(config=cfg, bus=self.bus, tasks=self.store,
                     meter=meter, model_client=object())

    def test_a_model_that_has_reasoned_is_asked_not_to_reason(self) -> None:
        """THE LIVE CASE. The provider reasoned 8,847 tokens and the
        answer never arrived."""
        context_budget.remember_provider_reasoning(MODEL, REASONING_TOKENS)
        agent = self._agent()
        self.assertGreaterEqual(
            int(getattr(agent, "_room_sacrifice", 0) or 0), 1,
            "the ladder must START where the provider left it: a model "
            "that has been seen to reason is asked for NO reasoning from "
            "the first answer, because the reasoning is paid out of the "
            "same room as the answer")
        effort = agent._reasoning_effort_for_this_room()
        self.assertEqual(
            "none", effort,
            "the first answer of the turn must ask for no reasoning: %r"
            % (effort,))

    def test_a_model_that_never_reasoned_is_asked_nothing(self) -> None:
        """THE NARROW. A provider that does not reason is never asked to
        stop."""
        context_budget.forget_provider_reasoning(MODEL)
        agent = self._agent()
        self.assertEqual(
            0, int(getattr(agent, "_room_sacrifice", 0) or 0),
            "nothing is known about this provider, so nothing is taken "
            "from it")
        self.assertEqual(
            "", agent._reasoning_effort_for_this_room(),
            "a provider that does not reason is never asked to stop")


class TestAWriteThatChangesNothingIsNotWork(_Company):
    """THE PREVIOUS DRAFT, SENT BACK UNCHANGED."""

    def setUp(self) -> None:
        super().setUp()
        self.old = self._the_rejected_piece()
        self.revision = self._the_revision(self.old)

    def _write(self, content: str) -> dict:
        from agentkernel.tools import _write_file
        return asyncio.run(_write_file.fn({
            "path": "jobs/%s/%s" % (self.task.id, THE_FILE),
            "content": content,
        }, self._ctx(self.revision.id)))

    def test_a_write_of_the_same_bytes_is_refused(self) -> None:
        """THE LIVE CASE. 3,741 bytes with the sha256 the file already
        had."""
        result = self._write(THE_REJECTED)
        self.assertTrue(
            bool(result.get("refused")),
            "a write that changes NOTHING is not work, and the worker "
            "must be told so at the write: %r" % (result,))
        self.assertEqual(
            "no_op_write", str(result.get("refused") or ""),
            "the refusal must name the reason: %r" % (result,))
        self.assertIn(
            "byte for byte", str(result.get("note") or ""),
            "the worker is told what happened and what to do: %r" % (result,))

    def test_the_file_on_disk_does_not_move(self) -> None:
        """THE CONSEQUENCE. The rejected bytes keep holding the job, so
        the job cannot ship them."""
        self._write(THE_REJECTED)
        self.assertEqual(
            THE_REJECTED,
            (self.folder / THE_FILE).read_text(encoding="utf-8"),
            "the file on disk must NOT change: a write that changes "
            "nothing is not a delivery, and a delivery that moved the "
            "file is what let the broken version ship")

    def test_a_write_of_different_bytes_is_accepted(self) -> None:
        """THE KEPT INVARIANT. The real work still lands."""
        fixed = THE_REJECTED.replace(
            "meta.get('regularMarketPrice')",
            "meta.get('meta', {}).get('regularMarketPrice')")
        result = self._write(fixed)
        self.assertFalse(
            bool(result.get("refused")),
            "the work the customer asked for must still be written: %r"
            % (result,))
        self.assertIn(
            "meta", (self.folder / THE_FILE).read_text(encoding="utf-8"),
            "the new content must be on disk")


if __name__ == "__main__":
    unittest.main()
