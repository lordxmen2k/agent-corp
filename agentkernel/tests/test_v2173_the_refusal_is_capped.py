"""THE REFUSAL MUST BE CAPPED.

v2.2.173. Live proof, on the deployed product.

The v2.2.129 gate refuses to hand over the file the QC already
rejected. That is right. It is also, as it stood, a loop.

The live product's own log:

    cf04de83   734 refusals   09:54:46 -> 10:32:26   (599 minutes)
    be537754   121 refusals   13:27:45 -> 13:50:12   (105 minutes)
    a1c9c5c8    77 refusals   08:51:32 -> 09:24:50   ( 42 minutes)
    020b839b     5 refusals   13:57:27 -> 13:58:29

Every one of those is a turn, a model call and a message to the
worker. The worker was told to redo the work, did not, and was told
again. Three of the four jobs were burning minutes of wall clock and
provider budget on a sentence nobody was acting on.

The rule the house already knows: every retry, watchdog and guidance
loop needs a cap. The correction the model ignores twice is not
information; it is a loop. The same is true of the refusal.

So the refusal is capped at three, and then the piece FAILS -- because
a failed piece is a piece the COO re-plans, and a failure is a plan
somebody can see. A refusal that repeats for ever is a job nobody is
steering.

The count lives on the PIECE, in its notes, because the piece is the
thing that is being asked again: the agent is recreated per turn, the
piece is not. A cap that resets each turn is not a cap.

These tests fail on the old tree, on ASSERTIONS: the old gate refused
for ever and never failed the piece.
"""
from __future__ import annotations

import asyncio
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from agentkernel.agent import Agent, AgentConfig
from agentkernel.task import Subtask, SubtaskState, Task, TaskState
from agentkernel.task_store import TaskStore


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


