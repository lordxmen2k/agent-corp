"""A FILE THE DELIVERABLE POINTS AT IS A FILE THE JOB OWES (v2.2.320).

Found LIVE on the customer's own job, measured on the deployed v2.2.319
build, 2026-11-22: the LumiGreet job
``44c4247c-b201-4c5f-aa68-6a773cb85135`` (Software Developer Corp
``b0882d0f5ac3``).

WHAT HAPPENED
-------------

The customer's brief names THIRTY files and one of them is
``playwright.config.ts``. The Programmer wrote it, and line 216 of the file
says this, verbatim::

    return 'npx vite --config frontend/vite.config.ts';

So the deliverable POINTS AT ``frontend/vite.config.ts`` -- the Playwright
web server is told to read it -- and the package does not hold it. The QC
found it and failed the job on exactly that::

    FAIL -- 2 must-fix defects in the delivered file set for job 44c4247c.
    (1) frontend/vite.config.ts DOES NOT EXIST on disk ... Fix: write
    jobs/44c4247c-.../frontend/vite.config.ts with root:'frontend', ...

AND THE JOB COULD NOT FIX IT
----------------------------

The contract is what the kernel enforces, and it was closed over the
customer's words and the manifest's assets (v2.2.318). So:

  * the WRITE GATE (``tools._declared_set``) did not allow the path, so
    every attempt to write it was REFUSED as "not one of this deliverable's
    files";
  * the OWED reader did not know about it, so NO PIECE was planned for it;
  * the QC could not pass a job whose own test config names a file that is
    not there, and the job could not ship.

THE RULE
--------

A file the deliverable POINTS AT is a file the job owes. The pointer is a
TOOL'S CONFIG FLAG (``--config <path>``), read out of the deliverable's own
bytes.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from agentkernel import paths  # noqa: E402
from agentkernel import tools  # noqa: E402
from agentkernel.agent import _replacement_rescue_plan  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

#: The config file the Programmer wrote, with the pointer in it, verbatim
#: in shape: the Playwright web server command.
PLAYWRIGHT = """/**
 * Playwright configuration for the LumiGreet end-to-end suite.
 */

const WEB_SERVER = () => {
  if (process.env.E2E_WEB_SERVER !== '1') {
    return undefined;
  }
  return 'npx vite --config frontend/vite.config.ts';
};

