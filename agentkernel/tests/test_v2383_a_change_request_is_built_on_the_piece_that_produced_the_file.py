"""A CHANGE REQUEST IS BUILT ON THE PIECE THAT PRODUCED THE FILE THE CUSTOMER
NAMED (v2.2.383).

Found LIVE, 2026-12-01, on the operator's own Northwind Labs job
(``48f3ba8f``) -- round 3, the job whose package the customer already has.

THE DEFECT
----------

v2.2.374 made a revision carry the PATH of the file the customer named.
The path was right, and the PIECE the revision was built on was not.

``changes._deliverable_subtask`` picks a PASSED piece: the one the
customer received. But a file the QC never passed has NO passed piece --
and the customer's data layer (``data/fetcher.py``) is exactly that
file. Its pieces were all superseded, so it shipped without ever being
certified, and the fallback handed over a piece for
``server/main.py``.

So a change request about the DATA LAYER produced a revision that:

* carried the SERVER's contract -- "Exposes /api/quote/{symbol}
  returning {"symbol", "price", "previousClose"}";
* carried the SERVER's output line -- "Output:
  jobs/<id>/server/main.py";
* and pointed its chain at the SERVER's piece (``revision_of``).

while its brief said "THE CUSTOMER'S CHANGE ... please read the answer
where Yahoo actually puts it" and "WRITE TO THIS ONE PATH ...
data/fetcher.py". TWO file paths and TWO contracts in one work order,
and the contract was about another file.

THE RULE
--------

**A change request is built on the piece that produced the file the
customer named.** The revision replaces THAT piece, carries THAT file's
contract, and its chain is that file's chain.

One reader: ``paths.the_pieces_that_named`` -- the same reader the
contract of a file is read through (v2.2.379), so the contract of a file
and the piece a revision is built on cannot disagree about which pieces
are about it.

These tests fail on the old tree on the ASSERTION, and the kept
invariants -- a change about a file that HAS a passed piece -- pass on
both trees.
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

#: The customer's brief, verbatim from the live job -- the one whose
#: package the customer has. The files are named in its own words and
#: there is NO structured ``deliverable_spec``: this is the shape the
#: live job has, and the declared set comes from the PROSE reader.
STOCK_BRIEF = (
    "Build a stock dashboard web app. It must have: a Python data layer "
    "(data/fetcher.py) that pulls quotes from the Yahoo Finance API; a "
    "FastAPI server (server/main.py) that serves them; a browser front end "
    "(frontend/index.html) that draws a price chart; a static stylesheet "
    "(frontend/styles.css); a test suite (tests/test_fetcher.py) that checks "
    "the fetcher against recorded fixtures; and a packaging script "
    "(packaging/build.py) that produces the release archive."
)

THE_SIX = [
    "data/fetcher.py",
    "server/main.py",
    "frontend/index.html",
    "frontend/styles.css",
    "tests/test_fetcher.py",
    "packaging/build.py",
]

#: What each file says.
THE_FILES = {
    "data/fetcher.py": "def get_quote(symbol):\n    return {'symbol': symbol}\n",
    "server/main.py": "from data.fetcher import get_quote\n\n\ndef main():\n    pass\n",
    "frontend/index.html": "<html><body><h1>Stock</h1></body></html>\n",
    "frontend/styles.css": "body { margin: 0; }\n",
    "tests/test_fetcher.py": "def test_quote():\n    assert True\n",
    "packaging/build.py": "def build():\n    return 'zip'\n",
}

#: The contract of the SERVER, exactly as the live job carries it.
SERVER_CONTRACT = [
    "Output: jobs/<id>/server/main.py",
    'Exposes /api/quote/{symbol} returning {"symbol", "price", '
    '"previousClose"}.',
]

#: The contract of the DATA LAYER, exactly as the live job carries it.
FETCHER_CONTRACT = [
    "Public functions: fetch_quotes(symbols) -> list[dict] and a "
    "MOCKABLE/FACK data layer (e.g., fetch_quote(url, timeout))",
]

#: The customer's complaint about the data layer.
CUSTOMER_TEXT = ("every quote comes back with no price; the data layer "
                 "data/fetcher.py is not returning the price")


class TestTheReader(unittest.TestCase):
    """THE ONE READER OF "WHICH PIECES ARE ABOUT THIS FILE?"."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.addCleanup(self._restore_env)
        self.cid = "co-v2383-reader"
        self.base = self.root / "companies" / self.cid
        self.base.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(self.base / "tasks.json")
        self.task = Task.new("Create a stock dashboard using yahoo finance data",
                             spec={"brief": STOCK_BRIEF}, created_by="OWNER")
        self.store.save(self.task)
        self.fetcher = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="write data/fetcher.py",
            spec={"output_path": "jobs/%s/data/fetcher.py" % self.task.id,
                  "requirements": list(FETCHER_CONTRACT)})
        self.fetcher.deliverable_path = "jobs/%s/data/fetcher.py" % self.task.id
        self.store.save_subtask(self.fetcher)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self.tmp.cleanup()

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def test_the_reader_exists(self) -> None:
        from agentkernel import paths
        reader = getattr(paths, "the_pieces_that_named", None)
        self.assertIsNotNone(
            reader,
            "the kernel needs ONE reader of the pieces that are about a "
            "file: the contract of a file and the piece a revision is "
            "built on must not disagree about it")

    def test_the_reader_finds_the_piece_of_the_file(self) -> None:
        from agentkernel import paths
        owners = paths.the_pieces_that_named(
            self.store, self.task.id, "data/fetcher.py")
        self.assertTrue(owners, "the piece that produced the data layer "
                                "is about the data layer")
        names = [str(getattr(s, "spec", {}).get("output_path") or "")
                 for s in owners]
        self.assertTrue(all(n.endswith("data/fetcher.py") for n in names),
                        "every piece the reader names must be about that "
                        "file: %r" % names)


