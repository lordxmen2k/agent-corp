"""THE BRIEF MUST NOT SAY WHAT IS NOT TRUE (v2.2.238, v2.2.239).

Two live defects on the customer's Neuragreet web-app job (13f6a6c9),
both measured on the deployed build.

v2.2.238 -- THE TAKEOVER CRASHED ON THE WAY IN

The force-progress takeover reads the job's spec to find the brief it has
to plan against. The old line read ``t.spec`` in its ELSE branch, so a
``t`` of None -- a job the store does not have -- raised AttributeError
and killed the very turn that exists to take the job over. The takeover
is the last thing standing between a stuck job and a customer waiting
for it, and it crashed on the way in::

    agent Copywriter loop error ... AttributeError: 'NoneType' object
    has no attribute 'spec'

v2.2.239 -- THE BRIEF LIED ABOUT THE FILE ON DISK

The brief ended with "The file on disk is the version that was rejected"
-- unconditionally. When the file has been rewritten since the reviewer
wrote the notes, that sentence is a lie: all four defects the reviewer
named were ALREADY FIXED in the file on disk. A worker that believes the
sentence cannot write a version that is already there, so it wrote
nothing.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import agent as _agent  # noqa: E402
from agentkernel import paths  # noqa: E402
from agentkernel.task import Subtask, SubtaskState  # noqa: E402

TASK = "task0000000239"

try:  # the old tree has no helper, and the tests must fail on the ASSERT
    _task_spec_dict = _agent._task_spec_dict
except AttributeError:  # pragma: no cover - the old tree
    _task_spec_dict = None

try:
    _replacement_rescue_plan = _agent._replacement_rescue_plan
except AttributeError:  # pragma: no cover - the old tree
    _replacement_rescue_plan = None


class _Store:
    def __init__(self, subs):
        self._subs = list(subs)

    def all_subtasks(self, parent_id=None):
        return list(self._subs)

    def get(self, task_id):
        return None


class _Job:
    def __init__(self, spec):
        self.spec = spec
        self.title = "the job"


def _piece(pid: str, notes: str = "", qc_feedback: str = "",
           revision_of: str = "", verdict: str = "",
           file_name: str = "app.js", created_at: float = 0.0,
           judged: str = "") -> Subtask:
    spec = {"output_path": "jobs/%s/%s" % (TASK, file_name)}
    if qc_feedback:
        spec["qc_feedback"] = qc_feedback
    if revision_of:
        spec["revision_of"] = revision_of
    now = created_at or time.time()
    sub = Subtask(id=pid, parent_id=TASK, title=file_name,
                  assigned_to="Programmer", state=SubtaskState.FAILED,
                  created_at=now, updated_at=now, spec=spec)
    sub.last_notes = notes
    sub.last_verdict = verdict
    sub.qc_file_hash = judged
    return sub


class TestTheTakeoverDoesNotCrash(unittest.TestCase):
    """v2.2.238."""

    def test_the_helper_is_there(self):
        self.assertIsNotNone(_task_spec_dict,
                             "the takeover must read the job's spec without "
                             "crashing")

    def test_a_job_that_is_not_in_the_store(self):
        self.assertEqual({"brief": ""}, _task_spec_dict(None))

    def test_a_job_with_a_dict_spec(self):
        self.assertEqual({"brief": "the brief"},
                         _task_spec_dict(_Job({"brief": "the brief"})))

    def test_a_job_with_a_text_spec(self):
        self.assertEqual({"brief": "the brief"},
                         _task_spec_dict(_Job("the brief")))


class TestTheBriefTellsTheTruth(unittest.TestCase):
    """v2.2.239."""

    def setUp(self) -> None:
        import os
        import tempfile

        self._tmp = tempfile.TemporaryDirectory()
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp.name
        # The file ON DISK, with bytes that are NOT the ones the reviewer
        # judged. That is the whole point: the file has moved on.
        folder = (Path(self._tmp.name) / "companies" / "company-1"
                  / "workspace" / "jobs" / TASK)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "app.js").write_text("the rewritten file\n", encoding="utf-8")

    def tearDown(self) -> None:
        import os

        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env
        self._tmp.cleanup()

    def _plan(self) -> list:
        self.assertIsNotNone(_replacement_rescue_plan,
                             "the replacement plan must exist")
        old = _piece("piece-old", notes="the reviewer rejected this file",
                     verdict="fail", created_at=1000.0, judged="hash-of-the-old")
        new = _piece("piece-new", notes="the reviewer's last word",
                     verdict="fail", created_at=2000.0, judged="hash-of-the-old")
        rev = _piece("piece-rev", qc_feedback="the reviewer rejected this file",
                     revision_of="piece-old", created_at=3000.0)
        store = _Store([old, new, rev])
        return _replacement_rescue_plan(store, TASK, "company-1")

    def test_the_plan_exists(self):
        self.assertTrue(self._plan())

    def test_the_brief_says_the_file_has_moved_on(self):
        items = self._plan()
        briefs = " ".join(
            str((i.get("spec") or {}).get("brief") or "") for i in items)
        self.assertIn("has been rewritten since the reviewer wrote", briefs,
                      "the file on disk is not the version the reviewer "
                      "judged, so the brief must say so")

    def test_the_brief_does_not_claim_the_file_is_the_rejected_one(self):
        items = self._plan()
        briefs = " ".join(
            str((i.get("spec") or {}).get("brief") or "") for i in items)
        self.assertNotIn("The file on disk is the version that was rejected.",
                         briefs,
                         "that sentence is a lie once the file has moved on")

    def test_the_notes_are_still_in_the_brief(self):
        items = self._plan()
        briefs = " ".join(
            str((i.get("spec") or {}).get("brief") or "") for i in items)
        self.assertIn("the reviewer's last word", briefs,
                      "the brief must still carry the reviewer's notes")


if __name__ == "__main__":
    unittest.main()
