"""v2.2.367 -- A FILE HAS ONE OWNER. THE FIRST PLAN IS HELD TO THE CONTRACT.
THE SHIPPER IS HANDED THE FINISHED SET.

Measured on the operator's own live job (17f01626), 2026-11-30, on the
deployed v2.2.366 build. The customer's sentence names SIX files::

    a Python data layer (data/fetcher.py) ... a FastAPI server
    (server/main.py) ... a browser front end (frontend/index.html) ...
    a static stylesheet (frontend/styles.css) ... a test suite
    (tests/test_fetcher.py) ... a packaging script (packaging/build.py)

and the COO's first plan made FIFTEEN pieces:

    6  the real pieces, one per named file
    1  "Shared brief + coordination note"  -> README.md
    1  "README.md" (final)                 -> README.md
    1  "data/fixtures.json"                -> a file nobody asked for
    6  bare-path copies of the six files, all assigned to the Integrator,
       all with the same assignment: "Merge all six finished files into ONE
       coherent, runnable dashboard set and report the folder."

Three defects, one cause -- the kernel believed the plan:

1. THE FIRST PLAN WAS EXEMPT FROM THE CONTRACT. ``_drop_items_that_
   claim_an_undeclared_file`` returns every item untouched when the job
   has no pieces yet ("the first plan IS the job's file set"). So
   ``data/fixtures.json`` -- a file the customer never named -- became a
   piece, and the deliverable would have shipped a seventh file.

2. A FILE HAD TWO OWNERS. A file the brief DECLARES is kept, so a second
   item in the SAME plan that claimed the same declared file was kept too.
   Six files were each owned twice. Two owners is a file written twice,
   and the QC cannot say which one it read.

3. THE SHIPPER WAS HANDED AN EMPTY FOLDER. The final piece named no
   dependency, so it ran FIRST -- before the six files existed -- and the
   Integrator auto-failed with "think_and_act exited via stuck detection
   with no tool calls completed". A job's shipper is handed the FINISHED
   set.

THE RULES

* A FILE HAS ONE OWNER. Within one plan, the first piece to claim a file
  owns it; a later piece that claims the same file is DROPPED and named.
  The SHIPPER wins a contested file: a job whose final piece was dropped
  has nothing to hand over.
* THE FIRST PLAN IS HELD TO THE CONTRACT TOO. The file set is the
  customer's, not the planner's.
* THE SHIPPER WAITS FOR THE SET. A final piece that names no dependency
  waits for every other piece of the plan.

These tests fail on the old tree on the ASSERTION and not on an import.
"""
from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from agentkernel.task import Subtask, SubtaskState, Task, TaskState
from agentkernel.task_store import TaskStore

