"""A PATH THAT CLIMBS OUT OF THE COMPANY IS NOT A PATH THIS JOB MAY READ.

v2.2.137. Found by reading the kernel's own containment rule and then
checking it against the disk.

The rule (v2.2.90) says: *a READ is contained by the COMPANY*. An
ABSOLUTE path outside the company is refused -- and it is. But a
RELATIVE path was passed through unchanged, and ``base / rel`` does not
stop at ``base``: ``..`` walks straight out of it.

Proven on disk, not argued::

    read_file("../../OUTSIDE/secret.txt")
      -> {'path': '.../companies/co-x/../../OUTSIDE/secret.txt',
          'content': 'THE API KEY'}

In the deployed product the company folder is
``/data/companies/companies/<cid>`` and the API keys are at
``/etc/agent-corp/secrets.env``, so four ``..`` is all it takes for a
worker to read the secrets file. The same hole was open on the WRITE
side: a worker could plant a file outside its own company.

So a relative path that climbs out of the company is now REFUSED, by
name, on both the read and the write side -- and the refusal says the
file was NOT read and NOT written, and names the one place a file may
go.

These tests fail on the old code: the path went through untouched.
"""
from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path

from agentkernel import paths, tools


CID = "co-v2137"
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


class TestPathsCannotClimbOut(unittest.TestCase):
    def setUp(self) -> None:
        self._old = os.environ.get("AGENT_CORP_DATA")
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.company = self.root / "companies" / CID
        (self.company / "workspace" / "jobs" / TASK).mkdir(parents=True)
        (self.company / "company.json").write_text(
            '{"name": "Test Co"}', encoding="utf-8")
        self.outside = self.root / "OUTSIDE"
        self.outside.mkdir()
        (self.outside / "secret.txt").write_text("THE API KEY", encoding="utf-8")

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self.tmp.cleanup()

    # ---- the normalizers ---------------------------------------------------

    def test_a_read_path_that_climbs_out_is_refused(self) -> None:
        rel, err = paths.normalize_read_path(CID, TASK, "../../OUTSIDE/secret.txt")
        self.assertEqual(rel, "", "the path must not be handed on")
        self.assertTrue(err, "the refusal must say why")
        self.assertIn("climbs out", err)
        self.assertIn("Nothing was read", err)

    def test_a_write_path_that_climbs_out_is_refused(self) -> None:
        rel, err = paths.normalize_write_path(CID, TASK, "../../OUTSIDE/evil.txt")
        self.assertEqual(rel, "", "the path must not be handed on")
        self.assertTrue(err)
        self.assertIn("climbs out", err)
        self.assertIn("Nothing was read", err)

    def test_a_jobs_path_that_climbs_out_is_refused(self) -> None:
        rel, err = paths.normalize_write_path(
            CID, TASK, "jobs/../../../../OUTSIDE/evil.txt")
        self.assertEqual(rel, "")
        self.assertTrue(err)

    def test_a_workspace_path_that_climbs_out_is_refused(self) -> None:
        rel, err = paths.normalize_write_path(
            CID, TASK, "workspace/../../OUTSIDE/evil.txt")
        self.assertEqual(rel, "")
        self.assertTrue(err)

    def test_an_ordinary_path_is_still_allowed(self) -> None:
        """The fix must not break the normal case."""
        rel, err = paths.normalize_write_path(CID, TASK, "jobs/%s/index.html" % TASK)
        self.assertEqual(err, "")
        self.assertEqual(rel, "jobs/%s/index.html" % TASK)
        rel2, err2 = paths.normalize_read_path(CID, TASK, "jobs/%s/index.html" % TASK)
        self.assertEqual(err2, "")
        self.assertEqual(rel2, "jobs/%s/index.html" % TASK)

    def test_a_dot_inside_the_company_is_still_allowed(self) -> None:
        """``..`` that stays INSIDE the company is not an escape."""
        rel, err = paths.normalize_read_path(CID, TASK, "jobs/../jobs/%s/x.md" % TASK)
        self.assertEqual(err, "", "a path that stays inside is fine")
        self.assertEqual(rel, "jobs/../jobs/%s/x.md" % TASK)

    # ---- the tools, on disk ------------------------------------------------

    def test_read_file_cannot_read_outside_the_company(self) -> None:
        async def go():
            ctx = _Ctx()
            return await tools._read_file.fn(
                {"path": "../../OUTSIDE/secret.txt"}, ctx)
        res = asyncio.run(go())
        self.assertNotIn("content", res,
                         "a file outside the company must not be read")
        self.assertIn("error", res)

    def test_write_file_cannot_write_outside_the_company(self) -> None:
        async def go():
            ctx = _Ctx()
            return await tools._write_file.fn(
                {"path": "../../OUTSIDE/escaped.txt",
                 "content": "PLANTED"}, ctx)
        res = asyncio.run(go())
        self.assertFalse(
            (self.outside / "escaped.txt").exists(),
            "a file must not land outside the company")
        self.assertIn("error", res)

    def test_the_containment_base_is_the_company_the_worker_is_in(self) -> None:
        """The check must measure against THIS company, not a guess."""
        root = paths.resolve_company_root(CID)
        self.assertEqual(root, self.company)
        self.assertFalse(paths._climbs_out(root, "jobs/%s/x.md" % TASK))
        self.assertTrue(paths._climbs_out(root, "../../OUTSIDE/x.md"))
        self.assertTrue(paths._climbs_out(root, "jobs/../../../../x.md"))


if __name__ == "__main__":
    unittest.main()