export default defineConfig({ webServer: { command: WEB_SERVER() } });
"""

#: The file the pointer names.
POINTER = "frontend/vite.config.ts"

#: The contract: the customer's own words.
CONTRACT = [
    "playwright.config.ts",
    "frontend/public/manifest.webmanifest",
    "compose.yaml",
]


class _Ctx:
    """The context the write gate reads."""

    def __init__(self, company_id: str, store: TaskStore, task_id: str,
                 subtask_id: str) -> None:
        self.company_id = company_id
        self.tasks = store
        self.current_task_id = task_id
        self.current_subtask_id = subtask_id


class _Harness(unittest.TestCase):
    """One job, with a config file in it that points at another file."""

    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="v2320-")
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp
        self.addCleanup(self._restore_env)
        self.cid = "co-v2320"
        self.company = Path(self._tmp) / "companies" / "companies" / self.cid
        self.company.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(self.company / "tasks.json")
        self.job = Task.new(
            "job",
            spec={"deliverable_spec": {
                "required_files": list(CONTRACT),
                "entry": "compose.yaml",
                "package_format": "zip",
            }},
            created_by="OWNER")
        self.store.save(self.job)
        self.folder = paths.job_dir(self.cid, self.job.id)
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "frontend" / "public").mkdir(parents=True,
                                                     exist_ok=True)
        (self.folder / "playwright.config.ts").write_text(
            PLAYWRIGHT, encoding="utf-8")
        (self.folder / "frontend" / "public"
         / "manifest.webmanifest").write_text(
            json.dumps({"name": "LumiGreet", "icons": []}, indent=2),
            encoding="utf-8")
        (self.folder / "compose.yaml").write_text("services: {}\n",
                                                  encoding="utf-8")

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _piece(self, name: str, state: SubtaskState,
               role: str = "Programmer") -> Subtask:
        piece = Subtask.new(
            parent_id=self.job.id, assigned_to=role,
            title="write %s" % name,
            spec={"output_path": "jobs/%s/%s" % (self.job.id, name)})
        piece.state = state
        self.store.save_subtask(piece)
        return piece


class TestThePointerReader(_Harness):
    """THE READER: what the deliverable points at."""

    def test_the_reader_exists(self) -> None:
        self.assertTrue(hasattr(paths, "config_owed_files"),
                        "the kernel needs ONE reader of the config files a "
                        "job's own files point at")

    def test_the_reader_returns_the_pointed_at_file(self) -> None:
        reader = getattr(paths, "config_owed_files", None)
        self.assertIsNotNone(reader,
                             "the kernel needs ONE reader of the config "
                             "files a job's own files point at")
        got = reader(self.cid, self.job.id, list(CONTRACT))
        self.assertIn(POINTER, got,
                      "the deliverable points at %s: the job owes it" % POINTER)

    def test_the_one_reader_returns_it_too(self) -> None:
        """ONE reader: the closure is what the plan and the gate read."""
        reader = getattr(paths, "closure_owed_files", None)
        self.assertIsNotNone(reader,
                             "the kernel needs ONE reader of the closure")
        got = reader(self.cid, self.job.id, list(CONTRACT))
        self.assertIn(POINTER, got,
                      "the closure is the one reader, and it must carry the "
                      "pointed-at file")

    def test_a_contract_with_no_config_file_owes_nothing(self) -> None:
        """The old case still works: a set with no pointer is unchanged."""
        reader = getattr(paths, "config_owed_files", None)
        self.assertIsNotNone(reader)
        self.assertEqual([], reader(self.cid, self.job.id,
                                    ["compose.yaml", "README.md"]))

    def test_a_playwright_project_is_not_a_pointer(self) -> None:
        """``--project=desktop-chrome`` names a PROJECT, not a file."""
        (self.folder / "playwright.config.ts").write_text(
            " * npx playwright test --project=desktop-chrome\n",
            encoding="utf-8")
        reader = getattr(paths, "config_owed_files", None)
        self.assertIsNotNone(reader)
        self.assertEqual([], reader(self.cid, self.job.id, list(CONTRACT)))

    def test_a_pointer_outside_the_package_is_not_owed(self) -> None:
        """``/etc/nginx/nginx.conf`` is the machine's file."""
        (self.folder / "playwright.config.ts").write_text(
            "npx vite --config /etc/nginx/nginx.conf\n", encoding="utf-8")
        reader = getattr(paths, "config_owed_files", None)
        self.assertIsNotNone(reader)
        self.assertEqual([], reader(self.cid, self.job.id, list(CONTRACT)))

    def test_a_pointer_that_climbs_out_of_the_package_is_not_owed(self) -> None:
        (self.folder / "playwright.config.ts").write_text(
            "npx vite --config ../../secrets.json\n", encoding="utf-8")
        reader = getattr(paths, "config_owed_files", None)
        self.assertIsNotNone(reader)
        self.assertEqual([], reader(self.cid, self.job.id, list(CONTRACT)))

    def test_a_prose_mention_is_not_a_pointer(self) -> None:
        """A README may mention anything; only CONFIG files are read."""
        (self.folder / "README.md").write_text(
            "run it with --config whatever.json\n", encoding="utf-8")
        reader = getattr(paths, "config_owed_files", None)
        self.assertIsNotNone(reader)
        self.assertEqual([], reader(self.cid, self.job.id,
                                    ["compose.yaml", "README.md"]))


class TestTheWriteGateIsClosedUnderThePointers(_Harness):
    """THE DEADLOCK: a file the deliverable points at may not be written."""

    def test_the_write_gate_allows_the_pointed_at_file(self) -> None:
        piece = self._piece("playwright.config.ts", SubtaskState.RUNNING)
        ctx = _Ctx(self.cid, self.store, self.job.id, piece.id)
        pinned = "jobs/%s/playwright.config.ts" % self.job.id
        allowed, _entry = tools._declared_set(ctx, pinned)
        self.assertIn("jobs/%s/%s" % (self.job.id, POINTER), allowed,
                      "the deliverable points at %s: the job owes it, so a "
                      "worker must be allowed to write it" % POINTER)

    def test_the_write_gate_still_allows_the_customers_own_files(self) -> None:
        """A change that widens a feature must keep the old case working."""
        piece = self._piece("playwright.config.ts", SubtaskState.RUNNING)
        ctx = _Ctx(self.cid, self.store, self.job.id, piece.id)
        pinned = "jobs/%s/playwright.config.ts" % self.job.id
        allowed, _entry = tools._declared_set(ctx, pinned)
        for name in CONTRACT:
            self.assertIn("jobs/%s/%s" % (self.job.id, name), allowed,
                          "%s is the customer's own file: it stays allowed"
                          % name)

    def test_a_pointed_at_file_that_is_already_on_disk_may_be_rewritten(self) -> None:
        """A QC rejection means the file has to be REWRITTEN."""
        target = self.folder / "frontend" / "vite.config.ts"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("export default {}\n", encoding="utf-8")
        piece = self._piece("playwright.config.ts", SubtaskState.RUNNING)
        ctx = _Ctx(self.cid, self.store, self.job.id, piece.id)
        pinned = "jobs/%s/playwright.config.ts" % self.job.id
        allowed, _entry = tools._declared_set(ctx, pinned)
        self.assertIn("jobs/%s/%s" % (self.job.id, POINTER), allowed,
                      "a rejected config has to be writable, or the job can "
                      "never fix it")