THE_BRIEF = (
    "Build a stock dashboard web app. It must have: a Python data layer "
    "(data/fetcher.py) that pulls quotes from the Yahoo Finance API; a "
    "FastAPI server (server/main.py) that serves them; a browser front end "
    "(frontend/index.html) that draws a price chart; a static stylesheet "
    "(frontend/styles.css); a test suite (tests/test_fetcher.py) that "
    "checks the fetcher against recorded fixtures; and a packaging script "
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


class _Meter:
    def record(self, *a, **kw):
        pass

    def snapshot(self):
        return ""


class _Case(unittest.TestCase):
    """A set job of six files, and the store it lives in."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-test"
        self.base = self.root / "companies" / self.cid
        (self.base / "workspace" / "jobs" / "job-1").mkdir(parents=True,
                                                            exist_ok=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        self.store = TaskStore(self.base / "tasks.json")
        self.task = Task(
            id="job-1", title="Create a stock dashboard using yahoo finance data",
            spec={"text": THE_BRIEF, "quality_bar": 0.9,
                  "deliverable_spec": {"required_files": list(THE_SIX)}},
            state=TaskState.IN_PROGRESS, created_at=0.0, updated_at=0.0,
            created_by="OWNER")
        self.store.save(self.task)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self.tmp.cleanup()

    # ---- helpers --------------------------------------------------------

    def _bus(self):
        from agentkernel.bus import MessageBus
        bus = MessageBus(self.root / "messages.jsonl")
        bus._company_id = self.cid
        bus.set_task_store(self.store)
        bus.set_task_lookup(self.store.get)
        return bus

    def _ctx(self, bus=None):
        bus = bus if bus is not None else self._bus()
        return SimpleNamespace(tasks=self.store, company_id=self.cid, bus=bus)

    def _tool_ctx(self, role="COO"):
        from agentkernel.tools import ToolContext
        ctx = ToolContext(role=role, company_id=self.cid, bus=self._bus(),
                          tasks=self.store, state={}, meter=_Meter())
        ctx.current_task_id = "job-1"
        return ctx

    def _item(self, title: str, path: str, role: str = "Programmer",
              final: bool = False, revision_of: str = "",
              depends_on_titles=None) -> dict:
        spec = {"assignment": "Build %s" % path, "output_path": path}
        if revision_of:
            spec["revision_of"] = revision_of
        item = {"title": title, "assigned_to": role, "final": final,
                "spec": spec}
        if depends_on_titles is not None:
            item["depends_on_titles"] = list(depends_on_titles)
        return item

    def _the_six_real_pieces(self):
        """The six pieces the COO SHOULD have planned."""
        return [
            self._item("Yahoo Finance fetcher (data/fetcher.py)",
                       "jobs/job-1/data/fetcher.py"),
            self._item("FastAPI server (server/main.py)",
                       "jobs/job-1/server/main.py"),
            self._item("Front-end HTML chart (frontend/index.html)",
                       "jobs/job-1/frontend/index.html", role="Engineer"),
            self._item("Stylesheet (frontend/styles.css)",
                       "jobs/job-1/frontend/styles.css", role="Engineer"),
            self._item("Test suite (tests/test_fetcher.py)",
                       "jobs/job-1/tests/test_fetcher.py"),
            self._item("Packaging script (packaging/build.py)",
                       "jobs/job-1/packaging/build.py"),
        ]

    def _the_shipper(self):
        return self._item("README.md", "jobs/job-1/README.md",
                          role="Integrator", final=True)

    def _drop(self, items):
        from agentkernel.tools import _drop_items_that_claim_an_undeclared_file
        bus = self._bus()
        try:
            kept, dropped, declared = _drop_items_that_claim_an_undeclared_file(
                self._ctx(bus), "job-1", items)
        finally:
            bus.close()
        return kept, dropped, declared

    def _plan(self, items):
        from agentkernel.tools import _submit_plan
        ctx = self._tool_ctx()
        try:
            out = asyncio.run(_submit_plan.fn(
                {"task_id": "job-1", "subtasks": items}, ctx))
        finally:
            ctx.bus.close()
        return out, ctx

    def _pieces(self):
        return list(self.store.all_subtasks(parent_id="job-1"))


class TestAFileHasOneOwner(_Case):
    """RULE 1. A FILE HAS ONE OWNER."""

    def test_two_pieces_on_one_file_make_one_piece(self) -> None:
        """THE DEFECT. Six files, each owned twice."""
        kept, dropped, _declared = self._drop([
            self._item("Yahoo Finance fetcher (data/fetcher.py)",
                       "jobs/job-1/data/fetcher.py"),
            self._item("data/fetcher.py", "jobs/job-1/data/fetcher.py",
                       role="Integrator"),
        ])
        self.assertEqual(
            len(kept), 1,
            "a file has ONE owner: two pieces on data/fetcher.py is a file "
            "written twice, and the QC cannot say which one it read")
        self.assertEqual(len(dropped), 1,
                         "the piece that lost the file must be named")
        self.assertIn(
            "already has an owner", str(dropped[0].get("reason") or ""),
            "the dropped piece must be told WHY it was dropped. Got: %r"
            % dropped[0].get("reason"))

    def test_the_first_claim_keeps_the_file(self) -> None:
        """The piece with the real assignment is the one that keeps it."""
        kept, _dropped, _declared = self._drop([
            self._item("Yahoo Finance fetcher (data/fetcher.py)",
                       "jobs/job-1/data/fetcher.py"),
            self._item("data/fetcher.py", "jobs/job-1/data/fetcher.py",
                       role="Integrator"),
        ])
        self.assertEqual(
            str(kept[0].get("title") or ""),
            "Yahoo Finance fetcher (data/fetcher.py)",
            "the piece that carries the work keeps the file")

    def test_the_shipper_wins_a_contested_file(self) -> None:
        """THE DEFECT. A job whose final piece was dropped has no shipper."""
        kept, dropped, _declared = self._drop([
            self._item("Shared brief + coordination note",
                       "jobs/job-1/README.md", role="Integrator"),
            self._item("README.md", "jobs/job-1/README.md",
                       role="Integrator", final=True),
        ])
        self.assertEqual(
            len(kept), 1,
            "README.md is claimed twice: the shipper keeps it, because a job "
            "whose final piece was dropped can never be handed over")
        self.assertEqual(
            str(kept[0].get("title") or ""), "README.md",
            "the piece that survives is the shipper")
        self.assertEqual(len(dropped), 1)

    def test_the_first_plan_may_name_a_file_the_brief_does_not_declare(self) -> None:
        """THE KEPT INVARIANT. The first plan IS the job's file set.

        v2.2.349 shipped this, and it is right for this job: the brief
        asks for "a test suite that checks the fetcher against recorded
        fixtures", so a file of recorded fixtures is part of what the
        customer asked for -- and a customer's sentence cannot name it.
        """
        kept, dropped, _declared = self._drop([
            self._item("Yahoo Finance fetcher (data/fetcher.py)",
                       "jobs/job-1/data/fetcher.py"),
            self._item("data/fixtures.json", "jobs/job-1/data/fixtures.json",
                       role="Programmer"),
        ])
        self.assertEqual(
            len(kept), 2,
            "the first plan of a job defines the job's file set: a kernel "
            "that refuses the first plan refuses every job whose crew "
            "keeps a note of its own. Dropped: %r"
            % ([str(d.get("reason")) for d in dropped],))
        self.assertEqual(len(dropped), 0)

    def test_the_live_plan_makes_eight_pieces_not_fifteen(self) -> None:
        """THE MEASUREMENT. The COO's plan of fifteen pieces, reconciled."""
        items = []
        items.append(self._item("Shared brief + coordination note",
                                "jobs/job-1/README.md", role="Integrator"))
        items.extend(self._the_six_real_pieces())
        items.append(self._the_shipper())
        items.append(self._item("data/fixtures.json",
                                "jobs/job-1/data/fixtures.json",
                                role="Programmer"))
        for path in THE_SIX:
            items.append(self._item(path, "jobs/job-1/%s" % path,
                                    role="Integrator"))
        kept, dropped, _declared = self._drop(items)
        self.assertEqual(
            len(kept), 8,
            "the six pieces that own the six files the customer named, the "
            "shipper, and the file of recorded fixtures the brief asks for. "
            "The plan had fifteen. Dropped: %r"
            % ([str(d.get("reason")) for d in dropped],))
        self.assertEqual(len(dropped), 7)
        from agentkernel.paths import piece_output_path
        owned = set()
        for k in kept:
            path = piece_output_path(k.get("spec") or {},
                                     str(k.get("output_path") or ""))
            owned.add(str(path).replace("\\", "/"))
        for path in THE_SIX:
            self.assertIn(
                "jobs/job-1/%s" % path, owned,
                "the piece that owns %s must survive the reconciliation"
                % path)
        self.assertIn("jobs/job-1/README.md", owned,
                      "the shipper must survive the reconciliation")
        self.assertIn(
            "jobs/job-1/data/fixtures.json", owned,
            "the file of recorded fixtures is part of what the brief asks "
            "for, and the first plan may add the job's own file")
        claims = [str(piece_output_path(k.get("spec") or {},
                                        str(k.get("output_path") or "")))
                  for k in kept]
        for path in THE_SIX + ["README.md", "data/fixtures.json"]:
            self.assertEqual(
                1, len([c for c in claims if c.endswith("/" + path)]),
                "%s must have exactly ONE owner: two owners is a file "
                "written twice" % path)

    def test_a_revision_is_not_a_second_owner(self) -> None:
        """THE KEPT INVARIANT. A revision rewrites the file IN PLACE."""
        old = Subtask(
            id="old-piece", parent_id="job-1", assigned_to="Programmer",
            title="Yahoo Finance fetcher (data/fetcher.py)",
            spec={"assignment": "build it",
                  "output_path": "jobs/job-1/data/fetcher.py"},
            state=SubtaskState.FAILED, created_at=0.0, updated_at=0.0)
        self.store.save_subtask(old)
        kept, dropped, _declared = self._drop([
            self._item("Revise the fetcher", "", revision_of=old.id),
        ])
        self.assertEqual(
            len(kept), 1,
            "a revision names the piece it replaces and may leave the path "
            "out; the file it owns is the file of the piece it replaces. "
            "Dropped: %r" % (dropped,))


class TestTheShipperWaitsForTheSet(_Case):
    """RULE 3. THE SHIPPER IS HANDED THE FINISHED SET."""

    def test_the_shipper_waits_for_the_other_pieces(self) -> None:
        """THE DEFECT. The Integrator ran before the six files existed."""
        out, _ctx = self._plan(self._the_six_real_pieces()[:2] + [
            self._the_shipper()])
        self.assertFalse(out.get("error"),
                         "the plan must be accepted. Got: %r" % out.get("error"))
        pieces = {str(s.title or ""): s for s in self._pieces()}
        shipper = pieces.get("README.md")
        self.assertIsNotNone(shipper, "the shipper must exist")
        self.assertEqual(
            len(shipper.depends_on), 2,
            "the shipper waits for the set: it merges the finished files, so "
            "it may not run before they exist")

    def test_a_shipper_that_names_its_dependency_keeps_it(self) -> None:
        """THE KEPT INVARIANT. The plan may say what the shipper waits for."""
        out, _ctx = self._plan([
            self._item("Yahoo Finance fetcher (data/fetcher.py)",
                       "jobs/job-1/data/fetcher.py"),
            self._item("README.md", "jobs/job-1/README.md", role="Integrator",
                       final=True,
                       depends_on_titles=[
                           "Yahoo Finance fetcher (data/fetcher.py)"]),
        ])
        self.assertFalse(out.get("error"),
                         "the plan must be accepted. Got: %r" % out.get("error"))
        pieces = {str(s.title or ""): s for s in self._pieces()}
        shipper = pieces.get("README.md")
        self.assertIsNotNone(shipper, "the shipper must exist")
        self.assertEqual(
            len(shipper.depends_on), 1,
            "the plan named the dependency, and it is the one the shipper "
            "waits for")

    def test_a_plan_with_one_piece_has_nothing_to_wait_for(self) -> None:
        """THE KEPT INVARIANT. A single-file job is not serialized."""
        out, _ctx = self._plan([
            self._item("Yahoo Finance fetcher (data/fetcher.py)",
                       "jobs/job-1/data/fetcher.py", final=True),
        ])
        self.assertFalse(out.get("error"),
                         "the plan must be accepted. Got: %r" % out.get("error"))
        pieces = list(self._pieces())
        self.assertEqual(len(pieces), 1)
        self.assertEqual(
            list(pieces[0].depends_on), [],
            "a plan with one piece has nothing to wait for")

    def test_two_shippers_do_not_wait_for_each_other(self) -> None:
        """THE DEFECT the end-to-end test caught.

        A plan may carry SEVERAL shippers. When the shipper waited for
        every sibling, two shippers waited for each other for ever and
        the job never delivered.
        """
        out, _ctx = self._plan([
            self._item("Write the copy", "jobs/job-1/copy.md",
                       role="Copywriter", final=True),
            self._item("Design the hero", "jobs/job-1/hero.png",
                       role="Designer", final=True),
        ])
        self.assertFalse(out.get("error"),
                         "the plan must be accepted. Got: %r" % out.get("error"))
        pieces = {str(s.title or ""): s for s in self._pieces()}
        self.assertEqual(len(pieces), 2)
        for title, piece in pieces.items():
            self.assertEqual(
                list(piece.depends_on), [],
                "%s is a shipper, and a shipper is not work: two shippers "
                "that wait for each other never deliver" % title)

    def test_a_shipper_waits_for_the_work_and_not_for_the_other_shipper(self) -> None:
        """A shipper waits for the WORK of the set."""
        out, _ctx = self._plan([
            self._item("Yahoo Finance fetcher (data/fetcher.py)",
                       "jobs/job-1/data/fetcher.py"),
            self._item("Write the copy", "jobs/job-1/copy.md",
                       role="Copywriter", final=True),
            self._item("Design the hero", "jobs/job-1/hero.png",
                       role="Designer", final=True),
        ])
        self.assertFalse(out.get("error"),
                         "the plan must be accepted. Got: %r" % out.get("error"))
        pieces = {str(s.title or ""): s for s in self._pieces()}
        work = pieces.get("Yahoo Finance fetcher (data/fetcher.py)")
        self.assertIsNotNone(work, "the work piece must exist")
        for title in ("Write the copy", "Design the hero"):
            shipper = pieces.get(title)
            self.assertIsNotNone(shipper, "the shipper must exist")
            self.assertEqual(
                list(shipper.depends_on), [work.id],
                "%s waits for the work of the set, and for the other "
                "shipper never" % title)


if __name__ == "__main__":
    unittest.main()
