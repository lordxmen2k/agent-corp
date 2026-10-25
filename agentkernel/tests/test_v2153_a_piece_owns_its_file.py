"""v2.2.153: A PIECE'S FILE MUST BE VISIBLE TO THE KERNEL.

THE LIVE DEFECT
---------------
The v2.2.151 stress run left a job that never shipped (task ``cfc2db7b``,
the Tico Coffee brew calculator). The v2.2.152 build was deployed to fix
it, the job woke up, and the job still died. The job's own record says
why, and this is the whole chain:

1. The CEO split the job into two pieces:

       Copywriter   -> jobs/<id>/tips-copy.md      (the copy)
       Programmer   -> jobs/<id>/index.html         (the app, final)

   The plan put the Copywriter's path in ``spec.requirements.output_path``
   and the Programmer's in ``spec.output_path``. Two different places.

2. The brief's contract declares THREE files: index.html, styles.css and
   app.js. The kernel could see only the Programmer's claim, because
   every reader looked at ``spec.output_path`` and the Copywriter's path
   was in ``spec.requirements.output_path``. So the Copywriter's file was
   INVISIBLE, and the two files that NOBODY claimed -- styles.css and
   app.js -- fell onto the Copywriter, whose job is copy.

3. The Copywriter wrote them. The job's own log:

       write_file jobs/<id>/tips-copy.md  -> "missing_files": ["styles.css", "app.js"]
       write_file jobs/<id>/styles.css    -> "missing_files": ["app.js"]
       write_file jobs/<id>/app.js        -> handed to QC

   The deliverable on disk was four files, three of them written by the
   wrong role.

4. The QC failed the COPY for contradicting the app it sat next to -- and
   the app was the Copywriter's own bad app.js. A real failure, of a
   file the QC never should have seen.

5. The recovery then died in the next door. The CEO asked the COO for a
   replacement piece, the COO called ``submit_plan``, and the kernel
   answered "already_submitted" -- because the revision inference
   compares the plan's output_path with the failed piece's output_path,
   and it read ``spec.output_path`` on BOTH sides. Both were empty (the
   plan's path was in ``requirements``; the failed piece's was empty and
   its ``deliverable_path`` said app.js). Two empty strings never
   match, so the replacement was never recognised as a revision.

6. And the refusal carried the FIX with it -- "each replacement subtask
   MUST set spec.revision_of ... and MUST reuse that subtask's
   output_path" -- and the agent ended the turn on the same tool call
   that had just delivered the correction. The model never got to act on
   it. The job then hit the re-ask cap and was FAILED with a complete
   deliverable on disk.

THE RULE
--------
* A path is a path. Where the plan typed it is not part of the contract,
  so there is ONE reader for a piece's file.
* A piece owns a declared file when it CLAIMS it. A declared file that a
  DEAD piece claimed is owned by a piece that can still produce it (that
  is v2.2.148, unchanged). A declared file that NOBODY claimed belongs
  to the piece that SHIPS the set.
* A refusal that says HOW TO FIX IT is a correction, not a dead end.

These tests fail on the pre-fix tree (v2.2.152) on the ASSERTIONS, and
the old cases -- v2.2.148's ownership rules and v3.8's idempotent
turn-stop -- pass on both trees.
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
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "agentkernel"))

from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.meter import Usage  # noqa: E402
from agentkernel.model_client import ModelResponse, ToolCall  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import (  # noqa: E402
    ToolContext, _declared_set_for_subtask, set_completion_action,
)

TICO_BRIEF = (
    "Tico Coffee Roasters sells coffee. Build them a small interactive "
    "web app that answers how much coffee and how much water.\n"
    "\n"
    "Deliverable contract:\n"
    "  files: index.html, styles.css, app.js\n"
    "  entry: index.html\n"
    "  contains: Calculate\n"
    "  package: zip\n"
)

GRAYLING_BRIEF = (
    "Grayling Market runs a monthly settlement of its sellers. The March "
    "settlement statement must exist as a CSV file and a reconciliation "
    "memo must be written from it.\n"
    "\n"
    "Deliverable contract:\n"
    "  files: grayling-settlement.csv, grayling-settlement-memo.md\n"
    "  entry: grayling-settlement-memo.md\n"
    "  contains: 148210\n"
    "  package: zip\n"
)


class _Job:
    """A job, and the pieces the CEO split it into."""

    def __init__(self, tmp: str, brief: str = TICO_BRIEF):
        self.root = Path(tmp)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.brief = brief
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("the job", spec={"text": brief}, created_by="test")
        self.store.save(self.task)

    def piece(self, role: str, title: str, output_path: str,
              depends_on: list[str] | None = None,
              final: bool = False,
              path_in: str = "output_path") -> Subtask:
        """One piece.

        ``path_in`` is where the plan put the path: ``output_path`` (the
        template) or ``requirements`` (where the model actually writes
        it). The live job used BOTH, one for each of its two pieces.
        """
        spec: dict[str, Any] = {
            "brief": self.brief,
            "assignment": f"Write {output_path}",
        }
        if path_in == "requirements":
            spec["requirements"] = {
                "requirements": "The file, in full.",
                "output_path": output_path,
            }
        else:
            spec["output_path"] = output_path
        sub = Subtask.new(parent_id=self.task.id, assigned_to=role,
                          title=title, spec=spec, depends_on=depends_on or [],
                          final=final)
        self.store.save_subtask(sub)
        return sub

    def close(self) -> None:
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    def folder(self) -> Path:
        return (self.root / "companies" / self.cid / "workspace" / "jobs"
                / self.task.id)

    def put(self, name: str, content: str) -> None:
        self.folder().mkdir(parents=True, exist_ok=True)
        (self.folder() / name).write_text(content, encoding="utf-8")

    def state_for(self, sub: Subtask) -> dict[str, Any]:
        return _declared_set_for_subtask(
            self.cid, self.task.id, sub, self.store)

    def action_for(self, sub: Subtask) -> tuple[str, list[str]]:
        try:
            return set_completion_action(
                self.cid, self.task.id, sub.spec, tasks=self.store,
                subtask_id=sub.id)
        except TypeError:
            return set_completion_action(
                self.cid, self.task.id, sub.spec, tasks=self.store)


class TestTheLiveShape(unittest.TestCase):
    """THE defect: the files of the set fell onto the wrong piece."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.job = _Job(self.tmp.name)
        self.addCleanup(self.job.close)
        job = self.job
        # The live plan: the Copywriter's path is in spec.requirements,
        # the Programmer's is in spec.output_path.
        job.copywriter = job.piece(
            "Copywriter", "Tips and micro-copy for brew calculator",
            f"jobs/{job.task.id}/tips-copy.md", path_in="requirements")
        job.programmer = job.piece(
            "Programmer", "Build Tico Coffee brew calculator web app",
            f"jobs/{job.task.id}/index.html", final=True)

    def test_the_copywriter_is_not_asked_for_the_code(self) -> None:
        """The Copywriter wrote its copy and was told it owed two files.

        On the pre-fix tree the ask names styles.css and app.js: the two
        files of the set that nobody claimed, because the Copywriter's
        own claim was invisible.
        """
        action, items = self.job.action_for(self.job.copywriter)
        named = " ".join(str(i) for i in items)
        self.assertNotIn("styles.css", named,
                         "the Copywriter was asked for the stylesheet: "
                         f"{action} {items}")
        self.assertNotIn("app.js", named,
                         "the Copywriter was asked for the script: "
                         f"{action} {items}")
        self.assertEqual("ok", action,
                         f"the Copywriter was told the set is unfinished: "
                         f"{action} {items}")

    def test_the_reader_does_not_name_the_code(self) -> None:
        """The ONE reader, asked for this piece."""
        state = self.job.state_for(self.job.copywriter)
        missing = list(state.get("missing") or [])
        for name in ("styles.css", "app.js"):
            self.assertNotIn(name, missing,
                             f"the reader named {name} for the Copywriter: "
                             f"{missing}")
        self.assertEqual([], list(state.get("missing_paths") or []),
                         f"the reader named a path the Copywriter does not "
                         f"own: {state.get('missing_paths')}")

    def test_the_shipper_is_still_asked_for_the_whole_set(self) -> None:
        """The old case: the piece that ships the set answers for it."""
        state = self.job.state_for(self.job.programmer)
        names = list(state.get("names") or [])
        for name in ("index.html", "styles.css", "app.js"):
            self.assertIn(name, names,
                          f"the shipper lost {name}: {names}")

    def test_the_shipper_is_asked_for_the_files_nobody_claimed(self) -> None:
        """The old case: the files nobody claimed are the shipper's.

        styles.css and app.js are declared by the brief and claimed by
        no piece -- the Programmer's plan named only index.html. They
        belong to the piece that SHIPS the set, and that piece is still
        asked for them.
        """
        job = self.job
        job.put("tips-copy.md", "# tips")
        state = job.state_for(job.programmer)
        missing = list(state.get("missing") or [])
        for name in ("styles.css", "app.js"):
            self.assertIn(name, missing,
                          f"the shipper was not asked for {name}: {missing}")