class TestTheRefusalIsCapped(unittest.TestCase):
    """The live loop, reduced to the smallest shape that still loops."""

    MAX = 3

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-test"
        self.base = self.root / "companies" / self.cid
        self.job_id = "be537754-4a5c-4b6a-9c1d-2e3f40506061"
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
            "Drip Dash",
            spec={"brief": "Build Drip Dash.",
                  "output_path": f"jobs/{self.job_id}/index.html"},
            created_by="OWNER",
        )
        self.task.id = self.job_id
        self.store.save(self.task)

        # The file the QC rejected.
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

        # The QC ruled on it and rejected it: the piece carries the
        # hash of the content the QC judged.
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
        from agentkernel.tools import ToolContext, _record_qc_verdict
        ctx = ToolContext(
            role="QC", company_id=self.cid, bus=self.bus,
            tasks=self.store, state=_State(), meter=None,
            current_task_id=self.job_id,
            current_subtask_id=self.piece.id,
        )
        asyncio.run(_record_qc_verdict(
            self.store.get_subtask(self.piece.id), "fail",
            "the page is not good enough", self.page, ctx))

    def _revision(self) -> Subtask:
        revision = Subtask.new(
            parent_id=self.job_id,
            assigned_to="Programmer",
            title="the page (revision)",
            spec={"output_path": self.page,
                  "revision_of": self.piece.id,
                  "qc_feedback": "the page is not good enough"},
            final=True,
        )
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
        """Make the refusals OLD enough to count as separate attempts.

        v2.2.226. A BURST OF REFUSALS IS ONE REFUSAL.

        The Programmer role is a POOL: three instances of it were live on
        the LumiGreet job, and each one that picked the piece up found
        the file unchanged and refused the hand-over. THREE REFUSALS
        LANDED INSIDE SEVENTEEN SECONDS and the cap fired, so the piece
        failed -- not because the worker had refused three times over
        three attempts, but because three instances of the same worker
        had refused at once.

        So the cap counts refusals that are at least
        ``_REVISION_REFUSAL_WINDOW`` seconds apart. A test that wants to
        reach the cap has to let that time pass.
        """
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

    def _refuse_once(self, revision: Subtask):
        """One turn of the worker that does NOT redo the work.

        A FRESH agent each time: the cap has to survive the turn.
        """
        ag = self._agent(revision)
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

    def test_the_first_refusal_tells_the_worker_to_redo_the_work(self):
        revision = self._revision()
        handed, sent, _ = self._refuse_once(revision)
        self.assertFalse(handed)
        self.assertEqual(sent, [])
        self.assertEqual(
            self.store.get_subtask(revision.id).state, SubtaskState.RUNNING,
            "the first refusal must not fail the piece: the worker still "
            "has its chances",
        )

    def test_the_refusal_is_capped_and_the_piece_fails(self):
        """THE FIX: three refusals, then the piece fails."""
        revision = self._revision()
        for attempt in range(self.MAX):
            # v2.2.226. The refusals are APART: a burst is one refusal.
            self._age_the_refusals(revision)
            handed, sent, _ = self._refuse_once(revision)
            self.assertFalse(
                handed,
                "refusal %d handed the rejected bytes to the QC" % (attempt + 1))
            self.assertEqual(sent, [])
            self.assertEqual(
                self.store.get_subtask(revision.id).state, SubtaskState.RUNNING,
                "refusal %d must not fail the piece: the worker still has "
                "its chances" % (attempt + 1),
            )

        # The cap: the worker has been refused MAX times and has not
        # redone the work. The piece fails, so the COO re-plans it.
        handed, sent, _ = self._refuse_once(revision)
        self.assertFalse(handed)
        self.assertEqual(sent, [])

        failed = self.store.get_subtask(revision.id)
        self.assertEqual(
            failed.state, SubtaskState.FAILED,
            "after %d refusals the piece must fail, so the COO can re-plan "
            "it -- a refusal that repeats for ever is a job nobody is "
            "steering" % self.MAX,
        )
        history = failed.history or []
        self.assertTrue(history, "the failure must be recorded")
        self.assertIn(
            "did not redo the work", str(history[-1].get("note") or ""),
            "the failure must say WHY the piece failed",
        )

    def test_the_cap_tells_the_coo_to_re_plan(self):
        revision = self._revision()
        published: list = []
        for _ in range(self.MAX):
            # v2.2.226. The refusals are APART: a burst is one refusal.
            self._age_the_refusals(revision)
            _, _, published = self._refuse_once(revision)
        self._age_the_refusals(revision)
        _, _, published = self._refuse_once(revision)
        to_coo = [m for m in published
                  if str(getattr(m, "to_role", "")) == "COO"]
        self.assertTrue(
            to_coo,
            "when the cap is reached the COO must be told to re-plan; "
            "nobody else is steering the job",
        )
        body = getattr(to_coo[-1], "body", {}) or {}
        self.assertTrue(body.get("failed_piece"))

    def test_the_cap_survives_the_turn(self):
        """A cap that resets each turn is not a cap."""
        revision = self._revision()
        for _ in range(self.MAX - 1):
            # v2.2.226. The refusals are APART: a burst is one refusal.
            self._age_the_refusals(revision)
            self._refuse_once(revision)
        # A brand new agent, a brand new turn: the count is still there.
        ag = self._agent(revision)
        piece = self.store.get_subtask(revision.id)
        notes = piece.notes or []
        counted = sum(1 for n in notes
                      if isinstance(n, dict)
                      and n.get("kind") == "revision_handoff_refused")
        self.assertEqual(
            counted, self.MAX - 1,
            "the refusal count must live with the PIECE, not with the turn",
        )
        counter = getattr(ag, "_revision_refusal_count", None)
        self.assertIsNotNone(
            counter, "the reader that counts the refusals must exist")
        self.assertEqual(counter(piece), self.MAX - 1)

        handed, sent, _ = self._refuse_once(revision)
        self.assertFalse(handed)
        self.assertEqual(sent, [])
        self.assertEqual(
            self.store.get_subtask(revision.id).state, SubtaskState.RUNNING,
            "the last refusal before the cap must still be a refusal",
        )
        # v2.2.226. The refusals are APART: a burst is one refusal. The
        # refusal before this one landed in the same second, so it is
        # aged before the cap is measured.
        self._age_the_refusals(revision)
        handed, sent, _ = self._refuse_once(revision)
        self.assertFalse(handed)
        self.assertEqual(
            self.store.get_subtask(revision.id).state, SubtaskState.FAILED,
            "the refusal after the cap must fail the piece",
        )

    def test_the_counter_is_recorded_on_the_piece(self):
        revision = self._revision()
        self._refuse_once(revision)
        piece = self.store.get_subtask(revision.id)
        kinds = [n.get("kind") for n in (piece.notes or [])
                 if isinstance(n, dict)]
        self.assertIn(
            "revision_handoff_refused", kinds,
            "the refusal must be recorded on the piece so the count "
            "survives the turn",
        )

    # -- the old cases ---------------------------------------------------

    def test_a_revision_that_rewrote_the_file_still_hands_over(self):
        """The old case must keep working: real new work goes through."""
        revision = self._revision()
        _write(self.job_dir / "index.html",
               "<html>a new draft that is not the rejected one</html>")
        ag = self._agent(revision)
        sent: list = []

        async def _fake_execute(tool_call, event=None):
            sent.append(tool_call)
            return {}

        ag._execute_tool = _fake_execute  # type: ignore[assignment]
        with patch.object(ag, "_publish_to_self", new=AsyncMock()):
            handed = asyncio.run(ag._hand_off_code_deliverable(None))
        self.assertTrue(handed, "new work must still hand over")
        self.assertEqual(len(sent), 1)

    def test_a_first_draft_is_unaffected(self):
        """The old case must keep working: a first draft goes through."""
        draft = Subtask.new(
            parent_id=self.job_id,
            assigned_to="Programmer",
            title="another page",
            spec={"output_path": "jobs/%s/other.html" % self.job_id},
            final=True,
        )
        draft.state = SubtaskState.RUNNING
        self.store.save_subtask(draft)
        _write(self.job_dir / "other.html", "<html>fine</html>")
        ag = self._agent(draft)
        sent: list = []

        async def _fake_execute(tool_call, event=None):
            sent.append(tool_call)
            return {}

        ag._execute_tool = _fake_execute  # type: ignore[assignment]
        with patch.object(ag, "_publish_to_self", new=AsyncMock()):
            handed = asyncio.run(ag._hand_off_code_deliverable(None))
        self.assertTrue(handed)
        self.assertEqual(len(sent), 1)


if __name__ == "__main__":
    unittest.main()
