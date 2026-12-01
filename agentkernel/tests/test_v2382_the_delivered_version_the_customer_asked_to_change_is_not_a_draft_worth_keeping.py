"""THE DELIVERED VERSION THE CUSTOMER ASKED TO CHANGE IS NOT A DRAFT WORTH
KEEPING (v2.2.382).

Found LIVE, in the operator's own Northwind Labs job (company
``178ad5f5cb64``, job ``48f3ba8f-e02f-4f17-9d46-4a391bb33de7``), round 3,
measured on the deployed v2.2.381 build on 2026-12-01.

WHAT HAPPENED
-------------

The customer asked for a change in ``server/main.py``: the quote route
answered 500 because the server awaited a data layer that is not
awaitable::

    File ".../server/main.py", line 169, in get_quote
      rows = await fetch_quotes([clean])
    TypeError: object list can't be used in 'await' expression

The Engineer did exactly what was asked: it took the ``await`` off. The
file it wrote was CORRECT -- and the kernel threw it away::

    kept the best draft for jobs/48f3ba8f-.../server/main.py: the
        candidate was worse (it is shorter than the draft already on
        disk (1014 words < 1016 words))

Two words shorter. Removing ``await`` makes a file SHORTER, and the
keep-the-best rule -- with no deterministic checks to compare, the only
signal is SIZE -- calls a shorter candidate strictly worse. So the
delivered version stayed on disk, the fix was never made, and the
customer's package kept answering 500.

THE RULE
--------

**The delivered version the customer asked to change is not a draft worth
keeping.** It is the baseline of the change, not a candidate for it, and
a change that removes code is SUPPOSED to be shorter.

This is the third member of one family:

* v2.2.329 -- a file that is not WHOLE is not a draft worth keeping;
* v2.2.331 -- a file that is the version the QC REJECTED is not a draft
  worth keeping;
* **v2.2.382 -- a file that is the DELIVERED version the CUSTOMER asked
  to change is not a draft worth keeping.**

The marker is the piece's own ``spec.change_request``: the kernel writes
it when it builds the piece for a customer change, so the reader is a
fact about the piece and not a guess.

This test fails on the old tree on the ASSERTION and not on an import.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import changes as changes_contract  # noqa: E402
from agentkernel import paths as job_paths  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402

CID = "co-v2382"
NAME = "server/main.py"
#: The data layer the module under test imports. It is a FILE IN THE JOB,
#: so the kernel's own import check can RUN the module and find out that
#: it imports cleanly -- which is what lets the keep-the-best comparison
#: reach the file on disk instead of short-circuiting on "this is not a
#: deliverable".
FETCHER = (
    "def fetch_quotes(symbols):\n"
    "    return [{'symbol': s, 'price': 1.0} for s in symbols]\n")
#: The delivered version the customer asked to change: it holds the
#: ``await`` that has to go.
DELIVERED = (
    "from data.fetcher import fetch_quotes\n"
    "\n"
    "\n"
    "async def get_quote(symbol):\n"
    "    rows = await fetch_quotes([symbol])\n"
    "    return rows[0]\n")
#: The worker's rewrite: the SAME file with the ``await`` taken off. It is
#: ONE word SHORTER, and that is the whole point of the change.
FIXED = (
    "from data.fetcher import fetch_quotes\n"
    "\n"
    "\n"
    "async def get_quote(symbol):\n"
    "    rows = fetch_quotes([symbol])\n"
    "    return rows[0]\n")


class _Stub:
    def __init__(self) -> None:
        self.calls: list[dict] = []


class _Harness:
    """A job, the delivered piece, the CUSTOMER-CHANGE piece, and the file.

    The harness models the live shape exactly: the file on disk is the
    DELIVERED version, the piece was built by a CUSTOMER CHANGE REQUEST
    (its spec carries ``change_request``), the piece it replaces is the
    piece that shipped, and the delivered version is in the snapshot
    folder ``.versions/v1/`` -- which is where the kernel reads the
    BEFORE of a change from.

    ``change_request`` says whether the piece is a customer change. When
    it is not, the keep-the-best rule must still protect the file.
    ``settled`` says whether the file on disk is a SHIPPED deliverable:
    a shipped file is final and the write is refused before the
    comparison, unless the customer's change request opens it again.
    """

    def __init__(self, case: unittest.TestCase, on_disk: str,
                 change_request: str = "", role: str = "NotARole",
                 settled: bool = True) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        case.addCleanup(lambda: tmp.cleanup())
        old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = tmp.name
        case.addCleanup(_Harness._restore_env, old)
        self.root = Path(tmp.name)
        company_root = job_paths.resolve_company_root(CID)
        (company_root / "workspace" / "jobs").mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(str(company_root / "tasks.json"))
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)

        job = job_paths.job_dir(CID, self.task.id)
        # The data layer the module imports, in the job and in the
        # delivered version's snapshot.
        for folder in (job, job / ".versions" / "v1"):
            (folder / "data").mkdir(parents=True, exist_ok=True)
            (folder / "data" / "fetcher.py").write_text(
                FETCHER, encoding="utf-8")

        self.path = (job / NAME)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(on_disk, encoding="utf-8")
        # THE DELIVERED VERSION. This is the BEFORE of the change: it is
        # what the customer received, and it is what the reader compares
        # the file on disk against.
        snap = (job / ".versions" / "v1" / NAME)
        snap.parent.mkdir(parents=True, exist_ok=True)
        snap.write_text(on_disk, encoding="utf-8")

        # The piece that produced the delivered version.
        self.old = Subtask.new(
            parent_id=self.task.id, assigned_to=role,
            title="write %s" % NAME,
            spec={"output_path": "jobs/%s/%s" % (self.task.id, NAME)})
        self.old.deliverable_path = "jobs/%s/%s" % (self.task.id, NAME)
        if settled:
            # SHIPPED. A delivered file is final: the write is refused
            # before the comparison, unless the customer's change request
            # opens it again (v2.2.85).
            self.old.transition(SubtaskState.PASSED, by="QC")
        self.store.save_subtask(self.old)

        # The piece the kernel built for the CUSTOMER'S CHANGE.
        spec: dict = {
            "output_path": "jobs/%s/%s" % (self.task.id, NAME),
            "revision_of": self.old.id,
            "qc_feedback": "the customer asked for a change",
        }
        self.cr_id = ""
        if change_request:
            # The change request is a real one, in the real store, with the
            # status the kernel uses while the company is on it -- that is
            # what makes a delivered file writable again (v2.2.85).
            self.cr_id = change_request
            spec["change_request"] = change_request
            spec["base_version"] = 1
            spec["target_file"] = NAME.split("/")[-1]
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to=role,
            title="change %s" % NAME, spec=spec)
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(self.sub)
        if self.cr_id:
            cr_store = changes_contract.store_for(CID)
            cr_store.add(changes_contract.ChangeRequest(
                id=self.cr_id, task_id=self.task.id,
                kind=changes_contract.KIND_CHANGE,
                text="the customer asked for a change",
                status=changes_contract.STATUS_WORKING,
                version=1, subtask_id=self.sub.id, target=NAME))

        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = CID
        case.addCleanup(self.close)
        self.written: set[str] = set()

    def ctx(self) -> ToolContext:
        return ToolContext(
            role="Programmer", company_id=CID, bus=self.bus, tasks=self.store,
            state=_Stub(), meter=None, current_task_id=self.task.id,
            current_subtask_id=self.sub.id, turn_written_paths=self.written)

    def write(self, content: str) -> dict:
        from agentkernel.tools import _write_file
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_write_file.fn(
                {"path": "jobs/%s/%s" % (self.task.id, NAME),
                 "content": content}, self.ctx()))
        finally:
            loop.close()

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _restore_env(old: str | None) -> None:
        if old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = old


class TestTheDeliveredVersionIsNotKept(unittest.TestCase):
    """THE FIX."""

    def test_the_change_of_a_delivered_file_lands(self) -> None:
        """THE LIVE CASE. The delivered bytes won every comparison."""
        harness = _Harness(self, DELIVERED, change_request="69aefb16-65fd")
        out = harness.write(FIXED)
        self.assertNotIn(
            "kept_existing", out,
            "the file on disk was the DELIVERED version the customer asked "
            "to change, so it is not a draft worth keeping: it is the "
            "baseline of the change, not a candidate for it, and a change "
            "that removes code is SUPPOSED to be shorter. The rule kept the "
            "delivered bytes because the fix was shorter, so the fix was "
            "never made. out=%r" % (out,))
        self.assertIn("rows = fetch_quotes([symbol])",
                      harness.path.read_text(encoding="utf-8"),
                      "the rewrite did not land on disk")

    def test_the_reader_asks_about_the_delivered_version(self) -> None:
        """The reader is a fact about the piece, not a guess."""
        from agentkernel.tools import (
            _the_file_on_disk_is_the_version_the_customer_asked_to_change)
        harness = _Harness(self, DELIVERED, change_request="69aefb16-65fd")
        ctx = harness.ctx()
        self.assertTrue(
            _the_file_on_disk_is_the_version_the_customer_asked_to_change(
                ctx, harness.task.id, "jobs/%s/%s" % (harness.task.id, NAME)),
            "the piece was built for a customer change, and the file on "
            "disk is still the delivered version the customer asked to "
            "change")


class TestTheOldCasesStillHold(unittest.TestCase):
    """A change that widens a rule must also prove the old case works."""

    def test_a_file_nobody_asked_to_change_is_still_kept(self) -> None:
        """THE OLD CASE. Keep-the-best still protects a good draft."""
        harness = _Harness(self, DELIVERED, settled=False)
        out = harness.write(FIXED)
        self.assertIn(
            "kept_existing", out,
            "the keep-the-best rule still protects a draft that nobody "
            "asked to change: a shorter rewrite of a good file must not "
            "replace it. out=%r" % (out,))

    def test_the_worker_own_draft_is_still_compared(self) -> None:
        """THE OLD CASE. The worker's OWN second draft is a draft."""
        from agentkernel.tools import (
            _the_file_on_disk_is_the_version_the_customer_asked_to_change)
        harness = _Harness(self, DELIVERED, change_request="69aefb16-65fd")
        ctx = harness.ctx()
        harness.written.add("jobs/%s/%s" % (harness.task.id, NAME))
        self.assertFalse(
            _the_file_on_disk_is_the_version_the_customer_asked_to_change(
                ctx, harness.task.id, "jobs/%s/%s" % (harness.task.id, NAME)),
            "the file on disk is now the worker's OWN draft, so it is a draft "
            "worth keeping and the comparison applies to it")

    def test_a_changed_file_is_not_the_delivered_version(self) -> None:
        """THE MARKER IS THE BYTES. A file that was changed is not it."""
        from agentkernel.tools import (
            _the_file_on_disk_is_the_version_the_customer_asked_to_change)
        harness = _Harness(self, DELIVERED, change_request="69aefb16-65fd")
        harness.path.write_text(
            DELIVERED + "\n# touched by something else\n", encoding="utf-8")
        ctx = harness.ctx()
        self.assertFalse(
            _the_file_on_disk_is_the_version_the_customer_asked_to_change(
                ctx, harness.task.id, "jobs/%s/%s" % (harness.task.id, NAME)),
            "the file on disk is NOT byte for byte the delivered version, so "
            "it is not the delivered version the customer asked to change")

    def test_a_change_request_that_is_not_working_is_not_the_change(self) -> None:
        """THE MARKER IS A WORKING REQUEST. A finished one is history."""
        from agentkernel.tools import (
            _the_file_on_disk_is_the_version_the_customer_asked_to_change)
        harness = _Harness(self, DELIVERED, change_request="69aefb16-65fd")
        store = changes_contract.store_for(CID)
        cr = store.get("69aefb16-65fd")
        assert cr is not None
        cr.status = changes_contract.STATUS_FAILED
        store.save(cr)
        ctx = harness.ctx()
        self.assertFalse(
            _the_file_on_disk_is_the_version_the_customer_asked_to_change(
                ctx, harness.task.id, "jobs/%s/%s" % (harness.task.id, NAME)),
            "the change request FAILED, so the company is not on it any "
            "more, and the file on disk is the deliverable again")


if __name__ == "__main__":
    unittest.main()
