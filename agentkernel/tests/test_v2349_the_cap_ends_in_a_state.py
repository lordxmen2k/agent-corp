"""v2.2.349 -- THE CAP ENDS IN A STATE, AND THE FILE SET IS FIXED.

THE MEASUREMENT
---------------
The NimbusDesk eval job (``9a17eb2c``), measured on the build that ships,
2026-11-25. The brief declares six files::

    Deliverable contract:
      files: nimbusdesk-app.html, nimbusdesk-app.css, nimbusdesk-app.js,
             nimbusdesk-schema.sql, nimbusdesk-api.md, nimbusdesk-readme.md

The job ran for the full 3600 s and shipped nothing. The runner called it
a timeout. Two things were wrong, and they fed each other.

1. **THE PLAN RENAMED THREE OF THE SIX FILES, AND THE KERNEL TOOK IT.**
   The first plan named the six declared files. The COO then re-planned
   three of them under new names -- ``nimbusdesk-schema-r2.sql``,
   ``nimbusdesk-readme-r2.md`` and ``nimbusdesk-api-r2.md`` -- and the
   kernel created the pieces at its word. Every later FIX landed on the
   renamed file, so the six files the brief asked for kept their broken
   content, the job's file set grew to twelve files, and the reviewer
   failed the package for "five extra files" while the files it was asked
   about were the ones that never got fixed. The job reached 31 pieces
   for six files.

2. **THE RE-PLAN CAP ENDED IN A STATE THAT DID NOT STAY.** The gate asked
   the COO to re-plan three times and the cap failed the job -- and the
   SAME tick resumed it in place, which resets the re-plan counter::

       13:50:47  asked the COO to re-plan it (ask 3 of 3)
       13:51:02  the resume of 9a17eb2c starts a new attempt: the
                 re-plan asks are counted from zero again

   So the cap could be spent again, and again. The job then sat in
   ``qc_review`` for the remaining twenty-seven minutes of its hour,
   logging "auto-deliver: task 9a17eb2c has FAILED subtask; skipping"
   every fifteen seconds, and it was retired by the measurement's timeout
   instead of ending in a state.

This file proves the two fixes, each of them RED on the tree that ships.
"""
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
from agentkernel.tools import ToolContext  # noqa: E402


class _StubState:
    def __init__(self) -> None:
        self.calls: list = []


class _JobCase(unittest.TestCase):
    """A job whose brief declares three files."""

    FILES = ("alpha.html", "beta.css", "gamma.js")

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new(
            "job",
            spec={
                "brief": "build the three-file offline checker",
                "deliverable_spec": {"required_files": list(self.FILES)},
            },
            created_by="test")
        self.store.save(self.task)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.ctx = ToolContext(
            role="COO", company_id="c1", bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=None)

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    def _plan(self, subtasks: list) -> dict:
        from agentkernel.tools import _submit_plan
        return asyncio.new_event_loop().run_until_complete(
            _submit_plan.fn({"task_id": self.task.id, "subtasks": subtasks},
                            self.ctx))

    def _piece(self, title: str, role: str, name: str,
               final: bool = False) -> dict:
        return {
            "title": title,
            "assigned_to": role,
            "final": final,
            "spec": {
                "brief": "write %s" % name,
                "assignment": "write %s" % name,
                "output_path": "jobs/%s/%s" % (self.task.id, name),
            },
        }

    def _plan_the_three_files(self) -> dict:
        return self._plan([
            self._piece("Write the entry page", "Programmer", "alpha.html"),
            self._piece("Style the checker", "Designer", "beta.css"),
            self._piece("Write the behaviour", "Programmer", "gamma.js"),
        ])

    def _the_first_plan_passed(self) -> list:
        """THE LIVE SHAPE: the COO re-plans a file that has already PASSED.

        This is what the NimbusDesk job did: the schema, the readme and
        the API contract were written and PASSED, and then the COO
        re-planned them as "corrected" pieces under new names. A piece
        that is still WORKING is dropped by another rule (the plan may
        not take a live worker's file away), so the pieces have to have
        passed for the rename to reach the place it reached.
        """
        ids = list(self.store.all_subtasks(parent_id=self.task.id))
        for sub in ids:
            if sub.state == SubtaskState.RUNNING:
                sub.transition(SubtaskState.PASSED, by="QC", note="pass")
                self.store.save_subtask(sub)
        return [str(s.id) for s in ids]

    def _claimed_files(self) -> set:
        out = set()
        for sub in self.store.all_subtasks(parent_id=self.task.id):
            spec = getattr(sub, "spec", None) or {}
            path = str(spec.get("output_path") or
                       getattr(sub, "deliverable_path", "") or "")
            if path:
                out.add(path.rsplit("/", 1)[-1])
        return out


