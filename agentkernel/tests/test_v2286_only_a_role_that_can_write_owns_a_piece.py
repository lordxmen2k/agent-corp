"""ONLY A ROLE THAT CAN WRITE OWNS A PIECE. (v2.2.286)

Live proof -- the customer's own job, the LumiGreet job (``8d350c8a``),
measured on 2026-11-12.

The job had 2440 pieces. 792 of them were SUPERSEDED, and 1844 carried a
``supersedes`` link. The company's own log shows the loop, once per
round::

    hand-off on disk REFUSED for 8d350c8a: piece a27ed84e is a revision
    and the worker wrote nothing this turn
    hand-off on disk REFUSED and CAPPED for 8d350c8a: the worker did not
    redo the work the QC asked for after 3 refusals
    plan-reconcile: task 8d350c8a -- superseded 1 orphan piece(s)

ALL 28 of the job's declared files were on disk and NONE of them was
empty. The work was DONE. The job could not close.

WHY IT COULD NOT CLOSE -- and it is not the reason it looks like:

The cap was counted PER PIECE. The COO re-plans the same file as a
FRESH piece, and a fresh piece starts at zero, so three refusals fail
one piece and the next three refusals fail the next piece -- for ever.
The cap never bounded the JOB.

So the cap is now read across the WHOLE JOB for the SAME FILE. A file
that has been refused three times is a file the job has had its chances
on, whichever piece was holding it that time.

TWO MORE THINGS, both proven by the same live job:

* A PROVIDER REFUSAL IS NOT THE WORKER'S FAULT. MiniMax was answering
  HTTP 429 -- "Token Plan rate limit reached" -- so the worker never
  got a turn and never had the chance to rewrite the file. Charging
  that to the worker charges the customer for the provider's rate
  limit. A provider-caused refusal is recorded and counted SEPARATELY.

* A PIECE THAT OWNS A FILE MUST BE OWNED BY A ROLE THAT CAN WRITE. The
  live job had eight pieces assigned to QC -- the REVIEWER, which has
  no ``write_file``. Such a piece can never produce its file, so it can
  only ever fail, and the job spins on it.

These checks fail on the old tree, on the ASSERTION and not on an
import.
"""

from __future__ import annotations

import asyncio
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext, _create_subtask  # noqa: E402


def _must_have(module, name):
    """A name the old tree does not have -- as an ASSERTION, not an import.

    These checks must fail on the old tree on the ASSERTION, so a name
    that does not exist yet is reported as a failure rather than as an
    ImportError that stops the whole module from loading.
    """
    try:
        return getattr(module, name)
    except AttributeError:
        raise AssertionError(
            "%s.%s must exist: it is the ONE answer to 'can this role "
            "write a file?', and the gate that keeps a piece that owns a "
            "file out of a role that cannot write needs it"
            % (getattr(module, "__name__", module), name))


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class _NeverModel:
    async def call(self, *a, **kw):  # pragma: no cover - never called
        raise AssertionError("the model must not be called in this test")

    async def image_generate(self, *a, **kw):  # pragma: no cover
        raise AssertionError("no image in this test")


class _State:
    calls: list = []


