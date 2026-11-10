"""A RESUME PLANS THE WORK THE JOB STILL OWES (v2.2.188).

Found LIVE on the deployed build, 2026-10-27: the Neuragreet web-app job
(task ``13f6a6c9``) had six correct files on disk and could not ship.

WHAT HAPPENED

The resume (v2.2.180) replaces the FAILED pieces. But a job that owes
work can have NO failed piece:

* a piece the reviewer REJECTED and whose file on disk is still the
  rejected bytes is still OWED (v2.2.179 answers that question), and the
  plan reconciler may have SUPERSEDED it;
* a piece that PASSED and whose file breaks the deliverable contract is
  also owed (v2.2.184 answers that question), and a passed piece is not
  failed.

So the resume found nothing to replace, planned nothing, and the job
stayed dead with the work still owed: index.html, app.js and README.md
were all still the versions the reviewer rejected.

The resume now takes the job's debts back. ONE piece per file, because
the live job had three pieces pointing at index.html and two at app.js,
and a plan that replaced all of them would pay for the same fix twice.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import bus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState  # noqa: E402


CID = "cid000000001"


class _Task:
    def __init__(self, spec):
        self.spec = spec


class _Store:
    def __init__(self, subs, parent_spec):
        self._subs = list(subs)
        self._parent_spec = parent_spec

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


class _Ctx:
    def __init__(self, company_id, tasks):
        self.company_id = company_id
        self.tasks = tasks


class _Bus:
    _contract_breaks_on_disk = bus.MessageBus._contract_breaks_on_disk
    _revive_the_pieces_the_job_still_owes = (
        bus.MessageBus._revive_the_pieces_the_job_still_owes)

    def __init__(self, store=None):
        self._task_store = store


class TestTheResumeTakesTheDebtsBack(unittest.TestCase):
    """A job that owes work gets its work planned again."""

    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="v2188-")
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp
        self.addCleanup(self._restore_env)
        self._job = (Path(self._tmp) / "companies" / CID / "workspace"
                     / "jobs" / "t1")
        self._job.mkdir(parents=True)
        self._parent_spec = {"deliverable_spec": {
            "required_files": ["index.html", "app.js", "README.md"],
            "no_banned_phrases": ["placeholder"],
        }}

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _write(self, name, text):
        path = self._job / name
        path.write_text(text, encoding="utf-8")
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def _sub(self, sub_id, path, state, notes="", verdict="", qc_hash="",
             title="a piece", spec=None, created=1.0):
        return Subtask(
            id=sub_id,
            parent_id="t1",
            assigned_to="Programmer",
            title=title,
            spec=spec if spec is not None else {"output_path": path},
            state=state,
            created_at=created,
            updated_at=created,
            deliverable_path=path,
            last_notes=notes,
            last_verdict=verdict,
            qc_file_hash=qc_hash,
        )

    def _revive(self, subs):
        store = _Store(subs, self._parent_spec)
        ctx = _Ctx(CID, store)
        count = _Bus(store)._revive_the_pieces_the_job_still_owes(
            ctx, "t1", store)
        return count, store

    def test_a_rejected_file_that_is_unchanged_is_taken_back(self) -> None:
        digest = self._write("index.html", "<html>old</html>")
        sub = self._sub("p1", "jobs/t1/index.html",
                        SubtaskState.SUPERSEDED,
                        notes="FAIL - the manifest is not linked",
                        verdict="fail", qc_hash=digest)
        count, store = self._revive([sub])
        self.assertEqual(1, count)
        self.assertEqual(SubtaskState.FAILED,
                         store.get_subtask("p1").state)
        self.assertIn("manifest is not linked",
                      store.get_subtask("p1").last_notes or "",
                      "the reviewer's notes must travel with the piece")

    def test_a_rejected_file_that_changed_is_left_alone(self) -> None:
        self._write("index.html", "<html>new</html>")
        sub = self._sub("p1", "jobs/t1/index.html",
                        SubtaskState.SUPERSEDED, notes="FAIL - old",
                        verdict="fail", qc_hash="0" * 64)
        count, store = self._revive([sub])
        self.assertEqual(0, count)
        self.assertEqual(SubtaskState.SUPERSEDED,
                         store.get_subtask("p1").state)

    def test_a_passed_file_that_breaks_the_contract_is_taken_back(self) -> None:
        self._write("README.md", "The sponsor slot is a placeholder.\n")
        sub = self._sub("p1", "jobs/t1/README.md", SubtaskState.PASSED,
                        notes="the README reads well")
        count, store = self._revive([sub])
        self.assertEqual(1, count)
        self.assertEqual(SubtaskState.FAILED,
                         store.get_subtask("p1").state)
        self.assertIn("placeholder",
                      store.get_subtask("p1").last_notes or "",
                      "the note must say what is wrong")

    def test_a_passed_file_that_is_clean_is_left_alone(self) -> None:
        self._write("README.md", "The sponsor slot is reserved and empty.\n")
        sub = self._sub("p1", "jobs/t1/README.md", SubtaskState.PASSED,
                        notes="the README reads well")
        count, store = self._revive([sub])
        self.assertEqual(0, count)
        self.assertEqual(SubtaskState.PASSED,
                         store.get_subtask("p1").state)

    def test_one_piece_per_file(self) -> None:
        """Three pieces on one file means one fix, not three."""
        digest = self._write("index.html", "<html>old</html>")
        subs = [
            self._sub("p1", "jobs/t1/index.html", SubtaskState.SUPERSEDED,
                      notes="FAIL - one", verdict="fail", qc_hash=digest,
                      title="index.html + app.js", created=1.0),
            self._sub("p2", "jobs/t1/index.html", SubtaskState.SUPERSEDED,
                      notes="FAIL - two", verdict="fail", qc_hash=digest,
                      title="manifest + sw.js", created=2.0),
            self._sub("p3", "jobs/t1/index.html", SubtaskState.SUPERSEDED,
                      notes="", verdict="fail", qc_hash=digest,
                      title="the page", created=3.0),
        ]
        count, store = self._revive(subs)
        self.assertEqual(1, count,
                         "one file owes one replacement, not three")
        revived = [s for s in store.all_subtasks()
                   if s.state == SubtaskState.FAILED]
        self.assertEqual(1, len(revived))
        self.assertEqual("p1", revived[0].id,
                         "the piece that carries the reviewer's notes is "
                         "the one that comes back")

    def test_a_piece_that_owns_a_folder_is_left_alone(self) -> None:
        """A folder is not a file and nothing can be owed on it."""
        sub = self._sub("p1", "jobs/t1/", SubtaskState.SUPERSEDED,
                        notes="the packaging piece failed",
                        verdict="fail", qc_hash="x" * 64,
                        title="the packaging piece")
        count, store = self._revive([sub])
        self.assertEqual(0, count)
        self.assertEqual(SubtaskState.SUPERSEDED,
                         store.get_subtask("p1").state)


if __name__ == "__main__":
    unittest.main()
