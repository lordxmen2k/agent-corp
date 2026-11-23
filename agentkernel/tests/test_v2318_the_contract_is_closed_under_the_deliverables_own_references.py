"""THE CONTRACT IS CLOSED UNDER THE DELIVERABLE'S OWN REFERENCES (v2.2.318).

Found LIVE on the customer's own job, measured on the deployed v2.2.317
build, 2026-11-22: the LumiGreet job
``44c4247c-b201-4c5f-aa68-6a773cb85135`` (Software Developer Corp
``b0882d0f5ac3``).

WHAT HAPPENED

The customer's brief names THIRTY files, and one of them is
``frontend/public/manifest.webmanifest``. That manifest names three icons::

    "icons": [
      {"src": "/icons/icon-192.png",         "sizes": "192x192"},
      {"src": "/icons/icon-512.png",         "sizes": "512x512"},
      {"src": "/icons/icon-maskable-512.png","sizes": "512x512"}
    ]

NONE of the three was in the package. The worker had written
``frontend/vite/generate-icons.mjs`` -- a rasteriser it never ran -- and a
370 KB ``image-0.png`` at the job root, unreferenced by anything. So the
PWA the customer installs has no icon at all.

AND THE JOB COULD NOT FIX IT

The contract is closed over the customer's words, and the contract is what
the kernel enforces:

  * the WRITE GATE (``tools._declared_set``) allows the paths the contract
    names, so the three icons were outside the set and every attempt to
    write one was REFUSED as "not one of this deliverable's files";
  * the OWED reader (``paths.owed_declared_files``) only knew the
    customer's words, so no piece owned the icons and NO PIECE WAS PLANNED
    for them;
  * the PACKAGE CHECK (v2.2.314) failed the package for exactly those
    three, the failure reached a piece that could not act on it, and the
    job could never ship.

The refusal is the proof that the contract was not closed: the kernel
told a worker to write a file it had already decided did not exist, and
then refused the write.

THE RULE

A file the deliverable's own manifest names is a file the job owes. The
contract is closed under the deliverable's references -- the customer's
words AND what the deliverable itself points at.

Only the DECLARED manifests are read, so the contract stays bounded, and
only LOCAL assets count: a remote icon is the browser's problem, not the
package's.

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

#: The manifest the customer's worker wrote, verbatim in shape.
MANIFEST = {
    "name": "LumiGreet",
    "start_url": "/",
    "scope": "/",
    "display": "standalone",
    "icons": [
        {"src": "/icons/icon-192.png", "sizes": "192x192",
         "type": "image/png", "purpose": "any"},
        {"src": "/icons/icon-512.png", "sizes": "512x512",
         "type": "image/png", "purpose": "any"},
        {"src": "/icons/icon-maskable-512.png", "sizes": "512x512",
         "type": "image/png", "purpose": "maskable"},
    ],
    "shortcuts": [
        {"name": "Write a post",
         "icons": [{"src": "/icons/icon-192.png", "sizes": "192x192"}]},
    ],
}

#: The three files the manifest names, as package paths.
ICONS = [
    "frontend/public/icons/icon-192.png",
    "frontend/public/icons/icon-512.png",
    "frontend/public/icons/icon-maskable-512.png",
]

#: The contract: the customer's own words, three files of them.
CONTRACT = [
    "frontend/public/manifest.webmanifest",
    "frontend/public/sw.js",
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
    """One job, with a manifest in it, in a store the kernel can read."""

    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="v2318-")
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp
        self.addCleanup(self._restore_env)
        self.cid = "co-v2318"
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
        self._write_manifest(MANIFEST)

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _write_manifest(self, body: dict) -> None:
        (self.folder / "frontend" / "public"
         / "manifest.webmanifest").write_text(
            json.dumps(body, indent=2), encoding="utf-8")

    def _piece(self, name: str, state: SubtaskState,
               role: str = "Programmer") -> Subtask:
        piece = Subtask.new(
            parent_id=self.job.id, assigned_to=role,
            title="write %s" % name,
            spec={"output_path": "jobs/%s/%s" % (self.job.id, name)})
        piece.state = state
        self.store.save_subtask(piece)
        return piece


class TestTheWriteGateIsClosedUnderTheReferences(_Harness):
    """THE DEADLOCK: a file the deliverable names may not be written."""

    def test_the_write_gate_allows_the_icon_the_manifest_names(self) -> None:
        piece = self._piece("frontend/public/manifest.webmanifest",
                            SubtaskState.RUNNING)
        ctx = _Ctx(self.cid, self.store, self.job.id, piece.id)
        pinned = "jobs/%s/frontend/public/manifest.webmanifest" % self.job.id
        allowed, _entry = tools._declared_set(ctx, pinned)
        self.assertIn("jobs/%s/frontend/public/icons/icon-192.png" % self.job.id,
                      allowed,
                      "the manifest names the icon: the job owes it, so a "
                      "worker must be allowed to write it")

    def test_the_write_gate_allows_every_icon_the_manifest_names(self) -> None:
        piece = self._piece("frontend/public/manifest.webmanifest",
                            SubtaskState.RUNNING)
        ctx = _Ctx(self.cid, self.store, self.job.id, piece.id)
        pinned = "jobs/%s/frontend/public/manifest.webmanifest" % self.job.id
        allowed, _entry = tools._declared_set(ctx, pinned)
        for icon in ICONS:
            self.assertIn("jobs/%s/%s" % (self.job.id, icon), allowed,
                          "%s is named by the manifest: the job owes it"
                          % icon)

    def test_the_write_gate_still_allows_the_customers_own_files(self) -> None:
        """A change that widens a feature must keep the old case working."""
        piece = self._piece("frontend/public/manifest.webmanifest",
                            SubtaskState.RUNNING)
        ctx = _Ctx(self.cid, self.store, self.job.id, piece.id)
        pinned = "jobs/%s/frontend/public/manifest.webmanifest" % self.job.id
        allowed, _entry = tools._declared_set(ctx, pinned)
        for name in CONTRACT:
            self.assertIn("jobs/%s/%s" % (self.job.id, name), allowed,
                          "%s is the customer's own file: it stays allowed"
                          % name)


class TestTheOwedReaderSeesTheIcons(_Harness):
    """THE ONE READER: what the job owes."""

    def test_the_reader_exists(self) -> None:
        self.assertTrue(hasattr(paths, "manifest_owed_files"),
                        "the kernel needs ONE reader of the files a job's "
                        "own manifests name")

    def test_the_reader_returns_the_three_icons(self) -> None:
        reader = getattr(paths, "manifest_owed_files", None)
        self.assertIsNotNone(reader, "the kernel needs ONE reader of the "
                                   "files a job's own manifests name")
        got = reader(self.cid, self.job.id, list(CONTRACT))
        for icon in ICONS:
            self.assertIn(icon, got,
                          "%s is named by the manifest: the job owes it"
                          % icon)

    def test_the_reader_ignores_a_contract_with_no_manifest(self) -> None:
        reader = getattr(paths, "manifest_owed_files", None)
        self.assertIsNotNone(reader)
        self.assertEqual([], reader(self.cid, self.job.id,
                                    ["compose.yaml", "README.md"]))

    def test_the_reader_ignores_a_remote_icon(self) -> None:
        """A remote icon is the browser's problem, not the package's."""
        reader = getattr(paths, "manifest_owed_files", None)
        self.assertIsNotNone(reader)
        self._write_manifest({
            "name": "LumiGreet",
            "icons": [{"src": "https://cdn.example.com/icon-192.png",
                       "sizes": "192x192"}],
        })
        self.assertEqual([], reader(self.cid, self.job.id, list(CONTRACT)))

    def test_the_reader_names_an_icon_that_is_already_on_disk(self) -> None:
        """A file that is ALREADY in the package is still named by it.

        Whether the job still OWNS it is the owed reader's question (a
        piece may own it). This reader answers a different one: which
        files the deliverable names. The write gate needs the answer even
        for a file that is on disk -- a QC rejection means the icon has to
        be REWRITTEN, and a gate that only allowed the missing ones would
        refuse the fix.
        """
        reader = getattr(paths, "manifest_owed_files", None)
        self.assertIsNotNone(reader)
        icons_dir = self.folder / "frontend" / "public" / "icons"
        icons_dir.mkdir(parents=True, exist_ok=True)
        (icons_dir / "icon-192.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        got = reader(self.cid, self.job.id, list(CONTRACT))
        self.assertIn("frontend/public/icons/icon-192.png", got,
                      "the manifest names it: it is one of the job's files")

    def test_the_write_gate_allows_a_shipped_icon_to_be_rewritten(self) -> None:
        piece = self._piece("frontend/public/manifest.webmanifest",
                            SubtaskState.RUNNING)
        ctx = _Ctx(self.cid, self.store, self.job.id, piece.id)
        pinned = "jobs/%s/frontend/public/manifest.webmanifest" % self.job.id
        icons_dir = self.folder / "frontend" / "public" / "icons"
        icons_dir.mkdir(parents=True, exist_ok=True)
        (icons_dir / "icon-192.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        allowed, _entry = tools._declared_set(ctx, pinned)
        self.assertIn("jobs/%s/frontend/public/icons/icon-192.png" % self.job.id,
                      allowed,
                      "a rejected icon has to be writable, or the job can "
                      "never fix it")


class TestThePlanGivesTheIconsAPiece(_Harness):
    """NOBODY WAS ON THE HOOK."""

    def test_the_plan_has_a_piece_for_the_icon(self) -> None:
        self._piece("frontend/public/manifest.webmanifest",
                    SubtaskState.PASSED)
        plan = _replacement_rescue_plan(self.store, self.job.id, self.cid)
        paths_in_plan = [str(p.get("output_path") or "") for p in plan]
        self.assertIn("jobs/%s/frontend/public/icons/icon-192.png"
                      % self.job.id, paths_in_plan,
                      "the manifest names the icon: the job owes it, so a "
                      "piece must be planned for it")

    def test_the_icon_piece_says_it_is_owed(self) -> None:
        self._piece("frontend/public/manifest.webmanifest",
                    SubtaskState.PASSED)
        plan = _replacement_rescue_plan(self.store, self.job.id, self.cid)
        item = [p for p in plan
                if str(p.get("output_path") or "").endswith("icon-192.png")]
        self.assertEqual(1, len(item),
                         "exactly one piece may own the icon")
        self.assertTrue((item[0].get("spec") or {}).get("owed_by_job"),
                        "the owed piece must be marked as NEW WORK")

    def test_the_icon_piece_is_told_how_to_write_a_binary_file(self) -> None:
        """``write_file`` writes text, so a PNG needs ``run_python``."""
        self._piece("frontend/public/manifest.webmanifest",
                    SubtaskState.PASSED)
        plan = _replacement_rescue_plan(self.store, self.job.id, self.cid)
        item = [p for p in plan
                if str(p.get("output_path") or "").endswith("icon-192.png")]
        self.assertEqual(1, len(item))
        brief = str((item[0].get("spec") or {}).get("brief") or "")
        self.assertIn("run_python", brief,
                      "a PNG is binary: the brief must not tell the worker "
                      "to write it with write_file")

    def test_a_text_file_owes_no_binary_note(self) -> None:
        """The old case still works: a source file is written as text."""
        self._piece("frontend/public/manifest.webmanifest",
                    SubtaskState.PASSED)
        self._piece("compose.yaml", SubtaskState.SUPERSEDED)
        plan = _replacement_rescue_plan(self.store, self.job.id, self.cid)
        item = [p for p in plan
                if str(p.get("output_path") or "").endswith("compose.yaml")]
        self.assertEqual(1, len(item))
        brief = str((item[0].get("spec") or {}).get("brief") or "")
        self.assertNotIn("run_python", brief,
                         "a YAML file is text: the brief must not talk "
                         "about binary bytes")


class TestThePlanLockAcceptsTheIcon(_Harness):
    """A PLAN THAT ADDS THE ICON IS A BATCH, NOT A DUPLICATE.

    The plan lock waits for the plan that covers the brief. The batch
    check asks "does this plan add files the brief still owes?" -- and if
    it reads only the customer's words, a plan that adds the icon the
    manifest names is refused as a duplicate of the locked plan, and the
    piece that would have written it is never created.
    """

    def test_the_batch_check_sees_the_icon_as_owed(self) -> None:
        self._piece("frontend/public/manifest.webmanifest",
                    SubtaskState.PASSED)
        ctx = _Ctx(self.cid, self.store, self.job.id, "")
        items = [{
            "title": "frontend/public/icons/icon-192.png -- owed by the job",
            "assigned_to": "Programmer",
            "output_path": "jobs/%s/frontend/public/icons/icon-192.png"
                           % self.job.id,
            "spec": {"output_path":
                     "jobs/%s/frontend/public/icons/icon-192.png" % self.job.id},
        }]
        got = tools._batch_items_for_a_job(ctx, self.job.id, items)
        self.assertIsNotNone(
            got,
            "the icon is a file the job owes, so a plan that adds it is a "
            "batch -- not a duplicate of the locked plan")

    def test_the_batch_check_still_refuses_a_file_nobody_owes(self) -> None:
        """The old case still works: a plan may not give one file two
        owners, and it may not add work the job does not owe.

        v2.2.337. A PIECE THAT PASSED HAS ITS FILE ON DISK.

        The reader that decides what the job OWES reads the bytes now, so
        the file has to be THERE for the answer to be "not owed": a piece
        that PASSED had its file read by the reviewer, so the file is on
        disk and whole -- and a plan that writes it again would give one
        file two owners.
        """
        self._piece("frontend/public/manifest.webmanifest",
                    SubtaskState.PASSED)
        self._piece("compose.yaml", SubtaskState.PASSED)
        (self.folder / "compose.yaml").write_text(
            "services:\n  app:\n    build: .\n", encoding="utf-8")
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


class TestTheResolution(_Harness):
    """WHERE THE ASSET BELONGS."""

    def test_the_resolver_exists(self) -> None:
        from agentkernel import manifestcheck
        self.assertTrue(hasattr(manifestcheck, "referenced_asset_paths"),
                        "the kernel must be able to say where a referenced "
                        "asset belongs")

    def test_the_asset_is_resolved_against_the_manifests_own_folder(self) -> None:
        from agentkernel import manifestcheck
        resolver = getattr(manifestcheck, "referenced_asset_paths", None)
        self.assertIsNotNone(resolver)
        got = resolver(self.folder, "frontend/public/manifest.webmanifest",
                       json.dumps(MANIFEST))
        self.assertIn("frontend/public/icons/icon-192.png", got,
                      "a manifest under public/ is served from there, so the "
                      "icon belongs beside it")

    def test_a_root_manifest_resolves_against_the_package_root(self) -> None:
        from agentkernel import manifestcheck
        resolver = getattr(manifestcheck, "referenced_asset_paths", None)
        self.assertIsNotNone(resolver)
        got = resolver(self.folder, "manifest.webmanifest",
                       json.dumps(MANIFEST))
        self.assertIn("icons/icon-192.png", got,
                      "a manifest at the root is served from the root")

    def test_a_route_is_not_an_asset(self) -> None:
        from agentkernel import manifestcheck
        resolver = getattr(manifestcheck, "referenced_asset_paths", None)
        self.assertIsNotNone(resolver)
        got = resolver(self.folder, "manifest.webmanifest",
                       json.dumps(MANIFEST))
        self.assertNotIn("/", got, "a route is not a file")


if __name__ == "__main__":
    unittest.main()
