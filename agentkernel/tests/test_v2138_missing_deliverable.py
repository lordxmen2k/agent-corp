"""A DELIVERABLE THAT HAS NOT BEEN WRITTEN YET MUST BE WRITTEN, NOT READ.

v2.2.138. Found live, on the deployed product, during the final eval
spread on the v2.2.137 build.

The measurement, taken since that build went up:

    read_file calls: 11   (hit 4, missed 7 = 64% missed)
    'stuck-on-errors' waits: 1
    the paths asked for MORE THAN ONCE:
        4 x  jobs/cee389fa-.../kestrel-scope-proposal.md
    model calls spent re-asking for a path that is not there: 3

The pattern is ordinary model behaviour: a worker that was told to
PRODUCE a file checks whether the file is there first. It is not there
-- because the work has not been done yet. And the kernel's answer,
"file not found", does not say that: it reads like "that file is
somewhere else", so the model asks again. Four times. Then the
kernel's own stuck-on-errors guard ends the turn.

So a miss inside the worker's OWN job folder now answers the question
the model is really asking -- "is my work already done?" -- with the
action that is actually needed:

* ``not_written_yet: true``, and a note that says WRITE it, with the
  exact ``write_file`` call to make;
* and on a REPEAT miss, the note escalates: you have asked for this N
  times, stop reading it and write it.

A miss OUTSIDE the job folder keeps the v2.2.137 answer (what is
really there, and where the workspace root is), and a repeated miss
there escalates too -- the same answer four times is not an answer.

These tests fail on the old code: the miss carried one generic note,
with nothing that said "you have not written it yet".
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path

from agentkernel import tools


CID = "co-v2138"
TASK = "t1"


class _Bus:
    def __init__(self) -> None:
        self.crutch_counters: dict[str, int] = {}


class _Ctx:
    def __init__(self) -> None:
        self.company_id = CID
        self.role = "Writer"
        self.current_task_id = TASK
        self.bus = _Bus()
        self.turn_written_paths: set[str] = set()
        self.turn_draft_attempts: dict = {}
        self.turn_draft_rejected: dict = {}


class TestMissingDeliverableIsWrittenNotRead(unittest.TestCase):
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

    def _read(self, path: str, ctx: _Ctx | None = None):
        async def go():
            return await tools._read_file.fn({"path": path},
                                             ctx or _Ctx())
        return asyncio.run(go())

    # ---- the worker's OWN deliverable --------------------------------------

    def test_the_miss_says_it_has_not_been_written_yet(self) -> None:
        res = self._read("jobs/%s/kestrel-scope-proposal.md" % TASK)
        self.assertTrue(res.get("not_written_yet"),
                        "the miss must say the work has not been done: %r"
                        % (res,))
        self.assertIn("have not written it", res["error"])
        self.assertIn("write_file", res["note"])
        self.assertIn("jobs/%s/kestrel-scope-proposal.md" % TASK, res["note"])

    def test_the_miss_does_not_send_the_model_elsewhere(self) -> None:
        """The whole point: it must NOT say "read one of these instead"."""
        res = self._read("jobs/%s/kestrel-scope-proposal.md" % TASK)
        self.assertNotIn("read one of the entries", res["note"])
        self.assertNotIn("instead of guessing another path", res["note"])

    def test_a_repeat_miss_escalates(self) -> None:
        ctx = _Ctx()
        first = self._read("jobs/%s/x.md" % TASK, ctx)
        second = self._read("jobs/%s/x.md" % TASK, ctx)
        self.assertTrue(first.get("not_written_yet"))
        self.assertTrue(second.get("not_written_yet"))
        self.assertIn("2 times", second["note"])
        self.assertIn("Stop reading it", second["note"])

    def test_a_deliverable_that_exists_reads_normally(self) -> None:
        target = self.company / "workspace" / "jobs" / TASK / "done.md"
        target.write_text("THE CONTENT", encoding="utf-8")
        res = self._read("jobs/%s/done.md" % TASK)
        self.assertNotIn("error", res)
        self.assertEqual(res.get("content"), "THE CONTENT")
        self.assertFalse(res.get("not_written_yet"))

    # ---- a miss OUTSIDE the job folder ------------------------------------

    def test_a_miss_outside_the_job_folder_keeps_the_honest_answer(self) -> None:
        res = self._read("state.json")
        self.assertIn("error", res)
        self.assertFalse(res.get("not_written_yet"),
                         "state.json is not the worker's deliverable")
        self.assertIn("available", res)
        self.assertIn("looked_in", res)
        self.assertIn("workspace root", res["note"])

    def test_a_repeated_miss_outside_the_job_folder_escalates(self) -> None:
        ctx = _Ctx()
        self._read("state.json", ctx)
        second = self._read("state.json", ctx)
        self.assertIn("2 times", second["note"])
        self.assertIn("Do not ask for it again", second["note"])

    # ---- the source -------------------------------------------------------

    def test_the_read_counts_the_miss(self) -> None:
        """The count is what makes the escalation possible."""
        ctx = _Ctx()
        self._read("jobs/%s/x.md" % TASK, ctx)
        self.assertEqual(ctx._read_counts.get(("Writer", "jobs/%s/x.md" % TASK)),
                         1)


if __name__ == "__main__":
    unittest.main()