class TestTheFileSetIsFixed(_JobCase):
    """A revision REWRITES A FILE IN PLACE."""

    def test_a_plan_may_not_rename_a_declared_file(self):
        """THE DEFECT: the COO renamed three of the six files."""
        first = self._plan_the_three_files()
        self.assertFalse(first.get("error"),
                         "the first plan must not be refused: %r" % (first,))
        ids = list(first.get("subtask_ids") or [])
        self.assertTrue(ids, "the first plan must create its pieces")
        self._the_first_plan_passed()
        owner = ids[0]

        # The re-plan: the SAME file, under a new name -- beside a piece
        # that is right with the plan.
        again = self._plan([
            {
                "title": "Rebuild the markup after review",
                "assigned_to": "Programmer",
                "final": False,
                "spec": {
                    "brief": "rewrite it",
                    "assignment": "rewrite it",
                    "output_path": "jobs/%s/alpha-r2.html" % self.task.id,
                    "revision_of": owner,
                    "qc_feedback": "the table is missing",
                },
            },
            self._piece("Rewrite the behaviour", "Programmer", "gamma.js"),
        ])
        self.assertFalse(again.get("error"),
                         "the plan must not be refused: %r" % (again,))
        self.assertNotIn(
            "alpha-r2.html", self._claimed_files(),
            "a plan may not claim a file the brief does not declare: the "
            "COO renamed three of the six declared files, every later FIX "
            "landed on the renamed file, the six files the brief asked for "
            "kept their broken content, and the job reached 31 pieces for "
            "six files")
        self.assertIn(
            "alpha.html", self._claimed_files(),
            "the declared file must still be there: the fix belongs to the "
            "file the brief asked for")
        self.assertIn(
            "gamma.js", self._claimed_files(),
            "the piece that was RIGHT with the plan must still be planned: "
            "a plan is atomic, and throwing away the good items with the "
            "bad one loses the work the brief asked for")

    def test_a_plan_that_renames_every_piece_is_refused_with_the_correction(
            self):
        """A refusal is a CORRECTION: it says what the brief asks for."""
        first = self._plan_the_three_files()
        self.assertFalse(first.get("error"), first)
        self._the_first_plan_passed()
        owner = list(first.get("subtask_ids") or [])[0]
        again = self._plan([{
            "title": "Rebuild the markup after review",
            "assigned_to": "Programmer",
            "final": False,
            "spec": {
                "brief": "rewrite it",
                "assignment": "rewrite it",
                "output_path": "jobs/%s/alpha-r2.html" % self.task.id,
                "revision_of": owner,
                "qc_feedback": "the table is missing",
            },
        }])
        self.assertTrue(
            again.get("error"),
            "a plan whose every piece claims a file the brief does not "
            "declare must be refused: %r" % (again,))
        self.assertTrue(
            again.get("correctable"),
            "the refusal is a correction, not an error: %r" % (again,))
        said = str(again.get("error") or "")
        for name in self.FILES:
            self.assertIn(
                name, said,
                "the refusal must name the files the brief declares, so the "
                "COO can re-plan in one more turn: %r" % (said,))
        self.assertNotIn("alpha-r2.html", self._claimed_files(),
                         "the piece that renamed a declared file is not created")


class TestTheKeptInvariants(_JobCase):
    """What the new rule must NOT break."""

    def test_the_first_plan_may_name_a_file_the_brief_does_not_declare(self):
        """The job's file set is what its FIRST plan says it is."""
        out = self._plan([
            self._piece("Write the entry page", "Programmer", "alpha.html"),
            self._piece("Write the check sheet", "Programmer", "check.md"),
        ])
        self.assertFalse(out.get("error"), out)
        self.assertIn("check.md", self._claimed_files(),
                      "the first plan of a job defines the job's file set: "
                      "the contract is checked at the ship's gate, and a "
                      "kernel that refuses the first plan refuses every "
                      "job whose crew keeps a note of its own")

    def test_the_packaging_piece_may_write_a_report_of_its_own(self):
        """The FINAL piece is the packaging piece."""
        self._plan_the_three_files()
        out = self._plan([
            self._piece("Package the deliverable", "Integrator",
                        "build-notes.md", final=True),
        ])
        self.assertFalse(out.get("error"), out)
        self.assertIn("build-notes.md", self._claimed_files(),
                      "the packaging piece writes its own report and the "
                      "kernel builds the package itself: it is not a "
                      "deliverable file the brief declares")

    def test_a_file_the_job_already_owns_may_be_claimed_again(self):
        """A side file the job already has stays the job's own."""
        self._plan([
            self._piece("Write the entry page", "Programmer", "alpha.html"),
            self._piece("Write the check sheet", "Programmer", "check.md"),
        ])
        out = self._plan([
            self._piece("Rewrite the check sheet", "Programmer", "check.md"),
        ])
        self.assertFalse(out.get("error"), out)
        self.assertIn("check.md", self._claimed_files(),
                      "a file the job already owns may be claimed again: it "
                      "is the job's own bookkeeping, not a new file")

    def test_a_declared_file_may_always_be_planned(self):
        """The contract is the authority."""
        self._plan_the_three_files()
        out = self._plan([
            self._piece("Rewrite the stylesheet", "Designer", "beta.css"),
        ])
        self.assertFalse(out.get("error"), out)
        self.assertIn("beta.css", self._claimed_files(),
                      "a file the brief declares may always be planned: the "
                      "contract says what the job owes")