class TestTheCapIsTheJobs(unittest.TestCase):
    """The refusal cap is per FILE and it spans the whole job."""

    MAX = 3

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-test"
        self.base = self.root / "companies" / self.cid
        self.job_id = "8d350c8a-39b8-4680-9aeb-b1727c11b4fe"
        self.job_dir = self.base / "workspace" / "jobs" / self.job_id
        self.job_dir.mkdir(parents=True, exist_ok=True)
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        from agentkernel.bus import MessageBus
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.store = TaskStore(self.base / "tasks.json")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)

        self.task = Task.new(
            "LumiGreet",
            spec={"brief": "Build LumiGreet.",
                  "output_path": f"jobs/{self.job_id}/index.html"},
            created_by="OWNER",
        )
        self.task.id = self.job_id
        self.store.save(self.task)

        self.page = "jobs/%s/index.html" % self.job_id
        _write(self.job_dir / "index.html", "<html>the rejected draft</html>")

        self.piece = Subtask.new(
            parent_id=self.job_id,
            assigned_to="Programmer",
            title="the page",
            spec={"output_path": self.page},
            final=True,
        )
        self.piece.state = SubtaskState.RUNNING
        self.store.save_subtask(self.piece)
        self._record_the_verdict()

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

    # -- helpers ---------------------------------------------------------

    def _record_the_verdict(self) -> None:
        from agentkernel.tools import _record_qc_verdict
        ctx = ToolContext(
            role="QC", company_id=self.cid, bus=self.bus,
            tasks=self.store, state=_State(), meter=None,
            current_task_id=self.job_id,
            current_subtask_id=self.piece.id,
        )
        asyncio.run(_record_qc_verdict(
            self.store.get_subtask(self.piece.id), "fail",
            "the page is not good enough", self.page, ctx))

    def _second_page(self, folder: str) -> tuple[Subtask, str]:
        """A DIFFERENT file, in a different folder, with the SAME NAME.

        ``frontend/index.html`` and ``public/index.html`` are two files.
        A job that has both must not give up on one of them because the
        other was refused.
        """
        path = "jobs/%s/%s/index.html" % (self.job_id, folder)
        _write(self.job_dir / folder / "index.html",
               "<html>the other rejected draft</html>")
        piece = Subtask.new(
            parent_id=self.job_id,
            assigned_to="Programmer",
            title="the %s page" % folder,
            spec={"output_path": path},
            final=True,
        )
        piece.state = SubtaskState.RUNNING
        self.store.save_subtask(piece)
        from agentkernel.tools import _record_qc_verdict
        ctx = ToolContext(
            role="QC", company_id=self.cid, bus=self.bus,
            tasks=self.store, state=_State(), meter=None,
            current_task_id=self.job_id,
            current_subtask_id=piece.id,
        )
        asyncio.run(_record_qc_verdict(
            self.store.get_subtask(piece.id), "fail",
            "that page is not good enough either", path, ctx))
        return piece, path

    def _revision_for(self, original: Subtask, path: str) -> Subtask:
        """A revision of ``original`` that owns ``path``."""
        revision = Subtask.new(
            parent_id=self.job_id,
            assigned_to="Programmer",
            title="%s (revision)" % original.title,
            spec={"output_path": path,
                  "revision_of": original.id,
                  "qc_feedback": "the page is not good enough"},
            final=True,
        )
        revision.state = SubtaskState.RUNNING
        self.store.save_subtask(revision)
        return revision

    def _revision(self, piece_id: str = "", spec_extra: dict | None = None
                  ) -> Subtask:
        spec = {"output_path": self.page,
                "revision_of": self.piece.id,
                "qc_feedback": "the page is not good enough"}
        spec.update(spec_extra or {})
        revision = Subtask.new(
            parent_id=self.job_id,
            assigned_to="Programmer",
            title="the page (revision)",
            spec=spec,
            final=True,
        )
        if piece_id:
            revision.id = piece_id
        revision.state = SubtaskState.RUNNING
        self.store.save_subtask(revision)
        return revision

    def _agent(self, revision: Subtask) -> Agent:
        cfg = AgentConfig(
            role="Programmer",
            company_id=self.cid,
            system_prompt="",
            inbox=asyncio.Queue(),
            preferred_model="test-model",
        )
        ag = Agent(config=cfg, bus=self.bus, tasks=self.store,
                   meter=None, model_client=_NeverModel())
        ag.current_task_id = self.job_id
        ag.current_subtask_id = revision.id
        return ag

    def _age_the_refusals(self, revision: Subtask) -> None:
        """Make the refusals OLD enough to count as separate attempts."""
        piece = self.store.get_subtask(revision.id)
        notes = getattr(piece, "notes", None) or []
        refusals = [n for n in notes
                    if isinstance(n, dict)
                    and n.get("kind") == "revision_handoff_refused"]
        now = time.time()
        for i, n in enumerate(refusals):
            n["at"] = now - 300.0 * (len(refusals) - i)
        piece.notes = notes
        self.store.save_subtask(piece)

    def _refuse_once(self, revision: Subtask, provider_refused: bool = False):
        """One turn of the worker that does NOT redo the work."""
        ag = self._agent(revision)
        # v2.2.286. The provider refused the turn: the worker never got
        # to rewrite the file.
        ag._turn_provider_refused = bool(provider_refused)
        sent: list = []
        published: list = []

        async def _fake_execute(tool_call, event=None):
            sent.append(tool_call)
            return {}

        async def _fake_publish(message, *a, **kw):
            published.append(message)
            return True

        ag._execute_tool = _fake_execute  # type: ignore[assignment]
        with patch.object(self.bus, "publish", new=_fake_publish):
            with patch.object(ag, "_publish_to_self", new=AsyncMock()):
                handed = asyncio.run(ag._hand_off_code_deliverable(None))
        return handed, sent, published

    # -- the checks ------------------------------------------------------

    def test_a_fresh_piece_for_the_same_file_does_not_restart_the_cap(
            self) -> None:
        """THE TREADMILL. A re-planned file starts at the cap, not at zero.

        Live proof: 792 superseded pieces on one job, and the cap never
        bounded anything -- because the COO re-plans the SAME FILE as a
        FRESH piece, and a fresh piece started at zero.
        """
        first = self._revision()
        for _ in range(self.MAX):
            self._age_the_refusals(first)
            self._refuse_once(first)
        self._age_the_refusals(first)
        self._refuse_once(first)
        self.assertEqual(
            self.store.get_subtask(first.id).state, SubtaskState.FAILED,
            "the first piece must have been capped")

        # The COO re-plans the SAME file as a fresh piece.
        second = self._revision()
        self.assertNotEqual(first.id, second.id,
                            "the re-plan must be a fresh piece")

        handed, sent, _ = self._refuse_once(second)
        self.assertFalse(handed,
                         "the rejected bytes must not go to the QC")
        self.assertEqual(sent, [])
        after = self.store.get_subtask(second.id)
        self.assertEqual(
            after.state, SubtaskState.FAILED,
            "the file has already been refused %d times by this job -- the "
            "fresh piece must start at the JOB's count, not at zero, or "
            "the job spins for ever" % self.MAX)

    def test_a_provider_refusal_does_not_consume_the_cap(self) -> None:
        """A refusal the PROVIDER caused is not the worker's refusal.

        Live proof: MiniMax answered HTTP 429 -- "Token Plan rate limit
        reached" -- so the worker never got a turn and never had the
        chance to rewrite the file. Counting that against the worker
        charges the customer for the provider's rate limit.
        """
        revision = self._revision()
        # One MORE than the cap, so the difference is visible: the cap
        # fires on the refusal that follows the third.
        for _ in range(self.MAX + 1):
            self._age_the_refusals(revision)
            self._refuse_once(revision, provider_refused=True)
        after = self.store.get_subtask(revision.id)
        self.assertEqual(
            after.state, SubtaskState.RUNNING,
            "the provider refused every one of these turns, so the worker "
            "never had its chances -- the piece must NOT be failed, and "
            "the customer must not be charged for the rate limit")

    def test_a_provider_refusal_is_still_recorded(self) -> None:
        """It happened, so the log says so -- it just does not count."""
        revision = self._revision()
        self._refuse_once(revision, provider_refused=True)
        piece = self.store.get_subtask(revision.id)
        notes = [n for n in (piece.notes or [])
                 if isinstance(n, dict)
                 and n.get("kind") == "revision_handoff_refused"]
        self.assertTrue(notes,
                        "the refusal must be recorded: it happened")
        self.assertTrue(notes[-1].get("provider_refused"),
                        "the record must say the PROVIDER refused the turn")

    def test_the_old_case_still_works(self) -> None:
        """A worker's own refusals still count, and still cap."""
        revision = self._revision()
        for _ in range(self.MAX):
            self._age_the_refusals(revision)
            self._refuse_once(revision)
        self._age_the_refusals(revision)
        self._refuse_once(revision)
        after = self.store.get_subtask(revision.id)
        self.assertEqual(
            after.state, SubtaskState.FAILED,
            "three refusals of the worker's own must still fail the piece")

    def test_two_files_with_the_same_name_do_not_share_a_count(self) -> None:
        """v2.2.289. ONE KEY FOR THE SAME FILE.

        The house has ALREADY been burned by a basename comparison on
        this very job: [10.242] (v2.2.242) fixed the same mistake for
        the ownership reader, because "backend/src/config.ts" was never
        the same file as "config.ts" and a piece that wrote one of them
        owned NOTHING.

        So the cap must not compare by name either. ``frontend/
        index.html`` and ``public/index.html`` are TWO files, and a job
        that has both must not give up on one of them because the other
        was refused.
        """
        first = self._revision()
        for _ in range(self.MAX):
            self._age_the_refusals(first)
            self._refuse_once(first)
        self._age_the_refusals(first)
        self._refuse_once(first)
        self.assertEqual(
            self.store.get_subtask(first.id).state, SubtaskState.FAILED,
            "the first file must have been capped")

        original, path = self._second_page("public")
        second = self._revision_for(original, path)
        handed, sent, _ = self._refuse_once(second)
        self.assertFalse(handed,
                         "the rejected bytes must not go to the QC")
        self.assertEqual(sent, [])
        after = self.store.get_subtask(second.id)
        self.assertEqual(
            after.state, SubtaskState.RUNNING,
            "the other file has been refused ONCE and has had no chances "
            "of its own -- it must not inherit the other file's refusals "
            "because they share a NAME")


