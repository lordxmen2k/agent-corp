"""A REVISION NAMES A PIECE. A DOCUMENT JOB OWNS ONE FILE.

v2.2.353. Found live, on the deployed v2.2.352 build, 2026-11-25, while
measuring the Tico Coffee eval job (5ba89a57).

THE DEFECT -- THREE PARTS

1. THE KERNEL CALLED A ONE-FILE JOB A SET.

   The delegation the COO reads said::

       REQUIRED deliverable files: tico-logo.md. The deliverable is a SET
       OF FILES, not one document: the worker must write every one of
       them, into jobs/5ba89a57-.../, and report the folder.

   The brief declares ONE file. The COO believed the kernel: it planned
   a set -- two Designer pieces on side files the brief never asked for
   (tico-mark.md, tico-palette-type.md) and a final "integrated" piece on
   tico-logo.md. The reviewer then judged those side files against the
   ONE-FILE contract and failed them ("missing required section:
   'palette'"), and the job made ELEVEN pieces for one file.

   The kernel already had the reader that answers this question --
   ``tools.job_declares_a_package``: an entry point, or more than one
   file. The delegation had its OWN, weaker answer ("any file at all").

2. A PLAN ITEM COULD OWN A FILE THE BRIEF NEVER DECLARED.

   The rule that says so (v2.2.349) exempts the FINAL piece, because the
   packaging piece of a SET job writes the package's own report. The
   exemption was unconditional, so a final piece could also name a file
   outside the set: the Tico plan carried a final piece for
   "tico-logo-final.md", which the brief never asked for.

3. A PLAN ITEM COULD CLAIM TO REPLACE A PIECE THAT DOES NOT EXIST.

   ``spec.revision_of`` arrived as the STRING "null" (and ": null", and
   "False", and once the empty dict {}). Every reader did
   ``str(spec.get("revision_of") or "")`` and treated a TRUTHY value as a
   piece id, so a plan with no revision at all was accepted as a
   REVISION plan -- and a revision plan is exempt from the plan lock.

THE PROOF

The deliverable was on disk and it was PERFECT: 7,439 bytes, 1,239
words, every required section, and it scores 1.000 against the rubric.
The QC passed it at 23:09:49. The job still could not ship, and the
runner gave up on it at the 3,600 s timeout with a score of 0.000.

These tests fail on the old code, on ASSERTIONS.
"""
from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from agentkernel.agent import Agent, AgentConfig
from agentkernel.model_client import ModelResponse, ToolCall
from agentkernel.task import Subtask, SubtaskState, Task, TaskState
from agentkernel.task_store import TaskStore


class _Usage:
    input_tokens = 1
    output_tokens = 1
    total_tokens = 2


class _Meter:
    def record(self, *a, **kw):
        pass

    def snapshot(self):
        return ""


class _ScriptedModel:
    """A model that plays a script of tool calls, one per model call."""

    def __init__(self, script: list[ToolCall]) -> None:
        self.script = list(script)
        self.calls: list[list[dict]] = []

    async def call(self, model=None, messages=None, tools=None, **kw):
        self.calls.append([dict(m) for m in (messages or [])])
        index = min(len(self.calls) - 1, len(self.script) - 1)
        return ModelResponse(text="", tool_calls=[self.script[index]],
                             model="m", usage=_Usage())


