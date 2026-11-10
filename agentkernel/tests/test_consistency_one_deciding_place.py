"""The bus and the hand-off gate ask the SAME question.

v2.2.115.

THE LIVE DEFECT
---------------
The Tico Coffee job (``fd52ea79``), revision piece ``bb885f64``. The
customer asked for ONE declaration -- ``width: 100%`` in the
``.hero-cta`` rule of ``styles.css`` -- and the worker made exactly
that change.

Then the kernel's force-progress takeover ran and logged::

    force-progress: the code deliverable for fd52ea79 does not hang
    together -- telling the worker instead of handing it over

The DELIVERED version 1 already had two dead rules (``.wordmark-name``
and ``.contact-wrap``): rules for classes the page never uses, so they
apply to nothing. The worker was told to fix them, and it rewrote the
delivered stylesheet -- DELETING two rules the customer had already
approved -- and the change request never closed.

WHY
---
Two places asked "does this deliverable hang together?" and they asked
it DIFFERENTLY:

* ``bus.deliverable_problems`` called ``static_check.check_web_set``
  with NO baseline, so a REVISION was judged against NOTHING and every
  problem the DELIVERED version already had came back as the
  revision's;
* ``tools._deliverable_consistency`` -- the ONE deciding place the
  hand-off gate uses -- called ``static_check.new_findings(files,
  baseline)``, so a revision is judged against the version it was asked
  to change.

So the bus refused to hand the revision over over the DELIVERED
version's problems, while the gate would have let it through. Two
answers to one question, and the customer could not change their own
job.

THE RULE
--------
``bus.deliverable_problems`` asks the question through the ONE deciding
place, so the two cannot drift apart:

* a problem the BASE version already had is the delivered version's
  problem, not the revision's;
* a problem the revision INTRODUCED is the revision's, and is reported;
* a FIRST delivery (no base version) is judged as a whole -- the rule
  that catches a broken deliverable before the customer ever sees it is
  untouched.

These tests fail on the old code: the old bus asked ``check_web_set``
with no baseline, so it reported the delivered version's dead rule as
the revision's.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.changes import job_folder, version_dir  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import (  # noqa: E402
    ToolContext,
    _deliverable_consistency,
    _qc_handoff_problems,
)

#: The page the customer already has. Every class it uses has a rule.
PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<link rel="stylesheet" href="styles.css"></head>
<body><header class="wordmark"><a class="hero-cta" href="#buy">Buy</a>
</header></body></html>
"""

#: The stylesheet as DELIVERED: one rule for a class the page never
#: uses. That rule is inert, and it is the DELIVERED version's defect.
STYLES = """.wordmark { display: flex; }
.hero-cta { display: inline-block; }
.wordmark-name { letter-spacing: 0.02em; }
"""

#: The revision: it adds ONE more dead rule on top of the delivered one.
STYLES_WITH_A_NEW_DEAD_RULE = STYLES + ".contact-wrap { display: flex; }\n"

#: The exact sentences the checker writes. The detail is what makes "the
#: same problem" recognisable, so both sides of every comparison here
#: are produced by the same checker.
DEAD_WORDMARK = ("the stylesheet has a rule for 'wordmark-name' but nothing "
                 "in the page uses that class, so the rule applies to "
                 "nothing")
DEAD_CONTACT = ("the stylesheet has a rule for 'contact-wrap' but nothing "
                "in the page uses that class, so the rule applies to "
                "nothing")


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class _Harness:
    """A DELIVERED landing page, and a revision of it."""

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
        self.folder = job_folder(self.cid, self.task.id)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.write(PAGE, STYLES)

    def write(self, html: str, css: str) -> None:
        (self.folder / "index.html").write_text(html, encoding="utf-8")
        (self.folder / "styles.css").write_text(css, encoding="utf-8")

    def snapshot(self, version: int = 1) -> None:
        """Take the delivered version's snapshot, the way a change does.

        The baseline is READ from disk, never remembered, so the snapshot
        has to be really there.
        """
        dest = version_dir(self.cid, self.task.id, version)
        dest.mkdir(parents=True, exist_ok=True)
        for name in ("index.html", "styles.css"):
            (dest / name).write_text(
                (self.folder / name).read_text(encoding="utf-8"),
                encoding="utf-8")

    def open_a_revision(self, version: int = 1) -> Subtask:
        """The revision piece: the delivered spec, plus the base version."""
        spec = dict(self.page.spec or {})
        spec["base_version"] = version
        spec["revision_of"] = self.page.id
        spec["qc_feedback"] = ("In styles.css the .hero-cta rule has no "
                                "width rule. Add 'width: 100%' and change "
                                "nothing else.")
        sub = Subtask.new(parent_id=self.task.id, assigned_to="Programmer",
                          title="the landing page (customer change)",
                          final=True, spec=spec)
        sub.state = SubtaskState.READY
        self.store.save_subtask(sub)
        return sub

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


