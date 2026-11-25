"""v2.2.345: THE REVIEW LOOP.

Five defects, one story, all measured on the Beacon & Form eval job
(``c7bee7d6``) on the build that ships, 2026-11-24:

* a REPLACEMENT piece did not inherit the file of the piece it replaced,
  so it was created with no path at all;
* a piece with no path was given the WHOLE declared set, so the QC
  failed it for a defect in ANOTHER piece's file;
* a turn that ran out of its model budget left its piece ``running`` for
  ever, and a piece in ``running`` is a zombie -- the delivery gate
  refuses to ship the job and the stall watchdog sees nothing to do;
* the refusal told the COO that files were "still owed" when they were
  all on disk, and it ended the turn on the very call that carried the
  way out;
* a plan that covered the brief but named no shippable piece was called
  COMPLETE, and the job could never be handed over.

Every test here fails on the tree before the fix, on the assertion and
not on an import.
"""
import asyncio
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


class _StubState:
    def __init__(self) -> None:
        self.calls: list = []


class _JobCase(unittest.TestCase):
    """A job whose brief declares three files."""

    FILES = ("alpha.html", "beta.css", "gamma.js")

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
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
        self.folder = self._job_folder()

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    def _job_folder(self) -> Path:
        from agentkernel.tools import _job_folder
        folder = _job_folder(self.ctx, self.task.id)
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def _write_the_files(self, names=None) -> None:
        for name in (names if names is not None else self.FILES):
            (self.folder / name).write_text(
                "/* %s */\n" % name, encoding="utf-8")

    def _plan(self, subtasks: list[dict]) -> dict:
        from agentkernel.tools import _submit_plan
        return asyncio.new_event_loop().run_until_complete(
            _submit_plan.fn({"task_id": self.task.id, "subtasks": subtasks},
                            self.ctx))

    def _the_piece(self, revision_of: str):
        """The piece the plan created for a revision of ``revision_of``."""
        for sub in self.store.all_subtasks(parent_id=self.task.id):
            spec = getattr(sub, "spec", None) or {}
            if str(spec.get("revision_of") or "") == revision_of:
                return sub
        return None


class TestTheReplacementInheritsItsFile(_JobCase):
    """A piece with no path is a piece the kernel cannot handle."""

    def test_a_replacement_without_a_path_inherits_the_file_it_replaces(self):
        first = self._plan([{
            "title": "Write the entry page",
            "assigned_to": "Programmer",
            "depends_on": [],
            "final": False,
            "spec": {
                "brief": "b", "assignment": "a",
                "output_path": "jobs/%s/alpha.html" % self.task.id,
            },
        }])
        old_id = first["subtask_ids"][0]
        old = self.store.get_subtask(old_id)
        old.transition(SubtaskState.FAILED, by="QC", note="wrong markup")
        old.last_verdict = "fail"
        self.store.save_subtask(old)

        out = self._plan([{
            "title": "Write the entry page again",
            "assigned_to": "Programmer",
            "depends_on": [],
            "final": False,
            "spec": {
                "brief": "b", "assignment": "a",
                # v2.2.345. The plan does NOT repeat the path. The kernel
                # knows which file the piece it replaces owned.
                "revision_of": old_id,
                "qc_feedback": "wrong markup",
            },
        }])
        self.assertFalse(out.get("already_submitted"),
                         "a revision must not be refused by the plan lock")
        new = self._the_piece(old_id)
        self.assertIsNotNone(new, "the revision must create a new piece")
        from agentkernel.paths import piece_output_path
        path = piece_output_path(new.spec or {}, new.deliverable_path)
        self.assertTrue(
            path,
            "a replacement piece must own a file: a piece with no path "
            "cannot be handed over, is invisible to the watchdog and "
            "blocks the ship")
        self.assertEqual(path, "jobs/%s/alpha.html" % self.task.id)


