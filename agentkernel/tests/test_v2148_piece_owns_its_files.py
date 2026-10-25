"""v2.2.148: A PIECE IS ASKED FOR THE FILES IT OWNS.

THE LIVE DEFECT
---------------
The v2.2.146 stress run on the deployed build ran the Grayling Market
settlement brief (task ``996994e8``) and the job's own record says what
happened.

The CEO split the job into three pieces, the way it splits every job:

    Programmer    -> jobs/<id>/grayling-settlement.csv
    Report Writer -> jobs/<id>/memo-draft.md
    Integrator    -> jobs/<id>/grayling-settlement-memo.md

The deliverable contract names TWO files: the CSV and the final memo.

The Programmer wrote the CSV -- the file it was asked for -- and then the
set-completion gate told it that its deliverable was "a SET of 2 files and
it is not finished: Still missing:
jobs/<id>/grayling-settlement-memo.md".

The memo is the INTEGRATOR's file. It is produced two pieces LATER, by a
piece that was BLOCKED waiting for the Programmer's CSV. The
Programmer's spec did carry the shared brief, so the piece could see
that the deliverable was a set of two files -- but its ASSIGNMENT and
its requirements named the CSV and nothing else.

So the ask was a CYCLE: the kernel asked the Programmer for a file whose
only producer was waiting on the Programmer.

The Programmer was asked three times, the ask was capped, and the
Programmer's piece was FAILED:

    the deliverable is a SET and these files could not be produced after
    3 asks each: jobs/<id>/grayling-settlement-memo.md. The kernel stopped
    asking for them.

Then the job sat in ``in_progress`` with the Report Writer and the
Integrator BLOCKED on the failed piece, until the CEO re-planned.

THE RULE
--------
The house rule is "every subtask gets a UNIQUE output_path"
(``prompts.py``): a job that is split into pieces is a PIPELINE, and each
piece produces ONE file. So a piece is responsible for the declared files
that no other live piece owns -- and the piece that SHIPS the set (the one
the plan marked ``final``) owns the whole of it.

The job-level contract is untouched: the customer still gets the whole
set, and the job-level check (every piece's own file on disk, plus the
brief's file contract) is still what says the job is finished.

These tests fail on the pre-fix tree (v2.2.147), and the Verdem shape --
one piece that owns the whole set -- passes on both.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "agentkernel"))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import (  # noqa: E402
    _declared_set_for_subtask, set_completion_action,
)

GRAYLING_BRIEF = (
    "Grayling Market runs a monthly settlement of its sellers. The March "
    "settlement statement must exist as a CSV file and a reconciliation "
    "memo must be written from it, and the two must agree to the cent.\n"
    "\n"
    "Deliverable contract:\n"
    "  files: grayling-settlement.csv, grayling-settlement-memo.md\n"
    "  entry: grayling-settlement-memo.md\n"
    "  contains: 148210\n"
    "  package: zip\n"
)

VERDEM_BRIEF = (
    "Build the Tico Coffee landing page. It must open and work by "
    "double-clicking index.html from disk (file://)\n"
    "\n"
    "Deliverable contract:\n"
    "  files: index.html, styles.css, app.js\n"
    "  entry: index.html\n"
    "  contains: Calculate\n"
    "  package: zip\n"
)


class _PipelineJob:
    """A job split into three pieces, the way the CEO splits one."""

    def __init__(self, tmp: str, brief: str = GRAYLING_BRIEF):
        self.root = Path(tmp)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.brief = brief
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("the settlement", spec={"text": brief},
                             created_by="test")
        self.store.save(self.task)

    def piece(self, role: str, title: str, output_path: str,
              depends_on: list[str] | None = None,
              deliverable_spec: dict[str, Any] | None = None,
              final: bool = False) -> Subtask:
        """One piece: the customer's brief plus ITS OWN output path.

        The brief is the SHARED customer brief -- it carries the contract
        for the whole deliverable, exactly as the CEO hands it down.
        """
        spec: dict[str, Any] = {
            "brief": self.brief,
            "assignment": f"Write {output_path}",
            "output_path": output_path,
        }
        if deliverable_spec is not None:
            spec["deliverable_spec"] = deliverable_spec
        sub = Subtask.new(parent_id=self.task.id, assigned_to=role,
                          title=title, spec=spec, depends_on=depends_on or [],
                          final=final)
        self.store.save_subtask(sub)
        return sub

    def close(self) -> None:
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

    def new_bus(self) -> MessageBus:
        bus = MessageBus(self.root / "messages.jsonl")
        bus.set_task_store(self.store)
        bus.set_task_lookup(self.store.get)
        bus._company_id = self.cid
        return bus

    def action_for(self, sub: Subtask) -> tuple[str, list[str]]:
        """The ONE decision, asked for this piece.

        The pre-v2.2.148 tree has no ``subtask_id``, so the old way is
        used there -- and the old way is what gets measured.
        """
        try:
            return set_completion_action(
                self.cid, self.task.id, sub.spec, tasks=self.store,
                subtask_id=sub.id)
        except TypeError:
            return set_completion_action(
                self.cid, self.task.id, sub.spec, tasks=self.store)

    def state_for(self, sub: Subtask) -> dict[str, Any]:
        return _declared_set_for_subtask(
            self.cid, self.task.id, sub, self.store)


class TestAPieceIsAskedOnlyForItsOwnFiles(unittest.TestCase):
    """THE defect: a piece is asked for another piece's file."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.job = _PipelineJob(self.tmp.name)
        self.addCleanup(self.job.close)
        job = self.job
        job.programmer = job.piece(
            "Programmer", "Build the statement",
            f"jobs/{job.task.id}/grayling-settlement.csv")
        job.writer = job.piece(
            "Report Writer", "Draft the memo",
            f"jobs/{job.task.id}/memo-draft.md",
            depends_on=[job.programmer.id])
        job.integrator = job.piece(
            "Integrator", "Integrate the final memo",
            f"jobs/{job.task.id}/grayling-settlement-memo.md",
            depends_on=[job.programmer.id],
            deliverable_spec={
                "required_files": ["grayling-settlement.csv",
                                   "grayling-settlement-memo.md"],
                "entry": "grayling-settlement-memo.md",
            },
            final=True)
        # The Programmer wrote the CSV. The memo is the Integrator's.
        job.put("grayling-settlement.csv",
                "settlement_id,merchant_id,gross_cents,fee_bps,fee_cents,"
                "net_cents\n")
        self.bus = job.new_bus()
        self.addCleanup(self.bus.close)

    def test_the_programmer_is_not_told_the_memo_is_missing(self) -> None:
        """THE ask. The Programmer's file is written; the set is done.

        On the pre-fix tree this action is ``("missing", [<the memo>])``:
        the worker is told to write a file that belongs to a piece that
        has not run yet.
        """
        action, items = self.job.action_for(self.job.programmer)
        self.assertEqual(
            "ok", action,
            "the piece that wrote its own file was told the set is not "
            f"finished: {action} {items}",
        )
        self.assertEqual([], items)

    def test_the_reader_does_not_name_the_memo(self) -> None:
        """The reader that every ask is built from."""
        state = self.job.state_for(self.job.programmer)
        self.assertEqual(
            [], list(state.get("missing_paths") or []),
            "the reader named a file this piece does not own: "
            f"{state.get('missing_paths')}",
        )
        self.assertEqual(
            ["grayling-settlement.csv"], list(state.get("names") or []),
            f"the piece's set is not its own file: {state.get('names')}",
        )

    def test_the_worker_is_not_asked_for_the_memo(self) -> None:
        """The publisher that reaches the worker sends no ask.

        The bus reads the declared set from the DISK, so on the pre-fix
        tree it published the ask for the memo three times and then the
        piece was failed.
        """
        asked = asyncio.run(self.bus.request_incomplete_set(
            self.job.task.id, self.job.programmer,
            ["grayling-settlement-memo.md"]))
        self.assertFalse(
            asked,
            "the kernel asked the worker for a file another piece owns",
        )

    def test_the_memo_is_still_asked_of_the_integrator(self) -> None:
        """The shipper owns the whole set it declared."""
        action, items = self.job.action_for(self.job.integrator)
        self.assertEqual(
            "missing", action,
            "the piece that declares the whole set was not told what is "
            f"missing: {action} {items}",
        )
        self.assertTrue(
            any("grayling-settlement-memo.md" in str(i) for i in items),
            f"the ask did not name the memo: {items}",
        )

    def test_a_blocked_piece_owns_its_file(self) -> None:
        """A piece that is waiting for a dependency still owns its file.

        The Grayling Report Writer was BLOCKED on the Programmer's CSV
        the whole time the Programmer was being asked for the memo.
        """
        state = self.job.state_for(self.job.integrator)
        names = list(state.get("names") or [])
        self.assertIn("grayling-settlement-memo.md", names,
                      f"the blocked piece lost its own file: {names}")


