"""A revision is judged against the version it was asked to change.

v2.2.101.

THE LIVE DEFECT
---------------
The Tico Coffee landing page (``fd52ea79``) that the customer received
does not hang together. Its stylesheet styles eight classes the page
never uses (``.btn``, ``.wordmark-name``, ``.hero-cta``, ...) and
twenty-nine of the page's own classes have no rule at all. The kernel's
consistency gate knows this -- it is exactly what the gate is for.

Then the customer opened the Changes area and asked for one small edit.
The gate refused the revision's hand-off over those PRE-EXISTING
problems and told the worker::

    the deliverable does NOT hang together yet, so it was NOT handed to
    the reviewer. Fix every problem below, write the file again, and
    then hand it over

The worker then spent thirty tool calls rewriting the stylesheet to
"fix" the delivered version, hit the tool cap, and the revision could
not ship. **The customer could not change their own job** -- because the
job they already had was broken in a way the gate had already reported
and nobody had fixed.

THE RULE
--------
A revision's scope is the customer's change and nothing else. A problem
that was ALREADY in the delivered version belongs to the delivered
version. A problem the revision INTRODUCES is the revision's, and is
still refused.

A FIRST delivery has no base version, so it is judged as a whole -- the
rule that catches a broken deliverable before the customer ever sees it
is untouched.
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
from agentkernel.tools import ToolContext, _qc_handoff_problems  # noqa: E402

#: A page and a stylesheet that do NOT hang together: the stylesheet has
#: a rule for a class the page never uses. This is the delivered
#: version's problem, and it is the one that used to make every change
#: request unshippable.
PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<link rel="stylesheet" href="styles.css"></head>
<body><section class="hero"><h1>Fourteen farms, one roast</h1></section>
</body></html>
"""

STYLES = """.hero { padding: 3rem; }
.btn { border: 2px solid transparent; }
"""

#: The same set with a SECOND dead rule -- a problem the revision
#: introduced.
STYLES_WITH_A_NEW_DEAD_RULE = """.hero { padding: 3rem; }
.btn { border: 2px solid transparent; }
.price-table { width: 100%; }
"""


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class _Harness:
    """A DELIVERED job whose deliverable does not hang together."""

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
        # ONE subscription: the bus dispatches a role's message to its
        # first IDLE subscriber, so a second subscribe() would leave the
        # first inbox as the idle one.
        self.inbox = self.bus.subscribe("Programmer")
        self.task = Task.new("Tico Coffee Roasters landing page",
                             spec={"brief": "Build the page."},
                             created_by="OWNER")
        self.task.state = TaskState.DELIVERED
        self.store.save(self.task)
        self.page = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="the landing page", final=True,
            spec={"brief": "Build the page.",
                  "deliverable_spec": {
                      "required_files": ["index.html", "styles.css"],
                      "entry": "index.html"},
                  "output_path": f"jobs/{self.task.id}/index.html"})
        self.page.state = SubtaskState.PASSED
        self.page.deliverable_path = f"jobs/{self.task.id}/index.html"
        self.store.save_subtask(self.page)
        self.folder = (self.root / "companies" / self.cid / "workspace"
                        / "jobs" / self.task.id)
        self.folder.mkdir(parents=True, exist_ok=True)
        self._write(PAGE, STYLES)

    def _write(self, html: str, css: str) -> None:
        (self.folder / "index.html").write_text(html, encoding="utf-8")
        (self.folder / "styles.css").write_text(css, encoding="utf-8")

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def ctx(self, subtask_id: str) -> ToolContext:
        return ToolContext(
            role="Programmer", company_id=self.cid, bus=self.bus,
            tasks=self.store, state=_StubState(), meter=None,
            current_task_id=self.task.id, current_subtask_id=subtask_id)

    def ask_for_a_change(self, text: str = "add width: 100% to .hero") -> dict:
        from agentkernel.changes import open_change_request
        return asyncio.run(open_change_request(
            company_id=self.cid, task_id=self.task.id, text=text,
            tasks=self.store, bus=self.bus))


class TestTheRevisionIsJudgedAgainstItsBaseVersion(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self._tmp.cleanup()

    def test_the_delivered_version_is_still_refused_on_a_first_delivery(self):
        """The rule that catches a broken deliverable is untouched.

        The DELIVERED piece is judged as a whole: its stylesheet has a
        rule for a class the page never uses, and that is refused.
        """
        problems = _qc_handoff_problems(
            self.h.ctx(self.h.page.id), {})
        self.assertTrue(problems,
                        "the first delivery must still be judged as a whole")
        self.assertTrue(any("btn" in p for p in problems), problems)

    def test_a_pre_existing_problem_does_not_refuse_a_revision(self):
        """THE FIX. The revision is judged against its base version.

        On the old code this returned the ``.btn`` problem, the hand-off
        was refused, and the revision could never ship.
        """
        result = self.h.ask_for_a_change()
        sub_id = str(result["subtask_id"])
        problems = _qc_handoff_problems(self.h.ctx(sub_id), {})
        self.assertEqual(
            [], problems,
            "the problem the DELIVERED version already had is not the "
            "revision's problem -- the customer must be able to change "
            "their own job")

    def test_a_problem_the_revision_introduces_still_refuses_it(self):
        """The rule still catches what the revision itself breaks."""
        result = self.h.ask_for_a_change()
        sub_id = str(result["subtask_id"])
        # The worker adds a rule for a class the page never uses.
        self.h._write(PAGE, STYLES_WITH_A_NEW_DEAD_RULE)
        problems = _qc_handoff_problems(self.h.ctx(sub_id), {})
        self.assertTrue(problems,
                        "a problem THIS change introduced must be refused")
        self.assertTrue(any("price-table" in p for p in problems), problems)

    def test_a_revision_that_fixes_the_base_problem_is_not_refused(self):
        """The revision is not punished for improving the page."""
        result = self.h.ask_for_a_change()
        sub_id = str(result["subtask_id"])
        self.h._write(PAGE, ".hero { padding: 3rem; }\n")
        problems = _qc_handoff_problems(self.h.ctx(sub_id), {})
        self.assertEqual([], problems)

    def test_the_revision_records_the_version_it_was_asked_to_change(self):
        """The baseline is READ from the snapshot, not remembered."""
        result = self.h.ask_for_a_change()
        sub_id = str(result["subtask_id"])
        sub = self.h.store.get_subtask(sub_id)
        self.assertEqual(1, sub.spec.get("base_version"))
        snapshot = (self.h.folder / ".versions" / "v1" / "styles.css")
        self.assertTrue(snapshot.is_file(),
                        "the base version must be on disk to be read")


if __name__ == "__main__":
    unittest.main()