class TestAPieceWithNoPathOwnsNothing(_JobCase):
    """A piece is failed for its OWN defect, not for a sibling's."""

    def test_a_piece_the_kernel_cannot_read_does_not_own_the_whole_set(self):
        from agentkernel.tools import piece_owned_files
        self._plan([
            {"title": "alpha", "assigned_to": "Programmer", "depends_on": [],
             "final": False,
             "spec": {"brief": "b", "assignment": "a",
                      "output_path": "jobs/%s/alpha.html" % self.task.id}},
            {"title": "beta", "assigned_to": "Designer", "depends_on": [],
             "final": False,
             "spec": {"brief": "b", "assignment": "a",
                      "output_path": "jobs/%s/beta.css" % self.task.id}},
        ])
        orphan = Subtask.new(parent_id=self.task.id,
                             assigned_to="Designer",
                             title="A piece with no path",
                             spec={"brief": "b", "assignment": "a"})
        self.store.save_subtask(orphan)
        owned = piece_owned_files(self.ctx, self.task.id,
                                  orphan.spec or {}, orphan)
        for name in self.FILES:
            self.assertNotIn(
                name, owned,
                "a piece the kernel cannot read must not own %s: it is "
                "failed for another piece's defect, and the revision "
                "loop never ends" % name)

    def test_a_piece_that_owns_a_file_still_owns_it(self):
        from agentkernel.tools import piece_owned_files
        self._plan([
            {"title": "alpha", "assigned_to": "Programmer", "depends_on": [],
             "final": False,
             "spec": {"brief": "b", "assignment": "a",
                      "output_path": "jobs/%s/alpha.html" % self.task.id}},
        ])
        owner = self.store.get_subtask(
            self.store.all_subtasks(parent_id=self.task.id)[0].id)
        owned = piece_owned_files(self.ctx, self.task.id,
                                  owner.spec or {}, owner)
        self.assertIn("alpha.html", owned,
                      "a piece that names a file still owns it")


class TestTheRefusalStatesTheTruth(_JobCase):
    """A refusal that lies is worse than no refusal."""

    def test_the_refusal_does_not_claim_that_files_on_disk_are_owed(self):
        from agentkernel.tools import _refuse_locked_plan
        self._write_the_files()
        out = _refuse_locked_plan(self.task.id, self.ctx, [])
        note = str(out.get("note") or "")
        self.assertNotIn(
            "they are still owed", note,
            "the refusal must not say that files which are on disk are "
            "still owed: %s" % note)

    def test_the_refusal_names_the_files_that_are_actually_owed(self):
        from agentkernel.tools import _refuse_locked_plan
        self._write_the_files(names=["alpha.html"])
        out = _refuse_locked_plan(self.task.id, self.ctx, [])
        note = str(out.get("note") or "")
        self.assertIn("beta.css", note,
                      "the refusal must name the files that are owed")
        self.assertNotIn("alpha.html", note,
                         "the refusal must not name a file that is on disk")

    def test_a_refusal_that_carries_a_way_out_is_correctable(self):
        from agentkernel.tools import _refuse_locked_plan
        self._write_the_files(names=["alpha.html"])
        out = _refuse_locked_plan(self.task.id, self.ctx, [])
        self.assertTrue(
            out.get("correctable"),
            "a refusal that says how to get out must be correctable: the "
            "turn-stop rule ends the turn on a refusal that is not "
            "correctable, so the model never acts on the way out")


class TestAPlanWithoutAShippablePieceIsNotComplete(_JobCase):
    """A plan that covers the files but ships nothing is not complete."""

    def _assembly_plan(self, final: bool) -> dict:
        # v2.2.337: a plan item for a file that is already whole on disk is
        # dropped -- the work is not owed. The packaging piece owns the JOB
        # FOLDER, so it names no file of the set and it stands.
        return self._plan([{
            "title": "Assemble the checker",
            "assigned_to": "Integrator",
            "depends_on": [],
            "final": final,
            "spec": {"brief": "b", "assignment": "a",
                     "output_path": "jobs/%s/" % self.task.id},
        }])

    def test_a_plan_with_no_shippable_piece_is_not_complete(self):
        self._write_the_files()
        out = self._assembly_plan(final=False)
        self.assertFalse(
            out.get("plan_complete"),
            "a plan that covers the brief but names no shippable piece is "
            "NOT complete: the job cannot be handed over without one")
        self.assertFalse(out.get("has_shipper"),
                         "the result must say that there is no shipper")

    def test_the_note_says_what_the_plan_is_missing(self):
        self._write_the_files()
        out = self._assembly_plan(final=False)
        note = str(out.get("note") or "")
        self.assertIn(
            "final: true", note,
            "the note must say that the plan is missing its shippable "
            "piece: %s" % note)

    def test_a_plan_with_a_shippable_piece_is_complete(self):
        self._write_the_files()
        out = self._assembly_plan(final=True)
        self.assertTrue(out.get("has_shipper"),
                        "the result must see the shippable piece")
        self.assertTrue(out.get("plan_complete"),
                        "a plan that covers the brief and names a "
                        "shippable piece is complete")


