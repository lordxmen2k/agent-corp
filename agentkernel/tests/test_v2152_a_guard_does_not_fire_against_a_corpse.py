"""v2.2.152: A GUARD AGAINST DUPLICATES MUST NOT FIRE AGAINST A CORPSE.

THE LIVE DEFECT
---------------
The Tico Coffee brew calculator on the deployed v2.2.151 build (task
``cfc2db7b``). The QC failed the Copywriter for a real content defect --
the copy contradicted the app it sat next to -- and the job never
recovered.

The CEO did exactly what the workflow says to do. Its message to the
COO read:

    Revision needed.
    Please call submit_plan ONCE with a replacement subtask per failed
    subtask: same role (Copywriter), spec.revision_of=cf15f583-...,
    spec.qc_feedback=<QC notes verbatim below>.

And the kernel answered:

    plan already locked for task cfc2db7b: 2 subtasks.
    Do NOT delegate to COO again.

So the job sat in ``qc_review`` with a **complete** deliverable on disk
-- ``app.js``, ``index.html``, ``styles.css`` and ``tips-copy.md``, all
four present -- one failed piece and one blocked piece, and no way
forward. The eval scored it 0.000: "the job did not ship before the
2400s timeout".

The Salt Creek teaser package (task ``f0da31e1``) died of the SAME
thing by the other door: the COO asked for a replacement piece and the
kernel answered "already_exists", because the replacement's title
overlapped the corpse's title by 50%. Then the turn ended, and the job
sat in ``qc_review`` with one file of two.

THE RULE
--------
**A piece that has FAILED owns nothing (v2.2.148) -- so a guard against
duplicates must not fire against one.**

* A LOCKED PLAN on a piece that failed is not a lock: the plan cannot
  complete, so the job needs a new one, and the revision machinery
  (v2.2.21, v2.2.24) already knows how to take it.
* The duplicate guard does not fire against a piece that has FAILED or
  been SUPERSEDED.
* And the recovery is a LOOP, so it is capped: one file may be handed
  to at most three replacement pieces in one job.

These tests fail on the pre-fix tree (v2.2.151).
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
from agentkernel.tools import ToolContext, _create_subtask, _send_message  # noqa: E402

try:
    from agentkernel.tools import MAX_REPLACEMENTS_PER_FILE  # noqa: E402
except ImportError:  # the pre-fix tree has no cap at all
    MAX_REPLACEMENTS_PER_FILE = 3

BRIEF = (
    "Build the Tico Coffee brew calculator. It must open and work by "
    "double-clicking index.html from disk (file://)\n"
    "\n"
    "Deliverable contract:\n"
    "  files: index.html, app.js, tips-copy.md\n"
    "  entry: index.html\n"
    "  package: zip\n"
)


class _StubState:
    def get(self, *_a: Any, **_k: Any) -> Any:
        return None

    def set(self, *_a: Any, **_k: Any) -> None:
        return None


class _Job:
    """A job with a two-piece plan, one piece of which has failed."""

    def __init__(self, tmp: str):
        self.root = Path(tmp)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("the brew calculator", spec={"text": BRIEF},
                             created_by="test")
        self.store.save(self.task)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = self.cid

        self.copy = Subtask.new(
            parent_id=self.task.id, assigned_to="Copywriter",
            title="Tips and micro-copy for brew calculator", final=False,
            spec={"brief": BRIEF,
                  "output_path": f"jobs/{self.task.id}/tips-copy.md"})
        self.prog = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="Build Tico Coffee brew calculator web app", final=True,
            spec={"brief": BRIEF,
                  "output_path": f"jobs/{self.task.id}/index.html"})
        for sub in (self.copy, self.prog):
            self.store.save_subtask(sub)
        self.folder = (self.root / "companies" / self.cid / "workspace" / "jobs"
                       / self.task.id)
        self.folder.mkdir(parents=True, exist_ok=True)
        for name in ("index.html", "app.js", "tips-copy.md"):
            (self.folder / name).write_text(f"/* {name} */", encoding="utf-8")
        self.plan = [{"subtask_id": self.copy.id, "title": self.copy.title},
                     {"subtask_id": self.prog.id, "title": self.prog.title}]
        self.bus.lock_plan(self.task.id, self.plan)

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    def tool_ctx(self, role: str = "CEO") -> ToolContext:
        return ToolContext(
            role=role, company_id=self.cid, bus=self.bus,
            tasks=self.store, state=_StubState(), meter=None,
            current_task_id=self.task.id, current_subtask_id="")

    def fail_the_copywriter(self) -> None:
        self.copy.transition(SubtaskState.RUNNING, by="harness")
        self.copy.transition(SubtaskState.IN_QC, by="Copywriter")
        self.copy.transition(SubtaskState.FAILED, by="QC")
        self.store.save_subtask(self.copy)

    def send(self, args: dict[str, Any], role: str = "CEO") -> dict[str, Any]:
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                _send_message.fn(args, self.tool_ctx(role)))
        finally:
            loop.close()

    def create(self, args: dict[str, Any],
               role: str = "COO") -> dict[str, Any]:
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                _create_subtask.fn(args, self.tool_ctx(role)))
        finally:
            loop.close()


class TestAGuardDoesNotFireAgainstACorpse(unittest.TestCase):
    """The job must be able to recover from a failed piece."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.h = _Job(self._tmp.name)
        self.addCleanup(self.h.close)

    # -- the plan lock -------------------------------------------------

    def test_a_dead_plan_does_not_lock_the_ceo_out(self) -> None:
        """THE defect: "plan already locked" on a plan that cannot finish."""
        self.h.fail_the_copywriter()
        out = self.h.send({"to": "COO", "kind": "request",
                           "task_id": self.h.task.id,
                           "body": {"text": "Revision needed. Please call "
                                           "submit_plan ONCE with a "
                                           "replacement subtask per failed "
                                           "subtask."}})
        self.assertNotIn("already_planned", out,
                         f"the CEO was locked out of a dead plan: {out}")
        self.assertNotIn("Do NOT delegate to COO again", str(out),
                         f"the CEO was told not to recover: {out}")

    def test_a_live_plan_still_locks_the_ceo_out(self) -> None:
        """The old case, unchanged: a duplicate plan is still refused."""
        out = self.h.send({"to": "COO", "kind": "request",
                           "task_id": self.h.task.id,
                           "body": {"text": "Plan it."}})
        self.assertIn("already_planned", out,
                      f"a duplicate plan must still be refused: {out}")
        self.assertIn("Do NOT delegate to COO again", str(out),
                      f"the refusal lost its instruction: {out}")

    # -- the duplicate guard -------------------------------------------

    def test_a_replacement_is_not_a_duplicate_of_a_corpse(self) -> None:
        """The Salt Creek door: "already_exists" against a failed piece."""
        self.h.fail_the_copywriter()
        out = self.h.create({
            "parent_id": self.h.task.id, "assigned_to": "Copywriter",
            "title": "Tips and micro-copy for brew calculator",
            "spec": {"brief": BRIEF,
                     "output_path": f"jobs/{self.h.task.id}/tips-copy.md",
                     "revision_of": self.h.copy.id}})
        self.assertNotIn("already_exists", out,
                         f"a replacement was refused as a duplicate: {out}")
        self.assertNotIn("error", out,
                         f"the replacement was refused: {out}")
        self.assertIn("subtask_id", out,
                      f"the replacement was not created: {out}")

    def test_a_duplicate_of_a_live_piece_is_still_refused(self) -> None:
        """The old case, unchanged: the same live piece is a duplicate."""
        out = self.h.create({
            "parent_id": self.h.task.id, "assigned_to": "Copywriter",
            "title": "Tips and micro-copy for brew calculator",
            "spec": {"brief": BRIEF,
                     "output_path": f"jobs/{self.h.task.id}/tips-copy.md"}})
        self.assertIn("already_exists", out,
                      f"a duplicate of a LIVE piece must still be refused: {out}")

    # -- the cap -------------------------------------------------------

    def test_the_replacement_loop_is_capped(self) -> None:
        """A loop needs a cap: the file, not the call."""
        self.h.fail_the_copywriter()
        for _ in range(MAX_REPLACEMENTS_PER_FILE):
            out = self.h.create({
                "parent_id": self.h.task.id, "assigned_to": "Copywriter",
                "title": "Tips and micro-copy for brew calculator",
                "spec": {"brief": BRIEF,
                         "output_path": f"jobs/{self.h.task.id}/tips-copy.md"}})
            self.assertNotIn("error", out,
                             f"a replacement inside the cap was refused: {out}")
            # the new piece fails too, so the next one is a replacement
            # of a corpse as well
            newest = self.h.store.get_subtask(out["subtask_id"])
            newest.transition(SubtaskState.RUNNING, by="harness")
            newest.transition(SubtaskState.IN_QC, by="Copywriter")
            newest.transition(SubtaskState.FAILED, by="QC")
            self.h.store.save_subtask(newest)
        out = self.h.create({
            "parent_id": self.h.task.id, "assigned_to": "Copywriter",
            "title": "Tips and micro-copy for brew calculator",
            "spec": {"brief": BRIEF,
                     "output_path": f"jobs/{self.h.task.id}/tips-copy.md"}})
        self.assertIn("error", out,
                      f"the replacement loop was not capped: {out}")
        self.assertIn("cap", str(out).lower(),
                      f"the refusal does not say it is the cap: {out}")


if __name__ == "__main__":
    unittest.main()
