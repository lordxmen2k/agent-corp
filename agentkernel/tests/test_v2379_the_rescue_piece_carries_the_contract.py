"""THE RESCUE PIECE CARRIES THE CONTRACT OF THE FILE IT REBUILDS (v2.2.379).

THE LIVE DEFECT, measured on the operator's own Northwind Labs job
(``0e411279``), round 4, 2026-12-01.

The job declares six files. The job's ``server/main.py`` was owned by a
piece whose requirements were the contract:

    Exposes /api/quote/{symbol} returning {"symbol", "price",
    "previousClose"}.

That piece was superseded. So was the piece that replaced it, and the
one after that: every rescue that touched the file carried the SAME
placeholder the rescue planner writes --

    "server/main.py produced"

-- and a brief that says

    Build it to the job's own requirements -- the brief, the acceptance
    rules and the other files of the set -- and write it to that exact
    path with write_file.

**THE WORKER WAS TOLD TO BUILD TO A CONTRACT IT WAS NOT GIVEN.** It
wrote a server with ``/health``, ``/api/quotes`` and ``/favicon.ico`` --
no ``/api/quote/{symbol}`` -- and the reviewer passed it, because the
reviewer judges its own piece (v2.2.376).

The package ships. The customer's front end calls
``/api/quotes?symbols=...`` and the server has no such parameter, and
``GET /api/quote/AAPL`` answers 404:

    RESULT: the server imported and started, but /api/quote/AAPL did not
    return a price. The package does not work.

THE RULE
--------

**THE RESCUE PIECE CARRIES THE CONTRACT OF THE FILE IT REBUILDS.**

The contract of a file is the requirements of the piece that owned it,
recovered through the chain of ``revision_of`` -- the newest piece in
the file's history that carries a real requirement. A placeholder is
not a requirement, and a rescue that inherits a placeholder inherits
nothing.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


#: The contract the job asked of the file.
THE_CONTRACT = ('Exposes /api/quote/{symbol} returning {"symbol", "price", '
                '"previousClose"}.')
#: What the rescue planner writes instead of the contract.
THE_PLACEHOLDER = "server/main.py produced"


class _Harness:
    """A job whose server file every piece has been replaced for."""

    def __init__(self, tmp: str):
        self.root = Path(tmp)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("job", spec={
            "brief": "Build a stock dashboard.",
            "deliverable_spec": {
                "required_files": ["server/main.py"],
                "entry": "server/main.py",
            },
        }, created_by="OWNER")
        self.store.save(self.task)
        self.path = f"jobs/{self.task.id}/server/main.py"
        # The piece that OWNED the file, and carried the contract.
        self.owner = Subtask.new(
            parent_id=self.task.id, assigned_to="Engineer",
            title="FastAPI server - main.py",
            spec={"output_path": self.path,
                  "requirements": [THE_CONTRACT],
                  "deliverable_spec": {
                      "required_files": ["server/main.py"],
                      "entry": "server/main.py",
                  }})
        self.owner.transition(SubtaskState.RUNNING, by="harness")
        self.owner.transition(SubtaskState.SUPERSEDED, by="harness",
                              force=True)
        self.store.save_subtask(self.owner)
        # The rescue that replaced it -- and the placeholder.
        self.rescue = Subtask.new(
            parent_id=self.task.id, assigned_to="Engineer",
            title="server/main.py -- owed by the job (no owner)",
            spec={"output_path": self.path,
                  "requirements": [THE_PLACEHOLDER],
                  "revision_of": self.owner.id})
        self.rescue.transition(SubtaskState.RUNNING, by="harness")
        self.rescue.transition(SubtaskState.SUPERSEDED, by="harness",
                               force=True)
        self.store.save_subtask(self.rescue)
        # The job folder -- with NO server/main.py in it, so the file is
        # owed (a missing declared file is a hole in the customer's set).
        self.job = self.root / "companies" / self.cid / "workspace" / \
            "jobs" / self.task.id
        (self.job / "server").mkdir(parents=True, exist_ok=True)

    def close(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old


class TestTheRescueCarriesTheContract(unittest.TestCase):
    """THE RULE: the rescue piece carries the contract."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _Harness(self._tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self._tmp.cleanup()

    def _items(self) -> list[dict[str, Any]]:
        from agentkernel.agent import _owed_file_plan_items
        return _owed_file_plan_items(self.h.store, self.h.task.id,
                                     company_id=self.h.cid)

    def test_the_job_plans_a_piece_for_the_owed_file(self) -> None:
        """The reader still finds the file -- this fix must not stop it."""
        items = self._items()
        self.assertTrue(items, "the owed file was not planned at all")
        self.assertEqual(len(items), 1, items)
        self.assertTrue(items[0]["spec"]["output_path"].endswith(
            "server/main.py"), items[0])

    def test_the_rescue_piece_carries_the_contract(self) -> None:
        items = self._items()
        self.assertTrue(items, "the owed file was not planned at all")
        spec = items[0].get("spec") or {}
        req = spec.get("requirements")
        text = " ".join(req) if isinstance(req, list) else str(req or "")
        self.assertIn(
            "/api/quote/{symbol}", text,
            "the rescue piece must be told WHAT THE FILE IS: it is told "
            "'%s' instead" % text[:200])
        self.assertNotIn(
            THE_PLACEHOLDER, text,
            "the placeholder is not the contract: the worker was told to "
            "build to a contract it was not given")

    def test_the_rescue_brief_carries_the_contract(self) -> None:
        items = self._items()
        self.assertTrue(items, "the owed file was not planned at all")
        brief = str((items[0].get("spec") or {}).get("brief") or "")
        self.assertIn(
            "/api/quote/{symbol}", brief,
            "the brief says 'build it to the job's own requirements' and "
            "must then SHOW them: %s" % brief[:400])

    def test_the_rescue_still_names_the_path(self) -> None:
        """The kept invariant: the path is still named, once, in full."""
        items = self._items()
        self.assertTrue(items, "the owed file was not planned at all")
        brief = str((items[0].get("spec") or {}).get("brief") or "")
        self.assertIn("server/main.py", brief, brief[:400])
        self.assertIn("write_file", brief, brief[:400])