class _Case(unittest.TestCase):
    """A job, and the store it lives in."""

    FILE = "bolt-brand-voice.md"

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
            id="job-1", title="Write the brand voice guide",
            spec={"output_path": "jobs/job-1/%s" % self.FILE,
                  "assigned_to": "Writer",
                  "deliverable_filename": self.FILE,
                  "deliverable_spec": {"required_files": [self.FILE]},
                  "brief": "Write the brand voice guide."},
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

    def _delegation_text(self) -> str:
        bus = self._bus()
        body = bus._build_coo_delegation_body("job-1", "barrier-1", "done",
                                               [], [])
        return str(body.get("text") or "")

    def _ctx(self):
        return SimpleNamespace(tasks=self.store, company_id=self.cid)

    def _a_piece(self, sub_id: str = "piece-1", path: str = "",
                 state=SubtaskState.RUNNING) -> Subtask:
        sub = Subtask(
            id=sub_id, parent_id="job-1", assigned_to="Writer",
            title="Write the brand voice guide",
            spec={"brief": "write %s" % self.FILE,
                  "output_path": path or ("jobs/job-1/%s" % self.FILE)},
            state=state, created_at=0.0, updated_at=0.0)
        self.store.save_subtask(sub)
        return sub

    def _plan(self, revision_of=None, path: str = "") -> ToolCall:
        spec = {"brief": "write %s" % self.FILE,
                "assignment": "write %s" % self.FILE,
                "output_path": path or ("jobs/job-1/%s" % self.FILE)}
        if revision_of is not None:
            spec["revision_of"] = revision_of
        return ToolCall(name="submit_plan", arguments={
            "task_id": "job-1",
            "subtasks": [{
                "title": "Write the brand voice guide",
                "assigned_to": "Writer",
                "spec": spec,
            }]})

    def _drive(self, script: list[ToolCall]):
        from agentkernel.message import Message, MessageKind

        bus = self._bus()
        cfg = AgentConfig(
            role="COO", company_id=self.cid, system_prompt="",
            inbox=asyncio.Queue(), preferred_model="m")
        ag = Agent(config=cfg, bus=bus, tasks=self.store,
                   meter=_Meter(), model_client=_ScriptedModel(script))
        ag.current_task_id = "job-1"
        event = Message.new(
            from_role="HARNESS", to_role="COO", kind=MessageKind.REQUEST,
            body={"text": "Plan and dispatch this job.", "task_id": "job-1"},
            task_id="job-1", company_id=self.cid)
        result = asyncio.run(ag.think_and_act(event))
        return ag, result, bus


class TestTheDelegationTellsTheTruthAboutTheShapeOfTheJob(_Case):
    """RULE 1. A JOB THAT DECLARES ONE FILE IS A DOCUMENT."""

    def test_a_one_file_job_is_not_told_it_is_a_set(self) -> None:
        """THE DEFECT. The delegation said SET OF FILES for ONE file."""
        text = self._delegation_text()
        self.assertNotIn(
            "SET OF FILES", text,
            "the job declares ONE file, so the delegation must not call it "
            "a set: the COO believed it, split the document into three "
            "pieces on files the brief never asked for, and the job made "
            "eleven pieces for one file")
        self.assertNotIn(
            "report the folder", text,
            "a one-file job has no folder to report: the worker writes the "
            "one file and reports THAT PATH")

    def test_a_one_file_job_says_which_file_and_where(self) -> None:
        """The delegation must still say what the worker has to do."""
        text = self._delegation_text()
        self.assertIn(
            self.FILE, text,
            "the delegation must name the file the brief declared")
        self.assertIn(
            "jobs/job-1/%s" % self.FILE, text,
            "the delegation must tell the worker WHERE the file goes")

    def test_a_set_job_is_still_told_it_is_a_set(self) -> None:
        """THE KEPT INVARIANT. A job with two files and an entry is a set."""
        self.task.spec = dict(self.task.spec)
        self.task.spec["deliverable_spec"] = {
            "required_files": ["index.html", "styles.css"],
            "entry": "index.html"}
        self.store.save(self.task)
        text = self._delegation_text()
        self.assertIn(
            "SET OF FILES", text,
            "a job that declares more than one file IS a set, and the "
            "delegation must keep saying so")
        self.assertIn("index.html", text)


class TestADocumentJobOwnsOneFile(_Case):
    """RULE 2. NO PIECE OF A DOCUMENT JOB MAY OWN ANOTHER FILE."""

    def _drop(self, items):
        from agentkernel.tools import _drop_items_that_claim_an_undeclared_file
        ctx = self._ctx()
        kept, dropped, declared = _drop_items_that_claim_an_undeclared_file(
            ctx, "job-1", items)
        return kept, dropped, declared

    def test_a_final_piece_may_not_own_a_file_the_brief_never_asked_for(self):
        """THE DEFECT. The Tico plan carried tico-logo-final.md."""
        self._a_piece()   # the job has pieces, so this is not the first plan
        kept, dropped, _declared = self._drop([{
            "title": "final integrated brief (shipper)",
            "assigned_to": "Integrator",
            "final": True,
            "spec": {"brief": "x",
                     "output_path": "jobs/job-1/%s-final.md" % self.FILE},
        }])
        self.assertEqual(
            len(kept), 0,
            "a job that declares ONE file may not own a second one, and the "
            "final piece is not an exemption: it is how the second one got "
            "in")
        self.assertEqual(
            len(dropped), 1,
            "the offending item must be named in the result, so the plan "
            "can say what it dropped and why")

    def test_the_final_piece_may_still_own_the_declared_file(self) -> None:
        """THE KEPT INVARIANT. The deliverable still needs an owner."""
        self._a_piece()
        kept, dropped, _declared = self._drop([{
            "title": "final brand voice guide",
            "assigned_to": "Writer",
            "final": True,
            "spec": {"brief": "x",
                     "output_path": "jobs/job-1/%s" % self.FILE},
        }])
        self.assertEqual(len(kept), 1,
                         "the final piece of a document job owns the "
                         "document: %r" % (dropped,))
        self.assertEqual(len(dropped), 0)

    def test_a_set_job_keeps_its_packaging_piece(self) -> None:
        """THE KEPT INVARIANT. A SET job's final piece writes its report."""
        self.task.spec = dict(self.task.spec)
        self.task.spec["deliverable_spec"] = {
            "required_files": ["index.html", "styles.css"],
            "entry": "index.html"}
        self.store.save(self.task)
        self._a_piece(sub_id="piece-1", path="jobs/job-1/styles.css")
        kept, dropped, _declared = self._drop([{
            "title": "package the app",
            "assigned_to": "Integrator",
            "final": True,
            "spec": {"brief": "x",
                     "output_path": "jobs/job-1/delivery-report.md"},
        }])
        self.assertEqual(
            len(kept), 1,
            "the packaging piece of a SET job writes the package's own "
            "report, and that report is not one of the files the customer "
            "asked for: %r" % (dropped,))