class TestOnlyARoleThatCanWriteOwnsAPiece(unittest.TestCase):
    """A piece that owns a FILE must be owned by a role that can write."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-test"
        self.base = self.root / "companies" / self.cid
        self.base.mkdir(parents=True, exist_ok=True)
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        from agentkernel.bus import MessageBus
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.store = TaskStore(self.base / "tasks.json")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.job_id = "job-1"
        self.task = Task.new("LumiGreet", spec={"brief": "b"},
                             created_by="OWNER")
        self.task.id = self.job_id
        self.store.save(self.task)

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

    def _ctx(self, role: str = "COO") -> ToolContext:
        return ToolContext(
            role=role, company_id=self.cid, bus=self.bus,
            tasks=self.store, state=_State(), meter=None,
            current_task_id=self.job_id,
        )

    def _create(self, assigned_to: str, spec: dict) -> dict:
        return asyncio.run(_create_subtask.fn(
            {"parent_id": self.job_id, "assigned_to": assigned_to,
             "title": "a piece", "spec": spec}, self._ctx()))

    # -- the checks ------------------------------------------------------

    def test_a_role_that_cannot_write_cannot_own_a_file(self) -> None:
        """Live proof: eight pieces assigned to QC, the REVIEWER."""
        out = self._create("QC", {"output_path": "jobs/job-1/index.html"})
        self.assertTrue(
            out.get("write_capability_refused"),
            "QC has no write_file, so a piece that owns a file can never "
            "produce it -- the piece must be refused: %r" % (out,))
        self.assertTrue(out.get("writable_roles"),
                        "the refusal must name the roles that CAN write, "
                        "so the COO can fix the plan in this turn")

    def test_the_role_name_is_matched_without_caring_about_case(self) -> None:
        """The live stores carry ``qc``, ``QC`` and ``programmer`` alike."""
        for spelling in ("qc", "QC", "Qc"):
            out = self._create(spelling,
                               {"output_path": "jobs/job-1/index.html"})
            self.assertTrue(
                out.get("write_capability_refused"),
                "the role name %r must be read the same way as %r: %r"
                % (spelling, "QC", out))

    def test_a_piece_that_owns_no_file_is_not_gated(self) -> None:
        """The reviewer ruling on work is a real job with no file."""
        out = self._create("QC", {"brief": "review the draft"})
        self.assertFalse(out.get("write_capability_refused"),
                         "a piece with no file has nothing it cannot "
                         "write: %r" % (out,))
        self.assertNotIn("error", out,
                         "the piece must have been created: %r" % (out,))

    def test_a_role_that_can_write_still_owns_its_file(self) -> None:
        """The old case must keep working: a Programmer owns a file."""
        out = self._create("Programmer",
                           {"output_path": "jobs/job-1/index.html"})
        self.assertFalse(out.get("write_capability_refused"),
                         "a Programmer can write: %r" % (out,))
        self.assertNotIn("error", out,
                         "the piece must have been created: %r" % (out,))

    def test_the_plan_gate_says_the_same_thing(self) -> None:
        """The old case must keep working: the plan refuses QC too.

        The plan already refuses a piece owned by an orchestrator, and
        its message is the better one ("the reviewer is not a worker"),
        so the plan gate is left exactly where it was. The hole this
        version closes is ``create_subtask``, which had NO check at all.
        """
        from agentkernel.tools import _submit_plan
        out = asyncio.run(_submit_plan.fn(
            {"task_id": self.job_id,
             "subtasks": [{"title": "the page",
                           "assigned_to": "QC",
                           "spec": {"output_path": "jobs/job-1/index.html"},
                           "final": True}]}, self._ctx()))
        self.assertEqual(
            "plan_orchestrator_piece", out.get("refused"),
            "the plan must refuse a piece owned by the reviewer: %r"
            % (out,))

    def test_a_role_that_cannot_write_is_replaced_for_a_revision(self) -> None:
        """A revision must not inherit a role that cannot write.

        Live proof: the change-request path copied the ORIGINAL piece's
        role onto the revision. When the original was owned by QC -- the
        REVIEWER -- the revision was owned by it too, and a revision
        owned by a role that cannot write can never change the file it
        owns.
        """
        from agentkernel import prompts, tools
        writable_role_for = _must_have(tools, "writable_role_for")
        replaced = writable_role_for(["QC", "Programmer", "Designer"], "QC")
        self.assertNotEqual("QC", replaced,
                            "the revision must not be owned by the "
                            "reviewer")
        role_can_write = _must_have(prompts, "role_can_write")
        self.assertTrue(
            role_can_write(replaced),
            "the replacement must be a role that can write: %r" % (replaced,))
        self.assertTrue(
            role_can_write(writable_role_for(["QC", "Programmer"], "Programmer")),
            "a role that CAN write keeps the piece -- the old case must "
            "still work")


if __name__ == "__main__":
    unittest.main()