class TestThereIsOneDecidingPlace(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self._tmp.cleanup()

    def test_a_revision_is_not_refused_over_the_delivered_problem(self):
        """THE FIX. The dead rule is the DELIVERED version's problem.

        On the old code this returned the ``.wordmark-name`` problem,
        the force-progress takeover refused the hand-over, the worker
        rewrote the delivered stylesheet, and the change request could
        never close.
        """
        self.h.snapshot(1)
        sub = self.h.open_a_revision(1)
        problems = self.h.bus.deliverable_problems(self.h.task.id, sub)
        self.assertEqual(
            "", problems,
            "the problem the DELIVERED version already had is not the "
            "revision's problem -- the customer must be able to change "
            "their own job")

    def test_a_problem_the_revision_introduces_is_still_reported(self):
        """The rule still catches what the revision itself breaks."""
        self.h.snapshot(1)
        sub = self.h.open_a_revision(1)
        self.h.write(PAGE, STYLES_WITH_A_NEW_DEAD_RULE)
        problems = self.h.bus.deliverable_problems(self.h.task.id, sub)
        self.assertTrue(problems,
                        "a problem THIS change introduced must be reported")
        self.assertIn(DEAD_CONTACT, problems)
        self.assertNotIn(
            DEAD_WORDMARK, problems,
            "the delivered version's problem is still not the revision's")

    def test_a_first_delivery_is_still_judged_as_a_whole(self):
        """THE OLD CASE. No base version, so every problem is reported.

        This is the rule that catches a broken deliverable before the
        customer ever sees it, and it must be untouched.
        """
        problems = self.h.bus.deliverable_problems(self.h.task.id,
                                                    self.h.page)
        self.assertIn(
            DEAD_WORDMARK, problems,
            "the first delivery must still be judged as a whole")

    def test_a_set_that_is_not_a_web_set_says_nothing(self):
        """The check never invents a contract the brief did not ask for.

        A prose deliverable has no page and no stylesheet, so there is
        nothing for the checker to say about it.
        """
        spec = dict(self.h.page.spec or {})
        spec["deliverable_spec"] = {"required_files": ["notes.md"],
                                    "entry": "notes.md"}
        self.h.page.spec = spec
        self.h.store.save_subtask(self.h.page)
        (self.h.folder / "notes.md").write_text("# The notes\n",
                                               encoding="utf-8")
        problems = self.h.bus.deliverable_problems(self.h.task.id,
                                                    self.h.page)
        self.assertEqual("", problems)

    def test_the_bus_and_the_gate_agree_on_a_page_with_no_stylesheet(self):
        """A page that loads a stylesheet the deliverable does not hold.

        The checker says so -- the browser would get a 404 -- and BOTH
        paths must say it. This is the case that is easy to break by
        re-implementing the check.

        v2.2.268. THE DELIVERABLE IS WHAT SHIPS. The stylesheet is
        taken OFF DISK here, because a file that is in the package is
        part of the deliverable and the browser would NOT get a 404.
        Live proof -- the LumiGreet job (8d350c8a): the check called the
        PWA icons "not part of the deliverable" while they were in the
        archive, and the worker rewrote the manifest 705 times.
        """
        spec = dict(self.h.page.spec or {})
        spec["deliverable_spec"] = {"required_files": ["index.html"],
                                    "entry": "index.html"}
        self.h.page.spec = spec
        self.h.store.save_subtask(self.h.page)
        (self.h.folder / "styles.css").unlink()
        ctx = self.h.ctx(self.h.page.id)
        _findings, gate_problems, _judged = _deliverable_consistency(
            ctx, self.h.task.id, self.h.page.spec)
        self.assertTrue(gate_problems,
                        "the page loads a stylesheet it does not hold")
        bus_problems = self.h.bus.deliverable_problems(self.h.task.id,
                                                       self.h.page)
        self.assertEqual(
            "; ".join(gate_problems), bus_problems,
            "the bus and the gate must say the SAME thing about the same "
            "set")

    def test_the_bus_and_the_gate_give_the_same_answer(self):
        """THE ONE DECIDING PLACE. Two paths, one verdict.

        The bus is what the force-progress takeover asks, and the gate
        is what the hand-off asks. They must not disagree about the
        same set.
        """
        self.h.snapshot(1)
        sub = self.h.open_a_revision(1)
        ctx = self.h.ctx(sub.id)
        _findings, gate_problems, judged = _deliverable_consistency(
            ctx, self.h.task.id, sub.spec)
        self.assertTrue(judged, "the baseline must have been applied")
        self.assertEqual([], gate_problems)
        self.assertEqual(
            "", self.h.bus.deliverable_problems(self.h.task.id, sub))
        # and the hand-off gate asks the same question
        self.assertEqual([], _qc_handoff_problems(ctx, {}))

    def test_the_bus_and_the_gate_agree_about_a_new_problem(self):
        """And they agree about the problem the revision introduced."""
        self.h.snapshot(1)
        sub = self.h.open_a_revision(1)
        self.h.write(PAGE, STYLES_WITH_A_NEW_DEAD_RULE)
        ctx = self.h.ctx(sub.id)
        _findings, gate_problems, judged = _deliverable_consistency(
            ctx, self.h.task.id, sub.spec)
        self.assertTrue(judged, "the baseline must have been applied")
        self.assertEqual([DEAD_CONTACT], gate_problems)
        bus_problems = self.h.bus.deliverable_problems(self.h.task.id, sub)
        self.assertIn(DEAD_CONTACT, bus_problems)
        self.assertEqual(
            "; ".join(gate_problems), bus_problems,
            "the bus and the gate must say the SAME thing about the same "
            "set")


if __name__ == "__main__":
    unittest.main()