class TestTheRevision(unittest.TestCase):
    """THE REVISION IS BUILT ON THE PIECE THAT PRODUCED THE NAMED FILE."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.addCleanup(self._restore_env)
        self.cid = "co-v2383"
        self.base = self.root / "companies" / self.cid
        self.base.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(self.base / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.bus.set_task_store(self.store)
        self.task = Task.new("Create a stock dashboard using yahoo finance data",
                             spec={"brief": STOCK_BRIEF},
                             created_by="OWNER")
        self.store.save(self.task)
        self.folder = self.base / "workspace" / "jobs" / self.task.id
        for name, text in THE_FILES.items():
            path = self.folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        # THE LIVE JOB'S SHAPE: the server has a PASSED piece, and the
        # data layer does not -- its pieces were all superseded, so the
        # QC never passed it and the job shipped it uncertified.
        self.server = self._piece("server/main.py", SubtaskState.PASSED,
                                  SERVER_CONTRACT)
        self.fetcher = self._piece("data/fetcher.py", SubtaskState.FAILED,
                                   FETCHER_CONTRACT)
        self.task.transition(TaskState.IN_PROGRESS, by="CEO")
        self.task.transition(TaskState.DELIVERED, by="CEO")
        self.store.save(self.task)

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self.tmp.cleanup()

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _piece(self, name: str, state: SubtaskState,
               contract: list[str]) -> Subtask:
        sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="write %s" % name,
            spec={"brief": STOCK_BRIEF,
                  "output_path": "jobs/%s/%s" % (self.task.id, name),
                  "requirements": list(contract),
                  "deliverable_spec": {"required_files": list(THE_SIX)}})
        sub.state = state
        sub.deliverable_path = "jobs/%s/%s" % (self.task.id, name)
        self.store.save_subtask(sub)
        return sub

    def _open(self, target: str = "data/fetcher.py",
              text: str = CUSTOMER_TEXT) -> dict:
        from agentkernel.changes import open_change_request
        inbox = self.bus.subscribe("Programmer")
        result = asyncio.run(open_change_request(
            company_id=self.cid, task_id=self.task.id, text=text,
            target=target, tasks=self.store, bus=self.bus))
        msgs = []
        while True:
            try:
                msgs.append(inbox.get_nowait())
            except Exception:  # noqa: BLE001
                break
        self.assertTrue(msgs, "the worker was never dispatched")
        self.body = msgs[-1].body or {}
        self.spec = self.body.get("spec") or {}
        self.result = result
        return result

    def _requirements(self, rev) -> str:
        req = rev.spec.get("requirements")
        if isinstance(req, (list, tuple)):
            return "\n".join(str(r) for r in req)
        return str(req or "")

    # -- the rule ---------------------------------------------------------

    def test_the_revision_carries_the_contract_of_the_named_file(self) -> None:
        """THE LIVE CASE. The data layer's change, the data layer's
        contract."""
        result = self._open()
        self.assertNotIn("error", result, result)
        rev = self.store.get_subtask(result["subtask_id"])
        reqs = self._requirements(rev)
        self.assertIn(
            "fetch_quotes(symbols)", reqs,
            "the customer asked about data/fetcher.py, so the revision "
            "carries the DATA LAYER's contract: %r" % reqs)
        self.assertNotIn(
            "/api/quote/{symbol}", reqs,
            "the revision must not carry the contract of ANOTHER file: the "
            "worker would be told to write the data layer to a contract "
            "about the server. reqs=%r" % reqs)

    def test_the_revision_replaces_the_piece_that_produced_that_file(self) -> None:
        """THE CHAIN. The revision is a revision OF that file's piece."""
        result = self._open()
        self.assertNotIn("error", result, result)
        rev = self.store.get_subtask(result["subtask_id"])
        self.assertEqual(
            self.fetcher.id, str(rev.spec.get("revision_of") or ""),
            "the revision replaces the piece that produced the file the "
            "customer named, so the chain is that file's chain")

    def test_the_output_line_names_the_file_the_customer_named(self) -> None:
        """ONE work order, ONE file path."""
        result = self._open()
        rev = self.store.get_subtask(result["subtask_id"])
        reqs = self._requirements(rev)
        self.assertNotIn(
            "server/main.py", reqs,
            "the requirements must not name another file's output path: a "
            "work order that says 'write data/fetcher.py' and 'Output: "
            "server/main.py' is two work orders. reqs=%r" % reqs)

    # -- the kept invariants ---------------------------------------------

    def test_a_change_about_a_file_with_a_passed_piece_is_unchanged(self):
        """THE ORDINARY CASE. It still works exactly as it did."""
        result = self._open(target="server/main.py",
                            text="the app does not start; server/main.py "
                                 "raises on import")
        self.assertNotIn("error", result, result)
        rev = self.store.get_subtask(result["subtask_id"])
        self.assertEqual(
            self.server.id, str(rev.spec.get("revision_of") or ""),
            "the revision replaces the piece the customer received")
        self.assertIn(
            "/api/quote/{symbol}", self._requirements(rev),
            "the server's own contract is carried")
        self.assertEqual(
            "jobs/%s/server/main.py" % self.task.id,
            str(rev.spec.get("output_path") or ""),
            "the revision is about the file the customer named")

    def test_the_path_of_the_named_file_is_unchanged(self):
        """THE PATH (v2.2.374) still holds."""
        result = self._open()
        rev = self.store.get_subtask(result["subtask_id"])
        self.assertEqual(
            "jobs/%s/data/fetcher.py" % self.task.id,
            str(rev.spec.get("output_path") or ""),
            "the revision is about the file the customer named")
        self.assertIn(
            "jobs/%s/data/fetcher.py" % self.task.id,
            str(self.spec.get("brief") or ""),
            "the assignment names the exact path to write")


if __name__ == "__main__":
    unittest.main()
