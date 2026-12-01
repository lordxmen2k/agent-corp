"""THE REVIEWER GETS THE CUSTOMER'S CHANGE, NOT THE WORKER'S ASSIGNMENT (v2.2.378).

THE LIVE DEFECT, measured on the operator's own Northwind Labs job
(``48f3ba8f``), round 3, 2026-12-01.

The customer asked for a change to ``server/main.py``. The Engineer
repaired it (9,605 bytes that raise on import -> 9,609 that RUN) and
handed it to the reviewer. The reviewer refused to rule, and it said
exactly why:

    Cannot judge the revision: this request does not contain
    `previous_draft` (it is empty), so I cannot verify that only the
    requested change was made and the rest of main.py was left intact;
    also the visible content ends mid-line in the body of
    `fetch_quotes_batch`, so the tail of the file could not be
    inspected. Worker, please resubmit with the full current file
    content attached as previous_draft (the entire file, uncut) so the
    revision can be judged.

TWO COMPLAINTS, ONE CAUSE.

The review request's ``brief`` IS the worker's assignment -- the
revision brief, which says:

    2. THE CURRENT CONTENT IS ALREADY IN THIS MESSAGE:
       - the delivered text is in this message as `previous_draft`;

``previous_draft`` is the field the WORKER's dispatch carries. The
review request carries the before map under a different name
(``deliverable_previous_content``), so the reviewer went looking for a
field that is not there.

And the assignment is 4,728 characters of work orders ("WRITE TO THIS
ONE PATH", "Do NOT go looking for it") that the reviewer has no use
for -- and that eat the window the reviewer needs: with them, 9,442
characters were left for the previous version of the file, and it needs
10,026. So the old file arrived cut, and the reviewer's second
complaint was true.

THE RULES
---------

1. **THE REVIEWER GETS THE CUSTOMER'S CHANGE.** For a revision the
   review request's brief is the customer's own words plus the job's
   ORIGINAL brief -- the contract the change must keep. The worker's
   assignment stays the worker's: it is in the worker's dispatch, and
   it is where the field names belong.
2. **THE FILE UNDER REVIEW'S OWN PREVIOUS VERSION IS NOT CUT BY A
   CAP.** The before map's per-file cap (8,000) cut a 9,605-byte file
   at 83% -- so "the tail of the file could not be inspected" was true.
   The trim cuts to the window and says so; a second, smaller cap does
   not get to.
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

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


#: The customer's words, in the customer's words.
THE_CUSTOMER = ("the app you delivered does not start.\n\n"
                "I unpacked the zip, cd'd into the package root and ran\n\n"
                "    uvicorn server.main:app\n\n"
                "and it dies before it serves anything:\n\n"
                "    AssertionError: Cannot use `Query` for path param 'symbols'\n\n"
                "Please make it start, and keep the same routes.")

#: The worker's assignment -- what the brief used to be.
THE_ASSIGNMENT = (
    "THE CUSTOMER'S CHANGE (in their words -- this is the job):\n\n"
    + THE_CUSTOMER
    + "\n\n--- REVISION OF THE DELIVERED VERSION ---\n\n"
    "1. WRITE TO THIS ONE PATH -- the file the customer's change is about:\n\n"
    "   jobs/<id>/server/main.py\n\n"
    "2. THE CURRENT CONTENT IS ALREADY IN THIS MESSAGE:\n\n"
    "   - the delivered text is in this message as `previous_draft`;\n"
    "   - it is already on disk at the path above.\n\n"
    "   Do NOT go looking for it. Do not list directories, hash files,\n"
    "   compare copies or run python to inspect the workspace.\n")

#: The job's ORIGINAL brief -- the contract the change must keep.
THE_ORIGINAL = ("Build a stock dashboard: a data layer that reads Yahoo "
                 "Finance quotes, a frontend that shows them, and a packaging "
                 "script that assembles the release.")


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class _Harness:
    """A job with ONE file, and a revision of it."""

    def __init__(self, tmp: str, revision: bool = True):
        self.root = Path(tmp)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = self.cid
        self.task = Task.new("job", spec={"brief": THE_ORIGINAL},
                              created_by="OWNER")
        self.store.save(self.task)
        spec: dict[str, Any] = {
            "brief": THE_ASSIGNMENT if revision else THE_ORIGINAL,
            "output_path": f"jobs/{self.task.id}/server/main.py",
            "package_format": "zip",
            "deliverable_spec": {
                "required_files": ["server/main.py"],
                "entry": "server/main.py",
            },
            "requirements": ["Exposes /api/quote/{symbol}."],
        }
        if revision:
            spec["change_request"] = "cr1"
            spec["qc_feedback"] = THE_CUSTOMER
            spec["original_brief"] = THE_ORIGINAL
            spec["target_file"] = "main.py"
            spec["base_version"] = 1
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Engineer",
            title="FastAPI server - main.py (customer change)", final=True,
            spec=spec,
        )
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(self.sub)
        self.workspace = self.root / "companies" / self.cid / "workspace"
        self.folder = self.workspace / "jobs" / self.task.id
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "server").mkdir(parents=True, exist_ok=True)
        (self.folder / "server" / "main.py").write_text(
            "NEW VERSION " + ("the repaired text. " * 600), encoding="utf-8")
        if revision:
            from agentkernel.changes import (
                STATUS_WORKING, ChangeRequest, ChangeRequestStore,
                store_path, version_dir,
            )
            self.crs = ChangeRequestStore(store_path(self.cid))
            self.cr = ChangeRequest(
                id="cr1", task_id=self.task.id, kind="change",
                text=THE_CUSTOMER, requested_by="OWNER", created_at=1.0,
                status=STATUS_WORKING, version=2, subtask_id=self.sub.id)
            self.crs.add(self.cr)
            # The snapshot of what the customer received: a 12,000-character
            # previous version of the file the change is about.
            v1 = version_dir(self.cid, self.task.id, 1)
            v1.mkdir(parents=True, exist_ok=True)
            (v1 / "server").mkdir(parents=True, exist_ok=True)
            (v1 / "server" / "main.py").write_text(
                "OLD VERSION " + ("the delivered text. " * 600), encoding="utf-8")

    def ctx(self, role: str = "Engineer") -> ToolContext:
        return ToolContext(
            role=role, company_id=self.cid, bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=self.sub.id, turn_written_paths=set(),
        )

    def _qc_request_body(self) -> dict:
        """The body the kernel actually published to the QC."""
        log = self.root / "messages.jsonl"
        bodies = []
        for line in log.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception:  # noqa: BLE001
                continue
            if str(msg.get("to_role") or msg.get("to") or "") == "QC":
                body = msg.get("body")
                if isinstance(body, dict):
                    bodies.append(body)
        if not bodies:
            raise AssertionError("no QC request was published")
        return bodies[-1]

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old


class TestTheReviewerGetsTheCustomersChange(unittest.TestCase):
    """RULE 1: THE REVIEWER GETS THE CUSTOMER'S CHANGE."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _Harness(self._tmp.name, revision=True)

    def tearDown(self) -> None:
        self.h.close()
        self._tmp.cleanup()

    def _qc_request_body(self) -> dict:
        """The body the kernel actually published to the QC."""
        return self.h._qc_request_body()

    def _hand_over(self) -> dict:
        """The kernel's own hand-over -- the path the live job took."""
        from agentkernel.tools import _auto_hand_off_to_qc
        ctx = self.h.ctx()
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_auto_hand_off_to_qc(
                ctx, sub=self.h.sub,
                rel_path=f"jobs/{self.h.task.id}/server/main.py"))
        finally:
            loop.close()

    def test_the_reviewer_gets_the_customers_own_words(self) -> None:
        out = self._hand_over()
        self.assertTrue(out.get("handed"), out)
        brief = str(self._qc_request_body().get("brief") or "")
        self.assertIn(
            "Cannot use `Query` for path param 'symbols'", brief,
            "the reviewer must be shown WHAT was asked for: %s" % brief[:400])

    def test_the_reviewer_is_not_handed_the_workers_assignment(self) -> None:
        """THE LIVE DEFECT: the reviewer went looking for `previous_draft`."""
        out = self._hand_over()
        self.assertTrue(out.get("handed"), out)
        brief = str(self._qc_request_body().get("brief") or "")
        self.assertNotIn(
            "previous_draft", brief,
            "the review request does not carry `previous_draft`, so a brief "
            "that names it sends the reviewer looking for a field that is "
            "not there: %s" % brief[:400])
        self.assertNotIn(
            "Do NOT go looking for it", brief,
            "the worker's instructions are not the reviewer's contract: %s"
            % brief[:400])

    def test_the_reviewer_still_gets_the_contract_the_change_must_keep(self) -> None:
        out = self._hand_over()
        self.assertTrue(out.get("handed"), out)
        brief = str(self._qc_request_body().get("brief") or "")
        self.assertIn(
            "stock dashboard", brief,
            "the reviewer must still have the contract: %s" % brief[:400])


