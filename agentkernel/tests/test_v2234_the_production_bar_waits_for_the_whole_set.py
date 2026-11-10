"""THE PRODUCTION BAR WAITS FOR THE WHOLE SET (v2.2.234).

THE BUG (found live, 2026-10-28, the LumiGreet job 69d124c5).

The production check (v2.2.223) ran on the set AS IT IS -- the files on
disk so far. A set is built ONE FILE AT A TIME: the worker writes its
file and hands THAT file over while the rest of the product is still
being written by the rest of the crew.

So the check said "the brief asks for a server component, and the
deliverable has no proof of it" to every worker, at every step, and the
hand-off was refused for a reason that is true of the set only while it
is incomplete.

The check speaks when the set is COMPLETE -- which is the moment the
customer is about to get it.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from agentkernel import static_check, tools  # noqa: E402
from agentkernel.task import Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

CID = "co-v2234"
BRIEF = (
    "Build an installable web app with an API server, a PostgreSQL "
    "database, a Dockerfile and docker compose, and tests.\n"
    "\n"
    "Deliverable contract:\n"
    "  files: server/app.py, db/schema.sql, Dockerfile, compose.yaml, "
    "tests/test_api.py\n"
    "  entry: server/app.py\n"
    "  package: zip\n"
)


class _Ctx:
    """The smallest context the check reads."""

    def __init__(self, store: TaskStore) -> None:
        self.tasks = store


class TestTheWholeSet(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="v2234-")
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp
        self.addCleanup(self._restore_env)
        self.company = Path(self._tmp) / "companies" / "companies" / CID
        self.company.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(self.company / "tasks.json")
        self.job = Task.new("job", spec={"text": BRIEF}, created_by="OWNER")
        self.store.save(self.job)
        self.ctx = _Ctx(self.store)

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _files(self, names) -> dict:
        return {n: "content of %s" % n for n in names}

    def test_a_part_set_is_not_the_whole_set(self) -> None:
        partial = self._files(["server/app.py"])
        self.assertFalse(
            tools._declared_set_is_complete(self.ctx, self.job.id,
                                            self.job.spec or {}, partial),
            "the set is one file out of five: it is not the product yet")

    def test_the_whole_set_is_the_whole_set(self) -> None:
        whole = self._files(["server/app.py", "db/schema.sql", "Dockerfile",
                             "compose.yaml", "tests/test_api.py"])
        self.assertTrue(
            tools._declared_set_is_complete(self.ctx, self.job.id,
                                            self.job.spec or {}, whole))

    def test_a_brief_with_no_contract_is_never_complete(self) -> None:
        """The check never invents a contract the brief did not ask for."""
        job = Task.new("other", spec={"text": "write a note."},
                       created_by="OWNER")
        self.store.save(job)
        self.assertFalse(
            tools._declared_set_is_complete(self.ctx, job.id, job.spec or {},
                                            {"note.md": "hello"}))

    def test_the_production_bar_is_silent_until_the_set_is_complete(self):
        """The GATE decides when to ask; the check has an opinion when asked.

        A set of static files for a product the brief says has a server
        IS a picture of the product, not the product -- and the gate says
        so, as soon as the set is whole.
        """
        partial = self._files(["server/app.py"])
        whole_static = self._files(["server/app.py", "db/schema.sql",
                                    "Dockerfile", "compose.yaml",
                                    "tests/test_api.py"])
        spec = self.job.spec or {}
        self.assertFalse(
            tools._declared_set_is_complete(self.ctx, self.job.id, spec,
                                            partial),
            "the gate does not ask about a set that is still being built")
        self.assertTrue(
            tools._declared_set_is_complete(self.ctx, self.job.id, spec,
                                            whole_static),
            "the gate asks about the whole set")
        findings = static_check.production_findings(whole_static, BRIEF)
        self.assertTrue(
            findings,
            "the set is whole and it has no server in it: the check has to "
            "say so")


if __name__ == "__main__":
    unittest.main()