class TestThePlanGivesThePointedAtFileAPiece(_Harness):
    """NOBODY WAS ON THE HOOK."""

    def test_the_plan_has_a_piece_for_the_pointed_at_file(self) -> None:
        self._piece("playwright.config.ts", SubtaskState.PASSED)
        plan = _replacement_rescue_plan(self.store, self.job.id, self.cid)
        paths_in_plan = [str(p.get("output_path") or "") for p in plan]
        self.assertIn("jobs/%s/%s" % (self.job.id, POINTER), paths_in_plan,
                      "the deliverable points at %s: the job owes it, so a "
                      "piece must be planned for it" % POINTER)

    def test_the_piece_says_it_is_owed(self) -> None:
        self._piece("playwright.config.ts", SubtaskState.PASSED)
        plan = _replacement_rescue_plan(self.store, self.job.id, self.cid)
        item = [p for p in plan
                if str(p.get("output_path") or "").endswith(POINTER)]
        self.assertEqual(1, len(item),
                         "exactly one piece may own the pointed-at file")
        self.assertTrue((item[0].get("spec") or {}).get("owed_by_job"),
                        "the owed piece must be marked as NEW WORK")


class TestThePlanLockAcceptsThePointedAtFile(_Harness):
    """A PLAN THAT ADDS IT IS A BATCH, NOT A DUPLICATE."""

    def test_the_batch_check_sees_it_as_owed(self) -> None:
        self._piece("playwright.config.ts", SubtaskState.PASSED)
        ctx = _Ctx(self.cid, self.store, self.job.id, "")
        items = [{
            "title": "%s -- owed by the job" % POINTER,
            "assigned_to": "Programmer",
            "output_path": "jobs/%s/%s" % (self.job.id, POINTER),
            "spec": {"output_path": "jobs/%s/%s" % (self.job.id, POINTER)},
        }]
        got = tools._batch_items_for_a_job(ctx, self.job.id, items)
        self.assertIsNotNone(
            got,
            "the pointed-at file is a file the job owes, so a plan that adds "
            "it is a batch -- not a duplicate of the locked plan")

    def test_the_batch_check_still_refuses_a_file_nobody_owes(self) -> None:
        """The old case still works: a plan may not add work the job does
        not owe."""
        self._piece("playwright.config.ts", SubtaskState.PASSED)
        self._piece("compose.yaml", SubtaskState.PASSED)
        ctx = _Ctx(self.cid, self.store, self.job.id, "")
        items = [{
            "title": "compose.yaml",
            "assigned_to": "Programmer",
            "output_path": "jobs/%s/compose.yaml" % self.job.id,
            "spec": {"output_path": "jobs/%s/compose.yaml" % self.job.id},
        }]
        got = tools._batch_items_for_a_job(ctx, self.job.id, items)
        self.assertIsNone(
            got,
            "compose.yaml is owned by a live piece: adding it again would "
            "give one file two owners")


class TestThePointerIsReadAsAPointer(_Harness):
    """THE READING ITSELF: what counts as a pointer."""

    def test_the_reader_finds_the_pointer(self) -> None:
        from agentkernel import configcheck
        self.assertTrue(hasattr(configcheck, "named_config_paths"),
                        "the kernel must be able to read a pointer")
        got = configcheck.named_config_paths(PLAYWRIGHT)
        self.assertIn(POINTER, got,
                      "the pointer is in the deliverable's own bytes")

    def test_the_reader_ignores_a_value_that_is_not_a_config_file(self) -> None:
        from agentkernel import configcheck
        got = configcheck.named_config_paths(
            "npx playwright test --config=desktop-chrome\n")
        self.assertEqual([], got,
                         "a project name is not a config file")

    def test_the_reader_ignores_a_glob(self) -> None:
        from agentkernel import configcheck
        got = configcheck.named_config_paths("tool --config '*.json'\n")
        self.assertEqual([], got, "a glob names a set, not a file")

    def test_the_pointer_resolves_inside_the_package(self) -> None:
        from agentkernel import configcheck
        got = configcheck.referenced_config_paths(
            self.folder, "playwright.config.ts", PLAYWRIGHT)
        self.assertIn(POINTER, got,
                      "the pointer resolves to a path inside the package")


if __name__ == "__main__":
    unittest.main()
