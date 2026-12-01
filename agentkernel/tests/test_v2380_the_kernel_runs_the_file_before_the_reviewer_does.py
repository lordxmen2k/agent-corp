"""THE KERNEL RUNS THE FILE BEFORE THE REVIEWER RULES ON IT (v2.2.380).

THE LIVE DEFECT, measured on the operator's own Northwind Labs job
(``48f3ba8f``), round 3, 2026-12-01.

The customer asked for a change to ``server/main.py``: the delivered
file raised on import. The Engineer fixed it and handed it over. The
reviewer said:

    server/main.py does not start: the route /api/quotes/{symbols}
    declares 'symbols' as a plain string, but FastAPI 0.115 resolves
    that name to a path parameter and rejects it (the customer's
    'Cannot use Query for path param symbols' failure). Also, the module
    calls fetch_quotes_batch before its definition and never imports it,
    which is a NameError at request time.

**THE REVIEWER WAS WRONG, AND THE KERNEL KNEW IT.**

The kernel's OWN gate -- ``importable.the_file_cannot_be_imported`` --
ran on the very bytes the reviewer judged, and it said the file is
fine. Measured, in the container, on the bytes carried in the review
request:

    THE BYTES THE REVIEWER JUDGED: 9243 characters
    ---- THE CUSTOMER'S IMPORT (import server.main):
    IMPORTED OK
    routes: ['/', '/api/quote/{symbol}', '/api/quotes/{symbols}',
             '/docs', '/docs/oauth2-redirect', '/healthz',
             '/openapi.json', '/redoc']
    exit: 0

So the Engineer's repair was CORRECT: the file imports, and it serves
``/api/quote/{symbol}``. The reviewer invented a defect it could not
have run, the kernel accepted the invention, the piece failed, the
change was rolled back -- and the customer kept the version that does
not start.

THE RULE
--------

**1. THE KERNEL'S GATE IS THE AUTHORITY ON IMPORTABILITY.**

The reviewer reads bytes; the kernel RUNS them. A verdict that says
the file does not start cannot fail a file the kernel imported
cleanly: the verdict is refused, and the reviewer is asked again --
with the fact attached.

**2. THE FACT TRAVELS WITH THE REVIEW REQUEST.**

The reviewer is told what the kernel found, so it does not have to
guess: ``deliverable_import_check`` says whether the kernel ran the
file and what happened.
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

from agentkernel import tools  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


#: A file that imports cleanly.
A_GOOD_FILE = "VALUE = 1\n\n\ndef answer() -> int:\n    return VALUE\n"

#: The verdict the live reviewer wrote about a file that starts.
THE_FALSE_VERDICT = (
    "server/main.py does not start: the route /api/quotes/{symbols} "
    "declares 'symbols' as a plain string, but FastAPI 0.115 resolves that "
    "name to a path parameter and rejects it (the customer's 'Cannot use "
    "Query for path param symbols' failure).")

#: A verdict that names a REAL defect.
A_REAL_VERDICT = (
    "the response body has no 'price' key, so the front end renders an "
    "empty card. Add the price to the payload.")


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class _Harness:
    """One job, one piece, and a file on disk."""

    def __init__(self, tmp: str, text: str = A_GOOD_FILE):
        self.root = Path(tmp)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = self.cid
        self.task = Task.new("job", spec={"brief": "Build a server."},
                             created_by="OWNER")
        self.store.save(self.task)
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Engineer",
            title="FastAPI server - main.py", final=True,
            spec={"output_path": f"jobs/{self.task.id}/server/main.py",
                  "deliverable_spec": {
                      "required_files": ["server/main.py"],
                      "entry": "server/main.py"}})
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.sub.transition(SubtaskState.IN_QC, by="harness")
        self.sub.deliverable_path = f"jobs/{self.task.id}/server/main.py"
        self.store.save_subtask(self.sub)
        self.job = self.root / "companies" / self.cid / "workspace" / \
            "jobs" / self.task.id
        (self.job / "server").mkdir(parents=True, exist_ok=True)
        self.path = self.job / "server" / "main.py"
        self.path.write_text(text, encoding="utf-8")

    def ctx(self) -> ToolContext:
        return ToolContext(
            role="QC", company_id=self.cid, bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=self.sub.id, turn_written_paths=set())

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old


class TestTheGateIsTheAuthority(unittest.TestCase):
    """RULE 1: a verdict that contradicts the kernel's own gate is refused."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _Harness(self._tmp.name)
        from agentkernel import importable
        importable.clear_the_cache()
        self.addCleanup(importable.clear_the_cache)

    def tearDown(self) -> None:
        self.h.close()
        self._tmp.cleanup()

    def _rule(self, notes: str) -> dict:
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(tools._record_qc_verdict(
                self.h.sub, "fail", notes,
                f"jobs/{self.h.task.id}/server/main.py", self.h.ctx()))
        finally:
            loop.close()

    def test_a_verdict_that_contradicts_the_gate_is_refused(self) -> None:
        out = self._rule(THE_FALSE_VERDICT)
        self.assertTrue(
            out.get("refused"),
            "the verdict says the file does not start, and the kernel RAN "
            "it: the verdict must be REFUSED, not recorded: %r" % (out,))
        self.assertNotEqual(
            "failed", str(self.h.store.get_subtask(self.h.sub.id).state),
            "a refused verdict must not fail the piece")

    def test_a_real_defect_is_still_recorded(self) -> None:
        """The kept invariant: a verdict that names a real defect stands."""
        out = self._rule(A_REAL_VERDICT)
        self.assertFalse(
            out.get("refused"),
            "a verdict that names a real defect must not be refused: %r"
            % (out,))


class TestTheFactTravelsWithTheRequest(unittest.TestCase):
    """RULE 2: the reviewer is told what the kernel found."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _Harness(self._tmp.name)
        from agentkernel import importable
        importable.clear_the_cache()
        self.addCleanup(importable.clear_the_cache)

    def tearDown(self) -> None:
        self.h.close()
        self._tmp.cleanup()

    def test_the_review_request_carries_the_import_check(self) -> None:
        from agentkernel.tools import attach_review_input
        body: dict[str, Any] = {
            "text": "Deliverable ready for review.",
            "deliverable_path": f"jobs/{self.h.task.id}/server/main.py",
            "subtask_id": self.h.sub.id,
        }
        out = attach_review_input(self.h.ctx(), body, self.h.sub,
                                  self.h.task.id)
        self.assertIn(
            "deliverable_import_check", out,
            "the reviewer must be told what the kernel found: it reads "
            "bytes, and it must not have to guess whether they run: %r"
            % sorted(out.keys()))
        check = out.get("deliverable_import_check")
        self.assertIn("import", str(check).lower(), check)


if __name__ == "__main__":
    unittest.main()
