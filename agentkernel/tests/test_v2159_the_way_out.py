"""v2.2.159: the way out of a failed piece must be NAMED.

Found LIVE on the deployed v2.2.158 build, by the final measurement.

Job ``db281b55`` -- the Tico Coffee brew calculator. Its deliverable
piece was failed twice by the QC (four real defects in ``app.js``), and
the job owed a REVISION. The COO is the role that plans one, and the
kernel asked it to::

    Revision needed. A piece of this job failed -- the notes for each
    failed subtask say why. Call submit_plan ONCE with a replacement
    subtask per failed subtask: same role, same output_path,
    spec.revision_of=<old subtask_id>, spec.qc_feedback=<the failure
    notes verbatim>.

The COO called ``submit_plan``. The answer was::

    submit_plan requires non-empty 'subtasks' list

which names no piece, no role, no file and no notes -- and the COO's own
report of what it tried says it concluded there was "no edit path to an
existing subtask" and gave up.

The kernel KNEW the way out the whole time: the failed piece's role, the
file it owns, and the QC notes that killed it. It just never said it.

The job then sat in ``qc_review`` with a failed deliverable and nothing
moving. The auto-deliver watchdog logged "has FAILED subtask; skipping"
every fifteen seconds, the stall watchdog re-asked the COO for a
revision it could not give, and the eval's 2400 s budget expired with
nothing shipped.

THE RULE: a refusal that says HOW TO FIX IT is a CORRECTION, not a dead
end (v2.2.153) -- and it applies to the refusal that was left behind.
The way out of a failed piece is a VALUE now, not a sentence the agent
has to reconstruct.

And the second half: the FILE must be named. Both revision requests
said "same output_path" and never said WHICH path, and the COO said
outright that it could not work the path out.

The old cases must keep working:

* a task with NO failed piece still gets the bare error -- the kernel
  must not invent a way out where there is none;
* a worker that dropped its assignment still fails with the reason it
  always had.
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


class _V2159Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new(
            "Build the Tico Coffee brew calculator",
            spec={"brief": "build the brew calculator"},
            created_by="test")
        self.task.transition(TaskState.IN_PROGRESS, by="kernel")
        self.store.save(self.task)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = "c1"
        self.bus.set_task_store(self.store)
        self.bus._task_lookup_fn = self.store.get
        self.owner_q = self.bus.subscribe("OWNER")
        self.coo_q = self.bus.subscribe("COO")
        # A company staffs the roles its plan assigns to. The live job
        # had a Programmer; the plan is refused when the role has no
        # agent, so the test must staff it too.
        self.bus.subscribe("Programmer")
        self.bus.subscribe("Copywriter")
        self.bus.subscribe("Designer")
        self.ctx = ToolContext(
            role="COO", company_id="c1", bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=None,
        )

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    # -- the piece that failed, exactly as the live job had it --------
    def _failed_piece(self, role: str = "Programmer",
                      path: str = "index.html",
                      notes: str = "ESPRESSO GRIND IS STILL HARD-CODED") -> Subtask:
        sub = Subtask.new(
            parent_id=self.task.id, assigned_to=role,
            title="Build index.html and app.js (revision 3)",
            spec={"brief": "b", "assignment": "a",
                  "output_path": f"jobs/{self.task.id}/{path}"},
            final=True,
        )
        sub.transition(SubtaskState.RUNNING, by="COO")
        sub.transition(SubtaskState.IN_QC, by="worker")
        sub.transition(SubtaskState.FAILED, by="QC", note=notes)
        sub.last_verdict = "fail"
        sub.last_notes = notes
        self.store.save_subtask(sub)
        return sub

    def _plan(self, subtasks: list) -> dict:
        from agentkernel.tools import _submit_plan
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                _submit_plan.fn({"task_id": self.task.id,
                                 "subtasks": subtasks}, self.ctx))
        finally:
            loop.close()

    def _empty_plan(self) -> dict:
        return self._plan([])

    def _drain(self, q) -> list:
        out = []
        while True:
            try:
                out.append(q.get_nowait())
            except Exception:  # noqa: BLE001 -- QueueEmpty
                return out


class TestAnEmptyPlanNamesTheWayOut(_V2159Base):
    """THE live defect: the dead-end refusal that lost the job."""

    def test_the_refusal_names_the_failed_piece(self) -> None:
        """The answer must carry the way out, not just the complaint."""
        sub = self._failed_piece()
        out = self._empty_plan()

        self.assertTrue(
            out.get("correctable"),
            "an empty plan on a job that owes a revision must be a "
            "CORRECTION, not a dead end (got: %r)" % (out,))
        self.assertEqual(out.get("failed_subtask_ids"), [sub.id],
                         "the refusal must name the piece that failed")
        self.assertIn(sub.id, out.get("note", ""),
                      "the note must name the piece that failed")

    def test_the_way_out_carries_the_role_the_file_and_the_notes(self) -> None:
        """The COO must not have to work out the path or the notes."""
        sub = self._failed_piece()
        out = self._empty_plan()

        replacements = out.get("replacements") or []
        self.assertEqual(len(replacements), 1,
                         "the refusal must carry the replacement the job owes")
        one = replacements[0]
        self.assertEqual(one.get("role"), "Programmer",
                         "the replacement must keep the failed piece's role")
        self.assertEqual(one.get("output_path"),
                         f"jobs/{self.task.id}/index.html",
                         "the replacement must keep the failed piece's FILE")
        self.assertIn("ESPRESSO GRIND IS STILL HARD-CODED",
                      str(one.get("qc_feedback") or ""),
                      "the replacement must carry the notes that failed it")

    def test_the_way_out_can_be_copied_into_the_next_call(self) -> None:
        """The payload must be ready to pass, not a description of one."""
        self._failed_piece()
        out = self._empty_plan()

        payload = out.get("subtasks") or []
        self.assertEqual(len(payload), 1,
                         "the refusal must carry a ready-to-pass plan item")
        item = payload[0]
        self.assertEqual(item.get("assigned_to"), "Programmer")
        self.assertEqual(item.get("output_path"),
                         f"jobs/{self.task.id}/index.html")
        self.assertTrue((item.get("spec") or {}).get("revision_of"),
                        "the replacement must name the piece it replaces")
        self.assertTrue((item.get("spec") or {}).get("qc_feedback"),
                        "the replacement must carry the notes verbatim")

    def test_the_way_out_is_a_plan_the_kernel_accepts(self) -> None:
        """The correction must actually work: copy it and it goes through.

        This is the proof that the refusal is a CORRECTION and not a
        decoration -- the payload the refusal hands over is a plan the
        kernel accepts, even though this task's plan is already locked.
        """
        sub = self._failed_piece()
        out = self._empty_plan()
        payload = out.get("subtasks") or []

        accepted = self._plan(payload)
        self.assertFalse(accepted.get("already_submitted"),
                         "the named way out must be accepted by the plan lock "
                         "(got: %r)" % (accepted,))
        self.assertTrue(accepted.get("subtask_ids"),
                        "the named way out must produce a piece (got: %r)"
                        % (accepted,))
        new_sub = self.store.get_subtask(accepted["subtask_ids"][0])
        self.assertEqual(new_sub.supersedes, sub.id,
                         "the replacement must supersede the failed piece")
        self.assertEqual(new_sub.spec.get("qc_feedback"),
                         "ESPRESSO GRIND IS STILL HARD-CODED")


class TestTheOldCasesStillHold(_V2159Base):
    """A change that widens a feature must also prove the old case works."""

    def test_a_task_with_no_failed_piece_gets_the_bare_error(self) -> None:
        """No failed piece, no revision, no invented way out."""
        out = self._empty_plan()
        self.assertIn("error", out)
        self.assertFalse(out.get("correctable"),
                         "there is nothing to correct when nothing failed")
        self.assertFalse(out.get("replacements"),
                         "the kernel must not invent a replacement")
        self.assertFalse(out.get("subtasks"),
                         "the kernel must not invent a plan")

    def test_a_worker_that_dropped_its_assignment_keeps_its_reason(self) -> None:
        """The stall reason for a worker is unchanged."""
        sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Designer",
            title="Write the spec", spec={}, final=True)
        sub.transition(SubtaskState.RUNNING, by="COO")
        self.store.save_subtask(sub)

        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(
                self.bus._fail_stalled_task(self.task.id, "Designer", 4))
        finally:
            loop.close()

        task = self.store.get(self.task.id)
        self.assertEqual(task.state, TaskState.FAILED)
        reason = " ".join(str(h.get("note") or "") for h in (task.history or []))
        self.assertIn("no progress", reason,
                      "a worker that dropped its assignment keeps its reason")


class TestTheRevisionRequestNamesTheFile(_V2159Base):
    """The request said "same output_path" and never said WHICH path."""

    def _request(self) -> dict:
        self._failed_piece()
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(self.bus._publish_stall_recovery(
                self.task.id, "COO", "revision needed"))
        finally:
            loop.close()
        bodies = [m.body for m in self._drain(self.coo_q)
                  if isinstance(m.body, dict)]
        self.assertTrue(bodies, "the watchdog must have asked the COO")
        return bodies[-1]

    def test_the_request_names_the_path(self) -> None:
        body = self._request()
        paths = body.get("output_paths") or {}
        self.assertTrue(paths, "the request must name the failed piece's file")
        named = " ".join(str(v) for v in paths.values())
        self.assertIn("index.html", named,
                      "the request must name the file the replacement writes")
        self.assertIn("index.html", str(body.get("text") or ""),
                      "the request's TEXT must name the file too")

    def test_the_request_carries_the_replacement(self) -> None:
        body = self._request()
        self.assertTrue(body.get("replacements"),
                        "the request must carry the replacement the job owes")
        self.assertTrue(body.get("subtasks"),
                        "the request must carry a ready-to-pass plan item")


if __name__ == "__main__":
    unittest.main()