class TestARevisionsWorkListIsNotTheContract(unittest.TestCase):
    """A revision's LABELLED requirements are the previous change's work
    list -- already done. They are not the contract of the file."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _Harness(self._tmp.name)
        from agentkernel.paths import REVISION_REQUIREMENTS_LABEL
        self.label = REVISION_REQUIREMENTS_LABEL

    def tearDown(self) -> None:
        self.h.close()
        self._tmp.cleanup()

    def test_the_reader_keeps_looking_past_a_relabelled_work_list(self) -> None:
        from agentkernel import paths
        reader = getattr(paths, "the_contract_of_a_file", None)
        self.assertTrue(callable(reader),
                        "the ONE reader of a file's contract is missing")
        # A piece that revised the owner and carries the LABELLED list --
        # exactly what the live round-4 job has.
        piece = Subtask.new(
            parent_id=self.h.task.id, assigned_to="Engineer",
            title="FastAPI server - main.py (customer change)",
            spec={"output_path": self.h.path,
                  "requirements": (self.label + "\n(These were the previous "
                                   "revision's work; they are DONE.)\n\n"
                                   + THE_CONTRACT),
                  "revision_of": self.h.owner.id})
        piece.transition(SubtaskState.RUNNING, by="harness")
        piece.transition(SubtaskState.SUPERSEDED, by="harness", force=True)
        self.h.store.save_subtask(piece)
        got = reader(self.h.store, self.h.task.id, "server/main.py")
        text = " ".join(got) if isinstance(got, list) else str(got)
        self.assertNotIn(
            "ALREADY SATISFIES", text,
            "a labelled work list is the PREVIOUS change's list -- it is "
            "not the contract of the file: %s" % text[:200])
        self.assertIn("/api/quote/{symbol}", text, str(got)[:300])


class TestTheContractReader(unittest.TestCase):
    """THE CONTRACT OF A FILE -- one reader, through the chain."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _Harness(self._tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self._tmp.cleanup()

    def _reader(self):
        from agentkernel import paths
        reader = getattr(paths, "the_contract_of_a_file", None)
        self.assertTrue(
            callable(reader),
            "the ONE reader of a file's contract is missing: paths."
            "the_contract_of_a_file")
        return reader

    def test_the_reader_finds_the_contract_through_the_chain(self) -> None:
        reader = self._reader()
        got = reader(self.h.store, self.h.task.id, "server/main.py")
        text = " ".join(got) if isinstance(got, list) else str(got)
        self.assertIn("/api/quote/{symbol}", text, str(got)[:300])

    def test_the_reader_is_empty_when_there_is_no_contract(self) -> None:
        reader = self._reader()
        got = reader(self.h.store, self.h.task.id, "data/nothing.py")
        self.assertFalse(got, "a file nobody ever planned has no contract")


if __name__ == "__main__":
    unittest.main()
