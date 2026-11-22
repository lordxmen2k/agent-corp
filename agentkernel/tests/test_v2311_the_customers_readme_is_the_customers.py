"""v2.2.311: THE KERNEL DOES NOT OVERWRITE THE CUSTOMER'S README.

The kernel writes a README when a job ships, so the archive carries a
guide to what is in it. That is right for a job that has no README of
its own.

It is NOT right for a job whose own brief DECLARES a README: that file
is the deliverable's own -- a project's README, with the project's
setup in it -- and the kernel must not replace it with a package
inventory.

Live proof -- the customer's LumiGreet job (44c4247c), measured on the
deployed v2.2.308 build, 2026-11-21. The brief declares **28** files,
and "README.md" is one of them. The worker wrote a 36,825-byte
LumiGreet README:

    # LumiGreet

    **A private, invite-only social web app for small trusted circles.**
    ...

and the delivery step was one command away from overwriting it with:

    # LumiGreet: build the working web app

    This file was written by the kernel when the job shipped. ...

The customer asked for a web app. They got a web app with the wrong
README.

THE OLD CASES STILL HOLD: a job that declares no README still gets the
kernel's guide, and a job that declares one keeps the customer's file
byte for byte.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import readme as readme_mod  # noqa: E402
from agentkernel.task_store import Task, TaskStore  # noqa: E402

#: What the worker wrote. The customer's own README.
CUSTOMER_README = (
    "# LumiGreet\n\n"
    "**A private, invite-only social web app for small trusted circles.**\n\n"
    "LumiGreet is a server-hosted web application.\n"
)

#: What the kernel writes when the job has no README of its own.
KERNEL_MARKER = "This file was written by the kernel when the job shipped."


class _Ctx:
    """The slice of the context ``write_job_readme`` reads."""

    def __init__(self, company_id: str, tasks: TaskStore) -> None:
        self.company_id = company_id
        self.tasks = tasks


class TestTheCustomersReadmeIsTheCustomers(unittest.TestCase):
    """v2.2.311."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        # The data root is read AT CALL TIME, so a test can point it at a
        # temporary directory and the resolver follows it.
        self._saved = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self.tmp.name
        self.addCleanup(self._restore_data_root)
        self.cid = "c1"
        self.tid = "t1"
        self.folder = (Path(self.tmp.name) / "companies" / self.cid
                       / "workspace" / "jobs" / self.tid)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(Path(self.tmp.name) / "tasks.json")
        self.ctx = _Ctx(self.cid, self.store)

    def _restore_data_root(self) -> None:
        if self._saved is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._saved

    def _job(self, declared: list[str]) -> Task:
        task = Task.new(
            "LumiGreet: build the working web app",
            spec={"text": "build it",
                  "deliverable_spec": {"required_files": list(declared),
                                       "entry": "compose.yaml"}},
            created_by="OWNER")
        task.id = self.tid
        self.store.save(task)
        return task

    def _readme_path(self) -> Path:
        return self.folder / readme_mod.README_NAME

    # ---- the fix

    def test_a_declared_readme_is_not_overwritten(self) -> None:
        """The customer's README is the deliverable's own README."""
        self._job(["README.md", "compose.yaml", "package.json"])
        self._readme_path().write_text(CUSTOMER_README, encoding="utf-8")
        readme_mod.write_job_readme(self.ctx, self.tid)
        got = self._readme_path().read_text(encoding="utf-8")
        self.assertEqual(
            got, CUSTOMER_README,
            "the kernel overwrote the customer's own README:\n%s" % got[:400],
        )

    def test_the_old_case_still_works(self) -> None:
        """A job that declares NO README still gets the kernel's guide.

        That is v2.2.167's promise, and it is the case the guide was
        written for.
        """
        self._job(["compose.yaml", "package.json"])
        (self.folder / "compose.yaml").write_text("services: {}\n",
                                                   encoding="utf-8")
        path = readme_mod.write_job_readme(self.ctx, self.tid)
        self.assertTrue(path, "the kernel wrote no README at all")
        got = self._readme_path().read_text(encoding="utf-8")
        self.assertIn(
            KERNEL_MARKER, got,
            "the kernel's own guide was not written:\n%s" % got[:400],
        )

    def test_a_declared_readme_that_is_not_there_yet_is_still_written(self) -> None:
        """The contract decides, not the disk.

        A job that declares a README but has not written it yet gets the
        kernel's guide: there is nothing of the customer's to protect,
        and the archive must not ship without a README.
        """
        self._job(["README.md", "compose.yaml"])
        path = readme_mod.write_job_readme(self.ctx, self.tid)
        self.assertTrue(path, "the kernel wrote no README at all")
        got = self._readme_path().read_text(encoding="utf-8")
        self.assertIn(
            KERNEL_MARKER, got,
            "the archive would ship with no README at all:\n%s" % got[:400],
        )


if __name__ == "__main__":
    unittest.main()