class TestAFirstDeliveryKeepsItsBrief(unittest.TestCase):
    """A piece that is not a revision keeps the brief it always had."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _Harness(self._tmp.name, revision=False)

    def tearDown(self) -> None:
        self.h.close()
        self._tmp.cleanup()

    def test_a_first_delivery_is_judged_against_the_jobs_brief(self) -> None:
        from agentkernel.tools import _auto_hand_off_to_qc
        ctx = self.h.ctx()
        loop = asyncio.new_event_loop()
        try:
            out = loop.run_until_complete(_auto_hand_off_to_qc(
                ctx, sub=self.h.sub,
                rel_path=f"jobs/{self.h.task.id}/server/main.py"))
        finally:
            loop.close()
        self.assertTrue(out.get("handed"), out)
        log = self.h.root / "messages.jsonl"
        bodies = []
        for line in log.read_text(encoding="utf-8").splitlines():
            try:
                msg = json.loads(line)
            except Exception:  # noqa: BLE001
                continue
            if str(msg.get("to_role") or "") == "QC":
                body = msg.get("body")
                if isinstance(body, dict):
                    bodies.append(body)
        self.assertTrue(bodies, "no QC request was published")
        brief = str(bodies[-1].get("brief") or "")
        self.assertIn(
            "stock dashboard", brief,
            "a first delivery is judged against the job's own brief: %s"
            % brief[:400])


class TestTheBeforeMapIsNotCutByACap(unittest.TestCase):
    """RULE 2: THE FILE UNDER REVIEW'S OWN PREVIOUS VERSION IS WHOLE."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _Harness(self._tmp.name, revision=True)

    def tearDown(self) -> None:
        self.h.close()
        self._tmp.cleanup()

    def test_the_previous_version_of_the_file_under_review_is_whole(self) -> None:
        from agentkernel.changes import version_dir
        from agentkernel.tools import _auto_hand_off_to_qc
        prev = version_dir(self.h.cid, self.h.task.id, 1)
        on_disk = (prev / "server" / "main.py").read_text(encoding="utf-8")
        self.assertGreater(len(on_disk), 8000,
                           "the fixture must be bigger than the old cap")
        self.assertGreater(len(on_disk), 12000,
                           "the fixture must be bigger than the old TOTAL cap")
        # The hand-over -- the path the live job took.
        ctx = self.h.ctx()
        loop = asyncio.new_event_loop()
        try:
            out = loop.run_until_complete(_auto_hand_off_to_qc(
                ctx, sub=self.h.sub,
                rel_path=f"jobs/{self.h.task.id}/server/main.py"))
        finally:
            loop.close()
        self.assertTrue(out.get("handed"), out)
        # THE REQUEST THE REVIEWER ACTUALLY GOT.
        body = self.h._qc_request_body()
        previous = body.get("deliverable_previous_content")
        self.assertIsInstance(previous, dict, body)
        self.assertIn("server/main.py", previous, sorted(previous))
        got = str(previous["server/main.py"])
        self.assertNotIn(
            "CUT BY THE KERNEL", got,
            "the previous version of the file under review must not be cut "
            "by a cap: the cut says nothing about what was left out")
        self.assertEqual(
            on_disk, got,
            "the previous version of the file under review must arrive "
            "WHOLE: it is %d characters and %d arrived"
            % (len(on_disk), len(got)))


if __name__ == "__main__":
    unittest.main()
