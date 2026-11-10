"""v2.2.243: ONE FILE, ONE PIECE IN THE RESCUE PLAN.

Found LIVE on the deployed v2.2.242 build, on the LumiGreet job
(``8d350c8a-39b8-4680-9aeb-b1727c11b4fe``).

    "jobs need to finnish there is no getting stuck unless its something
    like the API key stops working bots dont get to decide the completion
    of the job."

The job's rescue plan was REFUSED, and the minute later the job was
given up on::

    the kernel could not plan the replacement for 8d350c8a: duplicate
    title 'frontend/src/App.tsx -- owed by the job (no owner) (2)' in
    plan (also at index 2). Each subtask must have a unique title.

    stall watchdog: giving up on task 8d350c8a -- the piece(s) 514482dd
    (...) failed and no replacement was planned after 3 re-asks (limit 3)

A refused plan is not a plan: the job's rescue produced NOTHING, so the
work was never picked up again, and the watchdog -- the last thing
standing between a stuck job and a customer waiting for it -- gave up.

**Why the plan had two of everything.**

The plan is built from two sources:

* the REPLACEMENT of every piece that FAILED, and
* the OWED file -- a declared file no piece owns any more.

Those two sources met on the same files. A file whose pieces have all
failed is owned by nobody (a FAILED piece owns its file, but a piece
that has been SUPERSEDED owns nothing), so the owed reader reported it
-- and the replacement reader reported the same file, because the piece
that failed owned it.

So the plan named twenty-five owed files TWICE. The title counter
(v2.2.194) made the second copy unique by numbering it "(2)" -- and
because the two copies were numbered by the counter in the order they
appeared, the copy from the REPLACEMENTS and the copy from the OWED
READER both ended up with the same "(2)" title. The planner refuses a
plan with two pieces of the same title, so the WHOLE plan was refused:
not one of the twenty-five files was picked up.

**And the file was named twice before that**, because the owed reader
compared a piece's BASENAME with the contract's file NAMES. The
contract declares "frontend/src/App.tsx"; the piece's basename is
"App.tsx"; they are never equal, so the owed reader said the file was
owed even while a live piece was writing it.

So the rule is one file, one piece:

* a file is named ONCE in the plan, no matter how many pieces failed on
  it, and
* the owed reader compares PATHS, so a file a piece owns is not owed.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import paths  # noqa: E402
from agentkernel.agent import _replacement_rescue_plan  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

DECLARED = ["frontend/index.html", "backend/src/config.ts"]


class _Harness(unittest.TestCase):
    """One job, with pieces, in a store the kernel can read."""

    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="v2243-")
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp
        self.addCleanup(self._restore_env)
        self.cid = "co-v2243"
        self.company = Path(self._tmp) / "companies" / "companies" / self.cid
        self.company.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(self.company / "tasks.json")
        self.job = Task.new(
            "LumiGreet",
            spec={"deliverable_spec": {
                "required_files": list(DECLARED),
                "entry": "frontend/index.html",
            }},
            created_by="OWNER")
        self.store.save(self.job)

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _piece(self, name: str, state: SubtaskState,
               role: str = "Programmer", title: str | None = None) -> Subtask:
        piece = Subtask.new(
            parent_id=self.job.id, assigned_to=role,
            title=title or ("write %s" % name),
            spec={"output_path": "jobs/%s/%s" % (self.job.id, name)})
        piece.state = state
        self.store.save_subtask(piece)
        return piece

    def _plan(self) -> list:
        return _replacement_rescue_plan(self.store, self.job.id)


class TestTheOwedReaderKnowsAPath(unittest.TestCase):
    """v2.2.242c. THE OWED READER COMPARES PATHS."""

    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="v2243-owed-")
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp
        self.addCleanup(self._restore_env)
        self.store = TaskStore(Path(self._tmp) / "tasks.json")
        self.job = Task.new("LumiGreet",
                            spec={"deliverable_spec": {
                                "required_files": list(DECLARED)}},
                            created_by="OWNER")
        self.store.save(self.job)

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _piece(self, name: str, state: SubtaskState) -> Subtask:
        piece = Subtask.new(
            parent_id=self.job.id, assigned_to="Programmer",
            title="write %s" % name,
            spec={"output_path": "jobs/%s/%s" % (self.job.id, name)})
        piece.state = state
        self.store.save_subtask(piece)
        return piece

    def test_a_failed_piece_still_owns_its_file(self) -> None:
        """THE regression: the file was owed WHILE a piece was writing it.

        The piece's claim is "jobs/<job>/frontend/index.html" and the
        contract declares "frontend/index.html". A basename comparison
        said "index.html" is not "frontend/index.html", so the file was
        reported as owed -- and the rescue plan named it a second time.
        """
        self._piece("frontend/index.html", SubtaskState.FAILED)
        owed = paths.owed_declared_files(
            self.store, self.job.id, list(DECLARED))
        self.assertNotIn("frontend/index.html", [o["file"] for o in owed],
                         "a failed piece still owns its file")

    def test_a_running_piece_still_owns_its_file(self) -> None:
        self._piece("frontend/index.html", SubtaskState.RUNNING)
        owed = paths.owed_declared_files(
            self.store, self.job.id, list(DECLARED))
        self.assertNotIn("frontend/index.html", [o["file"] for o in owed],
                         "a running piece owns its file")

    def test_a_file_nobody_owns_is_still_owed(self) -> None:
        """The fix is not 'nothing is owed any more'."""
        self._piece("frontend/index.html", SubtaskState.FAILED)
        owed = paths.owed_declared_files(
            self.store, self.job.id, list(DECLARED))
        self.assertIn("backend/src/config.ts", [o["file"] for o in owed],
                      "a file no piece owns is owed")


class TestOneFileOnePieceInThePlan(_Harness):
    """v2.2.243. THE PLAN NAMES A FILE ONCE."""

    def test_a_file_failed_twice_is_named_once(self) -> None:
        """THE regression: the plan named the file twice.

        Two pieces failed on the same file -- a rescue piece and its own
        replacement -- and the plan asked for the file twice.
        """
        self._piece("frontend/index.html", SubtaskState.FAILED)
        self._piece("frontend/index.html", SubtaskState.FAILED)
        plan = self._plan()
        paths_in_plan = [str(p.get("output_path") or "") for p in plan]
        self.assertEqual(
            1, len([p for p in paths_in_plan
                    if p.endswith("frontend/index.html")]),
            "the plan must name the file once: %r" % (paths_in_plan,))

    def test_a_file_that_is_owed_and_replaced_is_named_once(self) -> None:
        """The two sources of the plan met on the same file."""
        self._piece("frontend/index.html", SubtaskState.FAILED)
        self._piece("frontend/index.html", SubtaskState.SUPERSEDED)
        plan = self._plan()
        paths_in_plan = [str(p.get("output_path") or "") for p in plan]
        self.assertEqual(
            1, len([p for p in paths_in_plan
                    if p.endswith("frontend/index.html")]),
            "the plan must name the file once: %r" % (paths_in_plan,))

    def test_the_plan_has_no_two_pieces_of_the_same_title(self) -> None:
        """The planner refuses a plan with two pieces of one title.

        That refusal is what killed the live job's rescue: the plan was
        refused whole, so not one of the owed files was picked up.
        """
        self._piece("frontend/index.html", SubtaskState.FAILED)
        self._piece("frontend/index.html", SubtaskState.FAILED)
        self._piece("backend/src/config.ts", SubtaskState.SUPERSEDED)
        titles = [str(p.get("title") or "").strip().lower()
                  for p in self._plan()]
        self.assertEqual(len(titles), len(set(titles)),
                         "the plan must not name two pieces the same: %r"
                         % (titles,))

    def test_the_plan_still_covers_every_owed_file(self) -> None:
        """The fix is not 'plan less': the files are still covered."""
        self._piece("frontend/index.html", SubtaskState.FAILED)
        self._piece("backend/src/config.ts", SubtaskState.SUPERSEDED)
        paths_in_plan = [str(p.get("output_path") or "") for p in self._plan()]
        self.assertIn("jobs/%s/frontend/index.html" % self.job.id,
                      paths_in_plan, "the failed file must be replaced")
        self.assertIn("jobs/%s/backend/src/config.ts" % self.job.id,
                      paths_in_plan, "the owed file must be covered")

    def test_the_replacement_carries_the_reviewers_notes(self) -> None:
        """The piece that stays in the plan is the one WITH the notes.

        The replacement of a failed piece carries the reviewer's verdict
        -- that is the whole point of a replacement -- so the notes must
        not be lost when the plan is de-duplicated.
        """
        old = self._piece("frontend/index.html", SubtaskState.FAILED)
        old.last_verdict = "fail"
        old.last_notes = "the head is missing"
        self.store.save_subtask(old)
        plan = self._plan()
        item = [p for p in plan
                if str(p.get("output_path") or "").endswith(
                    "frontend/index.html")]
        self.assertEqual(1, len(item))
        brief = str((item[0].get("spec") or {}).get("brief") or "")
        self.assertIn("the head is missing", brief,
                      "the replacement must carry the reviewer's notes")


if __name__ == "__main__":
    unittest.main()
