"""ONLY THE OWNER OF A FILE MAY BE TOLD TO WRITE IT.

v2.2.140. A scoping correction to v2.2.138.

v2.2.138 taught the kernel to say "you have not written it yet -- WRITE
it" when a worker reads the deliverable it was told to write. That
answer was correct for a worker, and WRONG for the reviewer.

The reviewer (QC) reads the file it is judging. It does not own that
file. Telling it "you have not written it yet, write it" is an
invitation to write the very work it is supposed to judge -- and a
self-review is not a review.

So the answer is ROLE-SCOPED: only a role that owns a deliverable may
be told to write it. Everyone else gets the honest v2.2.137 answer
(what is really there, and where the workspace root is).

And the list of roles that own a deliverable now lives in ONE place --
``tools.DELIVERABLE_OWNING_ROLES`` -- because the reader needs it and
the hand-over needs it, and two copies of that list is how the data
root went wrong in the first place.

These tests fail on the old code: every role was told to write.
"""
from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path

from agentkernel import tools


CID = "co-v2140"
TASK = "t1"


class _Bus:
    def __init__(self) -> None:
        self.crutch_counters: dict[str, int] = {}


class _Ctx:
    def __init__(self, role: str = "Writer") -> None:
        self.company_id = CID
        self.role = role
        self.current_task_id = TASK
        self.bus = _Bus()
        self.turn_written_paths: set[str] = set()
        self.turn_draft_attempts: dict = {}
        self.turn_draft_rejected: dict = {}


class TestOnlyTheOwnerIsToldToWrite(unittest.TestCase):
    def setUp(self) -> None:
        self._old = os.environ.get("AGENT_CORP_DATA")
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.company = self.root / "companies" / CID
        (self.company / "workspace" / "jobs" / TASK).mkdir(parents=True)
        (self.company / "company.json").write_text(
            '{"name": "Test Co"}', encoding="utf-8")

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self.tmp.cleanup()

    def _read(self, path: str, role: str = "Writer"):
        async def go():
            return await tools._read_file.fn({"path": path}, _Ctx(role))
        return asyncio.run(go())

    # ---- the owner -------------------------------------------------------

    def test_the_worker_that_owns_the_file_is_told_to_write_it(self) -> None:
        res = self._read("jobs/%s/x.md" % TASK, role="Writer")
        self.assertTrue(res.get("not_written_yet"))
        self.assertIn("write_file", res["note"])

    # ---- the roles that do NOT own it -------------------------------------

    def test_the_reviewer_is_not_told_to_write_the_file_it_judges(self) -> None:
        res = self._read("jobs/%s/x.md" % TASK, role="QC")
        self.assertFalse(
            res.get("not_written_yet"),
            "the QC does not own the deliverable it judges: it must never "
            "be told to write it, or the judgement becomes a self-review")
        self.assertNotIn("write_file", res["note"])
        self.assertIn("available", res)

    def test_the_ceo_is_not_told_to_write(self) -> None:
        res = self._read("jobs/%s/x.md" % TASK, role="CEO")
        self.assertFalse(res.get("not_written_yet"))
        self.assertNotIn("write_file", res["note"])

    def test_every_non_owner_gets_the_same_honest_answer(self) -> None:
        for role in ("QC", "CEO", "CFO", "COO", "Sales"):
            with self.subTest(role=role):
                res = self._read("jobs/%s/x.md" % TASK, role=role)
                self.assertFalse(res.get("not_written_yet"))
                self.assertIn("looked_in", res)
                self.assertIn("available", res)

    # ---- the list is in ONE place ----------------------------------------

    def test_the_roles_that_own_a_deliverable_are_one_list(self) -> None:
        from agentkernel import agent as agent_mod

        self.assertIs(agent_mod.Agent._DELIVERABLE_ROLES,
                      tools.DELIVERABLE_OWNING_ROLES,
                      "the hand-over and the reader must agree on who owns "
                      "a file: two copies of that list is how the data root "
                      "went wrong")
        self.assertIn("Writer", tools.DELIVERABLE_OWNING_ROLES)
        self.assertNotIn("QC", tools.DELIVERABLE_OWNING_ROLES)


if __name__ == "__main__":
    unittest.main()