class TestTheOldCaseStillWorks(unittest.TestCase):
    """A change that narrows a rule must prove the old case still works."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.job = _PipelineJob(self.tmp.name, brief=VERDEM_BRIEF)
        self.addCleanup(self.job.close)
        job = self.job
        # ONE piece owns the whole three-file set -- the Verdem shape.
        job.programmer = job.piece(
            "Programmer", "Build the page",
            f"jobs/{job.task.id}/index.html")
        job.put("index.html", "<html></html>")
        job.put("styles.css", "body{}")
        self.bus = job.new_bus()
        self.addCleanup(self.bus.close)

    def test_the_missing_file_is_still_named(self) -> None:
        """The Verdem case: app.js is missing and it must still be asked for."""
        action, items = self.job.action_for(self.job.programmer)
        self.assertEqual(
            "missing", action,
            f"a set that is missing a file was not called incomplete: "
            f"{action} {items}",
        )
        self.assertTrue(
            any("app.js" in str(i) for i in items),
            f"the ask did not name the missing file: {items}",
        )

    def test_the_ask_still_reaches_the_worker(self) -> None:
        """And the publisher still publishes it."""
        asked = asyncio.run(self.bus.request_incomplete_set(
            self.job.task.id, self.job.programmer, ["app.js"]))
        self.assertTrue(asked,
                        "the worker was not asked for the file it owes")

    def test_a_complete_set_is_not_asked_about(self) -> None:
        """The old case: a finished set is not asked about."""
        self.job.put("app.js", "console.log(1)")
        action, items = self.job.action_for(self.job.programmer)
        self.assertEqual("ok", action,
                         f"a complete set was called incomplete: {items}")


class TestWhoOwnsAFile(unittest.TestCase):
    """The ownership rules, one by one.

    Every plan here marks ONE piece ``final`` -- the piece that ships the
    set -- which is what the CEO does (the live Grayling plan marked the
    Integrator final and the other two not).
    """

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.job = _PipelineJob(self.tmp.name)
        self.addCleanup(self.job.close)

    def test_a_part_of_a_pipeline_owns_only_its_own_file(self) -> None:
        """A piece that is not the shipper owns what nobody else owns."""
        job = self.job
        job.first = job.piece(
            "Programmer", "First",
            f"jobs/{job.task.id}/grayling-settlement.csv")
        job.second = job.piece(
            "Programmer", "Second",
            f"jobs/{job.task.id}/grayling-settlement-memo.md", final=True)
        job.put("grayling-settlement.csv", "a")
        names = list(job.state_for(job.first).get("names") or [])
        self.assertEqual(["grayling-settlement.csv"], names,
                         f"the piece took a file its peer owns: {names}")

    def test_the_shipper_owns_the_whole_set(self) -> None:
        """The piece the plan marked final owns every declared file."""
        job = self.job
        job.first = job.piece(
            "Programmer", "First",
            f"jobs/{job.task.id}/grayling-settlement.csv")
        job.second = job.piece(
            "Programmer", "Second",
            f"jobs/{job.task.id}/grayling-settlement-memo.md", final=True)
        names = list(job.state_for(job.second).get("names") or [])
        self.assertEqual(["grayling-settlement.csv",
                          "grayling-settlement-memo.md"], names,
                         f"the shipper does not own the whole set: {names}")

    def test_a_superseded_piece_owns_nothing(self) -> None:
        """A replaced piece's file is nobody's, so it can be asked for."""
        job = self.job
        job.old = job.piece("Programmer", "Old",
                            f"jobs/{job.task.id}/grayling-settlement.csv")
        job.old.transition(SubtaskState.SUPERSEDED, by="kernel",
                           note="replaced")
        job.store.save_subtask(job.old)
        job.new = job.piece("Programmer", "New",
                            f"jobs/{job.task.id}/memo-draft.md")
        job.shipper = job.piece("Programmer", "Shipper",
                                f"jobs/{job.task.id}/grayling-settlement-memo.md",
                                final=True)
        names = list(job.state_for(job.new).get("names") or [])
        self.assertEqual(["grayling-settlement.csv"], names,
                         f"a superseded piece still owned its file: {names}")

    def test_a_failed_piece_owns_nothing(self) -> None:
        """A failed piece's file is nobody's, so it can be asked for."""
        job = self.job
        job.old = job.piece("Programmer", "Old",
                            f"jobs/{job.task.id}/grayling-settlement.csv")
        job.old.transition(SubtaskState.FAILED, by="harness",
                           note="rejected")
        job.store.save_subtask(job.old)
        job.new = job.piece("Programmer", "New",
                            f"jobs/{job.task.id}/memo-draft.md")
        job.shipper = job.piece("Programmer", "Shipper",
                                f"jobs/{job.task.id}/grayling-settlement-memo.md",
                                final=True)
        names = list(job.state_for(job.new).get("names") or [])
        self.assertEqual(["grayling-settlement.csv"], names,
                         f"a failed piece still owned its file: {names}")


if __name__ == "__main__":
    unittest.main()