class TestTheWatchdogSeesADroppedWorker(unittest.TestCase):
    """A running piece with no file is a worker that dropped its work."""

    def _task_and_subs(self, age: float):
        now = time.time()
        task = {"id": "t1", "state": "qc_review",
                "updated_at": now - age,
                "history": [{"at": now - age, "from": "in_progress",
                             "to": "qc_review", "by": "kernel"}]}
        subs = [{"id": "s1", "parent_id": "t1", "state": "running",
                 "assigned_to": "Programmer", "deliverable_path": "",
                 "spec": {}, "created_at": now - age,
                 "updated_at": now - age}]
        return task, subs, now

    def test_a_running_piece_with_no_file_is_a_stall(self):
        from agentkernel.stall import stalled_tasks
        task, subs, now = self._task_and_subs(4000.0)
        out = stalled_tasks([task], subs, now=now, stall_seconds=1000.0)
        self.assertTrue(
            out,
            "a running piece with no file and no declared path must be a "
            "stall: the delivery gate refuses to ship a job with a piece "
            "QC has not ruled on, and nobody is working on it")
        self.assertEqual(out[0]["role"], "Programmer")
        self.assertTrue(out[0].get("redispatch_subtask"))

    def test_a_piece_that_just_started_is_not_a_stall(self):
        from agentkernel.stall import stalled_tasks
        now = time.time()
        task = {"id": "t1", "state": "qc_review", "updated_at": now - 4000,
                "history": [{"at": now - 4000, "from": "in_progress",
                             "to": "qc_review", "by": "kernel"}]}
        subs = [{"id": "s1", "parent_id": "t1", "state": "running",
                 "assigned_to": "Programmer", "deliverable_path": "",
                 "spec": {}, "created_at": now - 5, "updated_at": now - 5}]
        out = stalled_tasks([task], subs, now=now, stall_seconds=1000.0)
        self.assertFalse(
            out,
            "a worker that started five seconds ago is not a dropped "
            "worker")


class _StubMeter:
    def __init__(self) -> None:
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


class _NeverAnswers:
    """A model client that must never be called."""

    async def call(self, *args, **kwargs):
        raise AssertionError("the model must not be called: the turn has "
                             "no budget left")


class TestATurnThatEndsLeavesNoZombie(unittest.TestCase):
    """A piece in ``running`` means a worker is on it."""

    def test_a_turn_that_ran_out_of_budget_does_not_leave_the_piece_running(self):
        from agentkernel.agent import Agent, AgentConfig
        from agentkernel.message import Message, MessageKind

        async def go():
            tmp = tempfile.TemporaryDirectory()
            root = Path(tmp.name)
            old_budget = os.environ.get("AGENT_TURN_MODEL_BUDGET")
            # v2.2.345. The turn has no model budget left, so the model is
            # never called and the turn ends at once -- which is the case
            # that used to strand the piece.
            os.environ["AGENT_TURN_MODEL_BUDGET"] = "0"
            try:
                store = TaskStore(str(root / "tasks.json"))
                task = Task.new("job", spec={"brief": "write the file"},
                                created_by="test")
                store.save(task)
                sub = Subtask.new(
                    parent_id=task.id, assigned_to="Programmer",
                    title="Write the file",
                    spec={"brief": "b", "assignment": "a",
                          "output_path": "jobs/%s/out.md" % task.id})
                sub.transition(SubtaskState.RUNNING, by="harness",
                               note="dispatched")
                store.save_subtask(sub)
                bus = MessageBus(str(root / "messages.jsonl"))
                try:
                    config = AgentConfig(
                        role="Programmer", company_id="c1",
                        system_prompt="test", inbox=asyncio.Queue(),
                        max_iterations=2, max_tool_calls_per_turn=5)
                    agent = Agent(config=config, bus=bus, tasks=store,
                                  meter=_StubMeter(),
                                  model_client=_NeverAnswers())
                    agent.current_task_id = task.id
                    agent.current_subtask_id = sub.id
                    event = Message.new(
                        from_role="HARNESS", to_role="Programmer",
                        kind=MessageKind.REQUEST,
                        body={"text": "do the work", "task_id": task.id,
                              "subtask_id": sub.id},
                        task_id=task.id)
                    await agent.think_and_act(event)
                finally:
                    bus.close()
                after = store.get_subtask(sub.id)
                state = str(getattr(after.state, "value", after.state) or "")
                self.assertNotEqual(
                    state, "running",
                    "a turn that ended must not leave its piece running: "
                    "the delivery gate refuses to ship a job with a piece "
                    "QC has not ruled on, and nobody is working on it")
            finally:
                tmp.cleanup()
                if old_budget is None:
                    os.environ.pop("AGENT_TURN_MODEL_BUDGET", None)
                else:
                    os.environ["AGENT_TURN_MODEL_BUDGET"] = old_budget

        asyncio.run(go())


if __name__ == "__main__":
    unittest.main()
