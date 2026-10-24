"""A revision must create a NEW piece, dispatch it, and carry the NEWEST
QC notes to the worker (v2.2.128).

THE LIVE DEFECT
---------------
Task ``cbc59594`` produced a BYTE-IDENTICAL revision. The COO's third
plan said "revision of writer618f74a8". The dedupe in ``submit_plan``
skipped the piece the plan named (it was in ``revision_targets``) and
skipped the FAILED pieces -- but it did NOT skip the SUPERSEDED ones,
so it matched the superseded piece ``778381a7`` on title-word overlap
(0.83, over the 0.3 threshold). ``existing`` was that dead piece, so NO
new piece was created: the job was left with ZERO live pieces and the
auto-deliver watchdog shipped it.

Two more things went wrong in the same dispatch:

* the READY transition of that reused piece was REFUSED -- a superseded
  piece is terminal and does not go back to READY -- the answer was
  thrown away, and the kernel DISPATCHED it anyway. The worker died at
  once with "subtask ... is superseded; ending turn";
* the reused piece kept its OWN spec, so the third dispatch carried the
  FIRST QC's 1,668 characters of notes instead of the SECOND QC's
  2,433 characters. The worker was told to fix the wrong thing.

These tests fail on the old code.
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

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext, _submit_plan  # noqa: E402

CID = "c1"
ROLE = "Programmer"

#: The title the plan uses. The words are: write, landing, page, copy.
TITLE = "Write the landing page copy"

#: The title of the piece a PREVIOUS revision already replaced. It
#: shares four of those words, so the overlap is 4/6 = 0.67 -- over the
#: 0.3 threshold the dedupe matches on.
DEAD_TITLE = "Write the landing page copy for the hero section"

FIRST_NOTES = ("FIRST QC NOTES. " * 60)          # 1,000 characters
SECOND_NOTES = ("SECOND QC NOTES, corrected. " * 60)  # 1,680 characters


class _Harness:
    """A job with a piece table the plan can be tested against."""

    def __init__(self, tmp: str) -> None:
        self.root = Path(tmp)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        company = self.root / "companies" / CID
        company.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(company / "tasks.json")
        self.bus = MessageBus(company / "messages.jsonl")
        self.bus._company_id = CID
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.inbox = self.bus.subscribe(ROLE)
        self.task = Task.new("job", spec={"brief": "Build the page."},
                             created_by="OWNER")
        self.task.state = TaskState.IN_PROGRESS
        self.store.save(self.task)

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def ctx(self) -> ToolContext:
        return ToolContext(role="COO", company_id=CID, bus=self.bus,
                           tasks=self.store, state={}, meter=None,
                           current_task_id=self.task.id)

    def piece(self, title: str, state: SubtaskState,
              spec: dict[str, Any] | None = None,
              assigned_to: str = ROLE) -> Subtask:
        piece = Subtask.new(self.task.id, assigned_to, title,
                            dict(spec or {}), final=True)
        piece.state = state
        self.store.save_subtask(piece)
        return piece

    def plan(self, items: list[dict[str, Any]]) -> dict[str, Any]:
        return asyncio.run(_submit_plan.fn(
            {"task_id": self.task.id, "subtasks": items}, self.ctx()))

    def pieces(self) -> list[Subtask]:
        return list(self.store.all_subtasks(parent_id=self.task.id))

    def live_pieces(self) -> list[Subtask]:
        return [s for s in self.pieces()
                if s.state not in SubtaskState.terminal()]

    def dispatched_body(self) -> dict[str, Any]:
        """The body of the work order the worker received."""
        if self.inbox.empty():
            raise AssertionError("the worker was not dispatched at all")
        return dict(self.inbox.get_nowait().body or {})


class _PlanCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.h = _Harness(self._tmp.name)
        self.addCleanup(self.h.close)


class TestASupersededPieceIsNotReused(_PlanCase):
    """A piece a previous revision replaced is HISTORY, not the same piece."""

    def setUp(self) -> None:
        super().setUp()
        # The piece the plan is a revision of: the QC rejected it.
        self.failed = self.h.piece(TITLE, SubtaskState.FAILED,
                                   {"output_path": "jobs/j/index.html"})
        # The piece a PREVIOUS revision already replaced.
        self.dead = self.h.piece(DEAD_TITLE, SubtaskState.SUPERSEDED,
                                 {"output_path": "jobs/j/index.html"})

    def test_the_superseded_piece_is_not_reused(self):
        """THE DEFECT: the dead piece was the "same piece"."""
        result = self.h.plan([{
            "title": TITLE,
            "assigned_to": ROLE,
            "spec": {
                "revision_of": self.failed.id,
                "qc_feedback": SECOND_NOTES,
                "output_path": "jobs/j/index.html",
            },
        }])
        self.assertNotIn(
            self.dead.id, result["subtask_ids"],
            "a superseded piece was reused as the plan's piece: the "
            "revision created nothing and the job had no live work")
        self.assertEqual(
            1, len(result["subtask_ids"]),
            "the plan must have exactly one piece of its own")
        self.assertEqual(
            3, len(self.h.pieces()),
            "the revision must have CREATED a piece, not reused a dead one")

    def test_the_new_piece_is_dispatched(self):
        """A revision that creates nothing is a revision that does nothing."""
        result = self.h.plan([{
            "title": TITLE,
            "assigned_to": ROLE,
            "spec": {
                "revision_of": self.failed.id,
                "qc_feedback": SECOND_NOTES,
                "output_path": "jobs/j/index.html",
            },
        }])
        self.assertEqual(
            1, len(result["dispatched"]),
            "the revision's piece was never dispatched")
        live = self.h.live_pieces()
        self.assertEqual(
            1, len(live),
            "the job must have exactly one live piece, or the watchdog "
            "ships a job nobody worked on")

    def test_the_dead_piece_stays_dead(self):
        """The superseded piece is not revived by the plan."""
        self.h.plan([{
            "title": TITLE,
            "assigned_to": ROLE,
            "spec": {"revision_of": self.failed.id,
                     "qc_feedback": SECOND_NOTES},
        }])
        self.assertEqual(SubtaskState.SUPERSEDED,
                         self.h.store.get_subtask(self.dead.id).state)


class TestARefusedTransitionDispatchesNothing(_PlanCase):
    """A piece that may not move is not handed to a worker."""

    def setUp(self) -> None:
        super().setUp()
        # The work already passed. A terminal piece does not go back to
        # READY, so the plan's READY transition is REFUSED.
        self.passed = self.h.piece(TITLE, SubtaskState.PASSED,
                                   {"output_path": "jobs/j/index.html"})

    def test_nothing_is_dispatched(self):
        """THE DEFECT: the refused transition was ignored."""
        result = self.h.plan([{
            "title": TITLE,
            "assigned_to": ROLE,
            "spec": {"qc_feedback": SECOND_NOTES},
        }])
        self.assertEqual(
            [], result["dispatched"],
            "the plan claims it dispatched a piece it may not dispatch")
        self.assertTrue(
            self.h.inbox.empty(),
            "a worker was dispatched a piece whose READY transition was "
            "refused; the worker dies on it at once")

    def test_the_plan_reports_the_refusal(self):
        """A plan must not claim it dispatched work it did not dispatch."""
        result = self.h.plan([{
            "title": TITLE,
            "assigned_to": ROLE,
            "spec": {"qc_feedback": SECOND_NOTES},
        }])
        refused = result.get("refused") or []
        self.assertEqual(
            1, len(refused),
            f"the plan did not report the refusal: {result}")
        self.assertEqual(self.passed.id, refused[0]["subtask_id"])
        self.assertEqual("passed", refused[0]["state"])
        self.assertNotIn(
            self.passed.id, result["deferred"],
            "a refused piece is not 'deferred': nothing will ever "
            "dispatch it")

    def test_the_piece_keeps_its_state(self):
        """The refusal does not move the piece."""
        self.h.plan([{
            "title": TITLE,
            "assigned_to": ROLE,
            "spec": {"qc_feedback": SECOND_NOTES},
        }])
        self.assertEqual(SubtaskState.PASSED,
                         self.h.store.get_subtask(self.passed.id).state)


class TestAReusedPieceCarriesTheNewestFeedback(_PlanCase):
    """The reused piece is dispatched with the LATEST QC verdict."""

    def setUp(self) -> None:
        super().setUp()
        self.piece = self.h.piece(TITLE, SubtaskState.READY, {
            "qc_feedback": FIRST_NOTES,
            "assignment": "THE FIRST ASSIGNMENT",
            "output_path": "jobs/j/index.html",
            "revision_of": "piece-0",
        })

    def test_the_worker_is_sent_the_newest_notes(self):
        """THE DEFECT: the first QC's notes were sent again."""
        result = self.h.plan([{
            "title": TITLE,
            "assigned_to": ROLE,
            "spec": {
                "qc_feedback": SECOND_NOTES,
                "assignment": "THE SECOND ASSIGNMENT",
            },
        }])
        self.assertEqual(
            [self.piece.id], result["subtask_ids"],
            "the piece was not reused, so this test is not testing the "
            "reuse path")
        spec = self.h.dispatched_body().get("spec") or {}
        self.assertEqual(
            SECOND_NOTES, spec.get("qc_feedback"),
            "the worker was sent the OLD QC notes: the reviewer's most "
            "recent, corrected notes were thrown away")
        self.assertEqual("THE SECOND ASSIGNMENT", spec.get("assignment"))

    def test_the_stored_piece_carries_the_newest_notes(self):
        """The piece itself is updated, not just the message."""
        self.h.plan([{
            "title": TITLE,
            "assigned_to": ROLE,
            "spec": {"qc_feedback": SECOND_NOTES,
                     "assignment": "THE SECOND ASSIGNMENT"},
        }])
        stored = self.h.store.get_subtask(self.piece.id)
        self.assertEqual(SECOND_NOTES, (stored.spec or {}).get("qc_feedback"))

    def test_the_merge_does_not_erase_the_pieces_own_contract(self):
        """An empty value is not a value."""
        self.h.plan([{
            "title": TITLE,
            "assigned_to": ROLE,
            "spec": {"qc_feedback": SECOND_NOTES,
                     "output_path": "",
                     "revision_of": ""},
        }])
        stored = self.h.store.get_subtask(self.piece.id)
        self.assertEqual(
            "jobs/j/index.html", (stored.spec or {}).get("output_path"),
            "the piece lost its output_path")
        self.assertEqual(
            "piece-0", (stored.spec or {}).get("revision_of"),
            "the piece lost the revision chain it belongs to")


if __name__ == "__main__":
    unittest.main()