class TestARevisionNamesAPiece(_Case):
    """RULE 3. IF THE NAME IS NOT A PIECE, IT IS NOT A REVISION."""

    def test_a_plan_that_names_no_piece_creates_no_revision(self) -> None:
        """THE DEFECT. The model sent revision_of "null"."""
        _ag, _result, _bus = self._drive([self._plan(revision_of="null")])
        subs = list(self.store.all_subtasks(parent_id="job-1"))
        self.assertEqual(len(subs), 1,
                         "the plan must have created its piece")
        spec = subs[0].spec if isinstance(subs[0].spec, dict) else {}
        self.assertFalse(
            str(spec.get("revision_of") or "").strip(),
            "the piece claims to replace %r, and there is no such piece: a "
            "name that is not a piece is not a revision"
            % (spec.get("revision_of"),))
        self.assertFalse(
            str(getattr(subs[0], "supersedes", "") or "").strip(),
            "the piece records that it supersedes %r, and it supersedes "
            "nothing" % (getattr(subs[0], "supersedes", ""),))

    def test_a_plan_that_names_a_non_piece_is_not_a_revision(self) -> None:
        """The same rule for the other spellings of 'no revision'."""
        for bogus in (": null", "False", "{}", "null"):
            with self.subTest(bogus=bogus):
                self.store = TaskStore(self.base / "tasks.json")
                self.task = Task(
                    id="job-1", title="Write the brand voice guide",
                    spec={"output_path": "jobs/job-1/%s" % self.FILE,
                          "assigned_to": "Writer",
                          "deliverable_filename": self.FILE,
                          "deliverable_spec": {"required_files": [self.FILE]},
                          "brief": "Write the brand voice guide."},
                    state=TaskState.IN_PROGRESS, created_at=0.0, updated_at=0.0,
                    created_by="OWNER")
                self.store.save(self.task)
                _ag, _result, _bus = self._drive(
                    [self._plan(revision_of=bogus)])
                subs = list(self.store.all_subtasks(parent_id="job-1"))
                spec = subs[0].spec if isinstance(subs[0].spec, dict) else {}
                self.assertFalse(
                    str(spec.get("revision_of") or "").strip(),
                    "%r is not the id of a piece, so it is not a revision"
                    % (bogus,))

    def test_a_plan_that_names_a_real_piece_is_still_a_revision(self) -> None:
        """THE KEPT INVARIANT. The rule must not un-bite a real revision."""
        old = self._a_piece(sub_id="old-piece", state=SubtaskState.FAILED)
        _ag, _result, _bus = self._drive(
            [self._plan(revision_of=old.id)])
        subs = list(self.store.all_subtasks(parent_id="job-1"))
        self.assertEqual(len(subs), 2,
                         "the revision must have created its piece")
        new = [s for s in subs if str(s.id) != old.id]
        self.assertEqual(len(new), 1, "the revision's own piece is missing")
        spec = new[0].spec if isinstance(new[0].spec, dict) else {}
        self.assertEqual(
            str(spec.get("revision_of") or ""), old.id,
            "a plan that names a REAL piece of the job is a revision, and "
            "the rule must not take that away")


if __name__ == "__main__":
    unittest.main()