class TestTheRevisionIsRecognised(unittest.TestCase):
    """The second door: the replacement plan was refused."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.job = _Job(self.tmp.name)
        self.addCleanup(self.job.close)
        self.bus = MessageBus(self.job.root / "messages.jsonl")
        self.bus.set_task_store(self.job.store)
        self.bus.set_task_lookup(self.job.store.get)
        self.bus._company_id = self.job.cid
        self.addCleanup(self.bus.close)
        self.ctx = ToolContext(
            role="COO", company_id=self.job.cid, bus=self.bus,
            tasks=self.job.store, state={}, meter=None,
            current_task_id=self.job.task.id, current_subtask_id=None)

    def _plan(self, subtasks: list[dict]) -> dict:
        from agentkernel.tools import _submit_plan
        return asyncio.new_event_loop().run_until_complete(
            _submit_plan.fn({"task_id": self.job.task.id,
                             "subtasks": subtasks}, self.ctx))

    def _first_plan(self) -> dict:
        return self._plan([{
            "title": "Tips and micro-copy for brew calculator",
            "assigned_to": "Copywriter",
            "depends_on": [],
            "final": False,
            "spec": {
                "brief": "the brief",
                "assignment": "Write the copy.",
                # the live shape: the path is in spec.requirements
                "requirements": {
                    "requirements": "The copy sheet.",
                    "output_path": f"jobs/{self.job.task.id}/tips-copy.md",
                },
            },
        }])

    def _fail_the_piece(self, old_id: str) -> None:
        old = self.job.store.get_subtask(old_id)
        old.transition(SubtaskState.FAILED, by="QC",
                       note="the copy contradicts the app")
        old.last_verdict = "fail"
        old.last_notes = "the copy contradicts the app"
        self.job.store.save_subtask(old)

    def test_a_replacement_plan_in_the_live_shape_is_not_refused(self) -> None:
        """The plan lock must recognise the replacement.

        On the pre-fix tree the inference reads ``spec.output_path`` on
        both sides, both are empty, the plan is not a revision, and the
        kernel answers "already_submitted" -- to a plan that names the
        very file the failed piece wrote.
        """
        first = self._first_plan()
        old_id = first["subtask_ids"][0]
        self._fail_the_piece(old_id)

        out = self._plan([{
            "title": "Revised micro-copy file for the Tico Coffee brew "
                     "calculator",
            "assigned_to": "Copywriter",
            "depends_on": [],
            "final": False,
            "spec": {
                "brief": "the brief",
                "assignment": "Rewrite the copy.",
                # the model did NOT set revision_of, and the path is in
                # the same place the FIRST plan put it
                "requirements": {
                    "requirements": "The copy sheet.",
                    "output_path": f"jobs/{self.job.task.id}/tips-copy.md",
                },
            },
        }])
        self.assertFalse(out.get("already_submitted"),
                         "the replacement plan was refused as a duplicate "
                         "of the locked plan")
        self.assertNotIn(old_id, out.get("subtask_ids") or [],
                         "the replacement must be a NEW piece")
        new = self.job.store.get_subtask(out["subtask_ids"][0])
        self.assertEqual(old_id, new.supersedes,
                         "the replacement did not supersede the failed piece")
        self.assertTrue(new.spec.get("qc_feedback"),
                        "the replacement did not carry the QC feedback")

    def test_the_refusal_names_the_file(self) -> None:
        """A refusal the model can act on has to NAME the file."""
        first = self._first_plan()
        old_id = first["subtask_ids"][0]
        self._fail_the_piece(old_id)

        out = self._plan([{
            "title": "Something else entirely",
            "assigned_to": "Designer",
            "depends_on": [],
            "final": False,
            "spec": {"brief": "b", "assignment": "a",
                     "output_path": f"jobs/{self.job.task.id}/other.md"},
        }])
        self.assertTrue(out.get("already_submitted"),
                        "a plan that is not a revision must still be refused")
        note = str(out.get("note") or "")
        self.assertIn("tips-copy.md", note,
                      f"the refusal did not name the file to replace: {note}")

    def test_the_refusal_is_marked_correctable(self) -> None:
        """A refusal that says how to fix it is a correction."""
        first = self._first_plan()
        old_id = first["subtask_ids"][0]
        self._fail_the_piece(old_id)

        out = self._plan([{
            "title": "Something else entirely",
            "assigned_to": "Designer",
            "depends_on": [],
            "final": False,
            "spec": {"brief": "b", "assignment": "a",
                     "output_path": f"jobs/{self.job.task.id}/other.md"},
        }])
        self.assertTrue(out.get("correctable"),
                        "the refusal that carries the fix must say that it "
                        "is correctable, or the turn ends before the model "
                        "can act on it")


class _StubModelClient:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = 0

    async def call(self, model, messages, tools=None, temperature=1.0,
                   max_tokens=16000, thinking_mode="auto", model_chain=None,
                   role=None, **kwargs):
        # the last response repeats, so a loop is a loop and not an
        # IndexError
        r = self._responses[min(self.calls, len(self._responses) - 1)]
        self.calls += 1
        return r


class _StubMeter:
    def __init__(self):
        self.input_tokens = 0
        self.output_tokens = 0

    def record(self, role, model, usage, cost_credits=0.0):
        self.input_tokens += usage.input_tokens
        self.output_tokens += usage.output_tokens

    def is_over_budget(self):
        return False

    def summary(self):
        return {"input_tokens": self.input_tokens,
                "output_tokens": self.output_tokens}


def _response(tool_calls):
    return ModelResponse(
        text=None,
        tool_calls=[ToolCall(name=name, arguments=args)
                    for name, args in tool_calls],
        usage=Usage(input_tokens=10, output_tokens=5),
        finish_reason="tool_calls",
    )


class TestACorrectionIsNotADeadEnd(unittest.TestCase):
    """The third door: the turn ended on the correction."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")
        self.bus.crutch_counters
        self.tasks = TaskStore(":memory:")
        self.config = AgentConfig(
            role="COO", company_id="test-company", system_prompt="test",
            inbox=asyncio.Queue(), max_iterations=10,
            max_tool_calls_per_turn=20)

    async def _run(self, tool_result: dict):
        client = _StubModelClient([_response([
            ("submit_plan", {"task_id": "t1", "subtasks": [
                {"title": "x", "assigned_to": "Copywriter", "spec": {}}]})])])
        agent = Agent(config=self.config, bus=self.bus, tasks=self.tasks,
                      meter=_StubMeter(), model_client=client)
        with patch.object(agent, "_execute_tool", side_effect=lambda *a, **k: dict(tool_result)):
            event = Message.new(from_role="OWNER", to_role="COO",
                                kind=MessageKind.REQUEST,
                                body={"text": "plan the work"})
            await agent.think_and_act(event)
        return agent, client

    def test_a_correctable_refusal_does_not_end_the_turn(self) -> None:
        """The model must be able to act on the correction it was given."""
        async def go():
            return await self._run({
                "already_submitted": True,
                "correctable": True,
                "subtask_ids": ["s1"],
                "note": "set spec.revision_of and reuse the output_path",
            })
        agent, _ = asyncio.run(go())
        self.assertFalse(agent._turn_stopped,
                         "the turn ended on a refusal that told the model "
                         "how to fix it: "
                         f"{agent._turn_stop_reason}")

    def test_a_plain_idempotent_return_still_ends_the_turn(self) -> None:
        """The old case: a duplicate with nothing to fix ends the turn."""
        async def go():
            return await self._run({
                "already_submitted": True, "subtask_ids": ["s1"]})
        agent, _ = asyncio.run(go())
        self.assertTrue(agent._turn_stopped,
                        "a plain idempotent return must still stop the turn")
        self.assertIn("submit_plan", str(agent._turn_stop_reason))

    def test_the_loop_is_still_bounded(self) -> None:
        """The bound: a model that keeps asking the same thing is stopped.

        A correction gets the model a chance to fix its plan. A model
        that asks again and again is not thinking, and the kernel's
        repeat guard ends the turn -- that guard is untouched by this
        change, and it is what keeps a correction from becoming a loop.
        """
        async def go():
            return await self._run({
                "already_submitted": True,
                "correctable": True,
                "subtask_ids": ["s1"],
                "note": "set spec.revision_of and reuse the output_path",
            })
        agent, client = asyncio.run(go())
        self.assertLessEqual(client.calls, 3,
                             "the loop did not stop: the model asked "
                             f"{client.calls} times")


