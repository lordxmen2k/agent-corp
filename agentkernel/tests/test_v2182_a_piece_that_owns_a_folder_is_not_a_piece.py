"""A PIECE THAT OWNS A FOLDER IS NOT A PIECE (v2.2.181 to v2.2.184).

Found LIVE on the deployed build, 2026-10-27: the Neuragreet web-app job
(task ``13f6a6c9``) had six correct files on disk and could not ship.

WHAT HAPPENED

Four rules in the kernel were the reason, and each one is fixed here:

* **v2.2.181** -- the kernel's own rescue planned a replacement for the
  packaging piece, whose deliverable is the JOB FOLDER. No worker can
  write a folder: the piece failed on "file not found:
  jobs/13f6a6c9-28f1-4211-82da-9377e943441a/", and the replacement was
  the same impossible piece.
* **v2.2.182** -- that failed piece then blocked the ship gate for
  ever, so the gate logged "has FAILED subtask; skipping" every fifteen
  seconds while the deliverable sat on disk, complete and correct.
* **v2.2.183** -- the Copywriter's piece wrote README.md and handed over
  SHIP_HYGIENE.md. The QC judged the file it was handed, the piece
  PASSED, and README.md -- the file the customer reads first -- still
  said "placeholder", which the job's own deliverable_spec bans.
* **v2.2.184** -- the ship gate asked "is every file on disk?" and never
  "does the file on disk break the contract?", so the stale README was
  never caught by anything.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import agent, bus, tools  # noqa: E402
from agentkernel.task import Subtask, SubtaskState  # noqa: E402


# ------------------------------------------------------------------
# the fakes
# ------------------------------------------------------------------

class _Tasks:
    """A task store, in the shape the readers use."""

    def __init__(self, subs=None, parent_spec=None):
        self._subs = list(subs or [])
        self._parent_spec = parent_spec or {}

    def all_subtasks(self, parent_id=None):
        return list(self._subs)

    def get(self, task_id):
        return _Task(self._parent_spec)

    def get_subtask(self, sub_id):
        for s in self._subs:
            if s.id == sub_id:
                return s
        return None

    def save_subtask(self, sub):
        self._subs = [s for s in self._subs if s.id != sub.id] + [sub]


class _Task:
    def __init__(self, spec):
        self.spec = spec


class _Ctx:
    """The context the owned-files reader takes."""

    def __init__(self, company_id, tasks):
        self.company_id = company_id
        self.tasks = tasks


class _Bus:
    """A message bus with only the two new readers on it."""

    _contract_breaks_on_disk = bus.MessageBus._contract_breaks_on_disk
    _reopen_the_owner_of_a_break = bus.MessageBus._reopen_the_owner_of_a_break

    def __init__(self, store=None):
        self._task_store = store


def _sub(sub_id, path, state=SubtaskState.FAILED, notes="the reviewer said no",
         spec=None, title="a piece", role="Programmer"):
    return Subtask(
        id=sub_id,
        parent_id="t1",
        assigned_to=role,
        title=title,
        spec=spec if spec is not None else {"output_path": path},
        state=state,
        created_at=1.0,
        updated_at=1.0,
        deliverable_path=path,
        last_notes=notes,
    )


# ------------------------------------------------------------------
# v2.2.181 -- the rescue plan skips a piece that owns a folder
# ------------------------------------------------------------------

class TestTheRescueSkipsAPieceThatOwnsAFolder(unittest.TestCase):
    """A piece nobody can do is not a piece."""

    def test_a_folder_piece_gets_no_replacement(self) -> None:
        tasks = _Tasks([
            _sub("p1", "jobs/t1/app.js"),
            _sub("p2", "jobs/t1/", title="the packaging piece",
                 role="Integrator"),
        ])
        plan = agent._replacement_rescue_plan(tasks, "t1")
        paths = [item.get("output_path") for item in plan]
        self.assertIn("jobs/t1/app.js", paths,
                      "the piece that owns a FILE must be replaced")
        self.assertNotIn("jobs/t1/", paths,
                         "a piece that owns the FOLDER cannot be done by a "
                         "worker: the replacement would fail the same way")

    def test_a_piece_with_no_file_gets_no_replacement(self) -> None:
        tasks = _Tasks([
            _sub("p1", "jobs/t1/app.js"),
            _sub("p2", "", spec={}, title="the final check"),
        ])
        plan = agent._replacement_rescue_plan(tasks, "t1")
        self.assertEqual(
            1, len(plan),
            "a piece that owns no file has nothing to write: its replacement "
            "would be a piece with no path at all")

    def test_the_plan_still_speaks_for_the_files(self) -> None:
        tasks = _Tasks([_sub("p1", "jobs/t1/app.js")])
        plan = agent._replacement_rescue_plan(tasks, "t1")
        self.assertEqual(1, len(plan))
        item = plan[0]
        self.assertEqual("jobs/t1/app.js", item.get("output_path"))
        self.assertEqual("Programmer", item.get("assigned_to"))
        self.assertIn("app.js", str(item.get("spec", {}).get("brief") or ""))


# ------------------------------------------------------------------
# v2.2.182 -- a failed folder piece does not block the ship
# ------------------------------------------------------------------

class TestAFolderPieceDoesNotBlock(unittest.TestCase):
    """A piece that can never pass must never block."""

    def test_a_folder_path_is_a_folder(self) -> None:
        self.assertTrue(bus._piece_owns_a_folder(
            {"deliverable_path": "jobs/t1/", "spec": {}}))

    def test_a_file_path_is_not_a_folder(self) -> None:
        self.assertFalse(bus._piece_owns_a_folder(
            {"deliverable_path": "jobs/t1/app.js", "spec": {}}))

    def test_a_piece_with_no_path_is_not_a_folder(self) -> None:
        """A check piece owns no file; it still has to pass (v2.2.178)."""
        self.assertFalse(bus._piece_owns_a_folder(
            {"deliverable_path": "", "spec": {}}))

    def test_the_spec_speaks_when_the_piece_does_not(self) -> None:
        self.assertTrue(bus._piece_owns_a_folder({
            "deliverable_path": "",
            "spec": {"output_path": "jobs/t1/"},
        }))


# ------------------------------------------------------------------
# v2.2.183 -- the banned-phrase rule covers every file the piece owns
# ------------------------------------------------------------------

class TestTheBannedRuleCoversEveryOwnedFile(unittest.TestCase):
    """A file nobody judged is a file the customer still reads."""

    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="v2183-")
        self._job = Path(self._tmp) / "jobs" / "t1"
        self._job.mkdir(parents=True)
        (self._job / "README.md").write_text(
            "The sponsor slot is a labelled placeholder.\n", encoding="utf-8")
        (self._job / "SHIP_HYGIENE.md").write_text(
            "The package is clean.\n", encoding="utf-8")
        self._real_folder = tools._job_folder
        tools._job_folder = lambda ctx, parent_id: self._job
        self.addCleanup(self._restore)

    def _restore(self) -> None:
        tools._job_folder = self._real_folder

    def _ctx(self):
        parent_spec = {"deliverable_spec": {
            "required_files": ["README.md", "SHIP_HYGIENE.md"],
            "no_banned_phrases": ["placeholder"],
        }}
        return _Ctx("cid", _Tasks(parent_spec=parent_spec))

    def test_the_file_the_piece_owns_is_judged(self) -> None:
        ctx = self._ctx()
        sub = _sub(
            "p1", "jobs/t1/SHIP_HYGIENE.md", state=SubtaskState.IN_QC,
            spec={"output_path": "jobs/t1/README.md",
                  "brief": "Write jobs/t1/README.md and the ship note."},
        )
        failures = tools._banned_phrases_in_owned_files(
            ctx, "t1", sub, sub.spec,
            {"no_banned_phrases": ["placeholder"]},
            "jobs/t1/SHIP_HYGIENE.md")
        self.assertTrue(failures,
                        "README.md is the file this piece owns and it says "
                        "'placeholder': the piece must fail")
        self.assertTrue(any("README.md" in f for f in failures),
                        "the failure must name the file: %r" % (failures,))

    def test_a_clean_owned_file_passes(self) -> None:
        ctx = self._ctx()
        sub = _sub(
            "p1", "jobs/t1/README.md", state=SubtaskState.IN_QC,
            spec={"output_path": "jobs/t1/README.md",
                  "brief": "Write jobs/t1/README.md."},
        )
        (self._job / "README.md").write_text(
            "The sponsor slot is reserved and empty.\n", encoding="utf-8")
        failures = tools._banned_phrases_in_owned_files(
            ctx, "t1", sub, sub.spec,
            {"no_banned_phrases": ["placeholder"]},
            "jobs/t1/README.md")
        self.assertEqual([], failures)

    def test_the_rule_does_not_run_without_a_banned_list(self) -> None:
        ctx = self._ctx()
        sub = _sub("p1", "jobs/t1/SHIP_HYGIENE.md", state=SubtaskState.IN_QC,
                   spec={"output_path": "jobs/t1/README.md",
                         "brief": "Write jobs/t1/README.md."})
        failures = tools._banned_phrases_in_owned_files(
            ctx, "t1", sub, sub.spec, {}, "jobs/t1/SHIP_HYGIENE.md")
        self.assertEqual([], failures)


# ------------------------------------------------------------------
# v2.2.184 -- the ship gate checks the contract on the files on disk
# ------------------------------------------------------------------

class TestTheGateChecksTheContractOnDisk(unittest.TestCase):
    """The contract is checked on the files that EXIST."""

    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="v2184-")
        self._job = Path(self._tmp) / "jobs" / "t1"
        self._job.mkdir(parents=True)
        (self._job / "README.md").write_text(
            "The sponsor slot is a labelled placeholder.\n", encoding="utf-8")
        (self._job / "index.html").write_text("<html></html>\n",
                                              encoding="utf-8")
        self._task = {
            "id": "t1",
            "spec": {"deliverable_spec": {
                "required_files": ["index.html", "README.md"],
                "no_banned_phrases": ["placeholder"],
            }},
        }

    def test_the_broken_file_is_found(self) -> None:
        breaks = _Bus()._contract_breaks_on_disk(self._task, Path(self._tmp))
        names = [name for name, _why in breaks]
        self.assertEqual(["README.md"], names,
                         "the file that breaks the contract must be named")

    def test_a_clean_set_has_no_breaks(self) -> None:
        (self._job / "README.md").write_text(
            "The sponsor slot is reserved and empty.\n", encoding="utf-8")
        breaks = _Bus()._contract_breaks_on_disk(self._task, Path(self._tmp))
        self.assertEqual([], breaks)

    def test_a_job_with_no_contract_is_not_checked(self) -> None:
        task = {"id": "t1", "spec": {}}
        breaks = _Bus()._contract_breaks_on_disk(task, Path(self._tmp))
        self.assertEqual([], breaks)

    def test_the_owner_is_sent_back_for_revision(self) -> None:
        owner = _sub("p1", "jobs/t1/README.md", state=SubtaskState.PASSED)
        store = _Tasks([owner])
        b = _Bus(store)
        reopened = b._reopen_the_owner_of_a_break(
            "t1",
            [{"id": owner.id, "deliverable_path": owner.deliverable_path,
              "spec": owner.spec}],
            [("README.md", "it contains the banned phrase 'placeholder'")])
        self.assertEqual([owner.id], reopened,
                         "the piece that owns the broken file is the one "
                         "that owes the fix")
        self.assertEqual(SubtaskState.FAILED, store.get_subtask("p1").state,
                         "the piece must be re-opened, or nothing will "
                         "replace it")
        self.assertIn("placeholder",
                      store.get_subtask("p1").last_notes or "",
                      "the note must say what is wrong")

    def test_a_piece_in_flight_is_left_alone(self) -> None:
        """The QC path judges a piece that is still being worked on."""
        owner = _sub("p1", "jobs/t1/README.md", state=SubtaskState.RUNNING)
        store = _Tasks([owner])
        b = _Bus(store)
        reopened = b._reopen_the_owner_of_a_break(
            "t1",
            [{"id": owner.id, "deliverable_path": owner.deliverable_path,
              "spec": owner.spec}],
            [("README.md", "it contains the banned phrase 'placeholder'")])
        self.assertEqual([], reopened)
        self.assertEqual(SubtaskState.RUNNING,
                         store.get_subtask("p1").state)


if __name__ == "__main__":
    unittest.main()