class TestTheCapEndsInAState(unittest.TestCase):
    """A cap that the kernel undoes is not a cap."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-test"
        self.base = self.root / "companies" / self.cid
        self.base.mkdir(parents=True, exist_ok=True)
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.store = TaskStore(self.base / "tasks.json")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self._write_the_job()

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data

    def _write_the_job(self) -> None:
        """A job whose piece failed, with the re-plan cap already spent."""
        import time as _t
        old = _t.time() - 3600
        t = Task(id="job-1", title="a job", spec={},
                 state=TaskState.QC_REVIEW, created_at=old, updated_at=old,
                 created_by="OWNER")
        self.store.save(t)
        sub = Subtask.new("job-1", "Programmer", "the script", {},
                          final=False)
        sub.state = SubtaskState.FAILED
        sub.created_at = old
        sub.updated_at = old
        self.store._subtasks[sub.id] = sub
        self.store._save_subtasks()
        # The cap is spent: three asks, three answers, no re-plan.
        self.bus._replan_asked["job-1"] = 3
        self.bus._replan_asked_at["job-1"] = 0.0
        self.sub_id = str(sub.id)

    def _state(self) -> str:
        task = self.store.get("job-1")
        return str(getattr(task.state, "value", task.state) or "")

    def test_a_job_that_spent_its_cap_ends_in_a_state(self):
        from unittest.mock import patch
        resumed = {"n": 0}

        async def _resume(*args, **kwargs):
            resumed["n"] += 1
            return True

        with patch.object(self.bus, "_resume_the_job_in_place", _resume):
            asyncio.new_event_loop().run_until_complete(
                self.bus._request_a_replan_for_failed_pieces("job-1"))
        self.assertEqual(
            self._state(), "failed",
            "a job that spent its re-plan cap must END IN A STATE: the cap "
            "failed the job and the SAME tick resumed it in place, which "
            "reset the counter, so the job never reached a terminal state "
            "at all -- it burned the last twenty-seven minutes of its hour "
            "logging 'has FAILED subtask; skipping' every fifteen seconds")

    def test_the_kernel_does_not_revive_the_job_it_gave_up_on(self):
        from unittest.mock import patch
        resumed = {"n": 0}

        async def _resume(*args, **kwargs):
            resumed["n"] += 1
            return True

        with patch.object(self.bus, "_resume_the_job_in_place", _resume):
            asyncio.new_event_loop().run_until_complete(
                self.bus._request_a_replan_for_failed_pieces("job-1"))
        self.assertEqual(
            resumed["n"], 0,
            "the kernel's own revive is a LOOP and a loop does not get to "
            "reset the cap that ends it: the revive resets the re-plan "
            "counter, so the cap could be spent for ever. The CUSTOMER's "
            "resume is a different thing -- it is a decision")

    def test_the_customers_resume_still_starts_a_new_attempt(self):
        """THE KEPT INVARIANT: the customer can always carry on."""
        self.bus._replan_asked["job-1"] = 3
        self.bus._replan_asked_at["job-1"] = 0.0
        asyncio.new_event_loop().run_until_complete(
            self.bus._resume_the_job_in_place("job-1", self.store))
        self.assertEqual(
            int(self.bus._replan_asked.get("job-1", 0) or 0), 0,
            "the customer's resume is a decision and it starts a new "
            "attempt: the cap that was spent belongs to the attempt that "
            "spent it")


if __name__ == "__main__":
    unittest.main()