class TestThePieceIsToldItsOwnFile(unittest.TestCase):
    """The worker must be told to write ITS file, not the job's."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.job = _Job(self.tmp.name)
        self.addCleanup(self.job.close)
        job = self.job
        job.copywriter = job.piece(
            "Copywriter", "Tips and micro-copy for brew calculator",
            f"jobs/{job.task.id}/tips-copy.md", path_in="requirements")

    def _agent(self) -> Agent:
        bus = MessageBus(Path(self.tmp.name) / "agent-messages.jsonl")
        self.addCleanup(bus.close)
        config = AgentConfig(
            role="Copywriter", company_id=self.job.cid, system_prompt="test",
            inbox=asyncio.Queue(), max_iterations=3, max_tool_calls_per_turn=5)
        agent = Agent(config=config, bus=bus, tasks=self.job.store,
                      meter=_StubMeter(), model_client=_StubModelClient([]))
        agent.current_task_id = self.job.task.id
        agent.current_subtask_id = self.job.copywriter.id
        return agent

    def test_the_correction_text_names_the_pieces_own_file(self) -> None:
        """The one sentence that says what the piece still owes.

        On the pre-fix tree the reader was blind, so the sentence named
        the JOB's declared file -- the shipper's file -- and the piece
        wrote it.
        """
        agent = self._agent()
        text = agent._piece_correction_text(self.job.copywriter)
        self.assertIn("tips-copy.md", text,
                      f"the worker was not told to write its own file: {text}")
        self.assertNotIn("index.html", text,
                         f"the worker was told to write the job's declared "
                         f"file: {text}")


class TestTheOldCasesStillWork(unittest.TestCase):
    """A change that narrows a rule must prove the old case still works."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.job = _Job(self.tmp.name, brief=GRAYLING_BRIEF)
        self.addCleanup(self.job.close)

    def test_a_part_of_a_pipeline_owns_only_its_own_file(self) -> None:
        job = self.job
        job.first = job.piece("Programmer", "First",
                              f"jobs/{job.task.id}/grayling-settlement.csv")
        job.second = job.piece("Programmer", "Second",
                               f"jobs/{job.task.id}/grayling-settlement-memo.md",
                               final=True)
        job.put("grayling-settlement.csv", "a")
        names = list(job.state_for(job.first).get("names") or [])
        self.assertEqual(["grayling-settlement.csv"], names,
                         f"the piece took a file its peer owns: {names}")

    def test_the_shipper_owns_the_whole_set(self) -> None:
        job = self.job
        job.first = job.piece("Programmer", "First",
                              f"jobs/{job.task.id}/grayling-settlement.csv")
        job.second = job.piece("Programmer", "Second",
                               f"jobs/{job.task.id}/grayling-settlement-memo.md",
                               final=True)
        names = list(job.state_for(job.second).get("names") or [])
        self.assertEqual(["grayling-settlement.csv",
                          "grayling-settlement-memo.md"], names,
                         f"the shipper does not own the whole set: {names}")

    def test_a_failed_piece_owns_nothing(self) -> None:
        job = self.job
        job.old = job.piece("Programmer", "Old",
                            f"jobs/{job.task.id}/grayling-settlement.csv")
        job.old.transition(SubtaskState.FAILED, by="harness", note="rejected")
        job.store.save_subtask(job.old)
        job.new = job.piece("Programmer", "New",
                            f"jobs/{job.task.id}/memo-draft.md")
        job.shipper = job.piece("Programmer", "Shipper",
                                f"jobs/{job.task.id}/grayling-settlement-memo.md",
                                final=True)
        names = list(job.state_for(job.new).get("names") or [])
        self.assertEqual(["grayling-settlement.csv"], names,
                         f"a failed piece still owned its file: {names}")

    def test_a_superseded_piece_owns_nothing(self) -> None:
        job = self.job
        job.old = job.piece("Programmer", "Old",
                            f"jobs/{job.task.id}/grayling-settlement.csv")
        job.old.transition(SubtaskState.SUPERSEDED, by="kernel",
                           note="replaced")
        job.store.save_subtask(job.old)
        job.new = job.piece("Programmer", "New",
                            f"jobs/{job.task.id}/memo-draft.md")
        job.shipper = job.piece("Programmer", "Shipper",
                                f"jobs/{job.task.id}/grayling-settlement-memo.md",
                                final=True)
        names = list(job.state_for(job.new).get("names") or [])
        self.assertEqual(["grayling-settlement.csv"], names,
                         f"a superseded piece still owned its file: {names}")


if __name__ == "__main__":
    unittest.main()
