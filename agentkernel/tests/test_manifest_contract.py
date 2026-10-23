"""The manifest records the contract the kernel ENFORCED.

A landing page is a SET of files, and the kernel enforces a contract
for it: which files must exist, which one is the entry point, which
strings the deliverable must carry. That contract is declared in the
subtask's spec (``spec["deliverable_spec"]``).

But the declared contract was written NOWHERE the product can read it.
The product already reads one kernel-written artefact of the very same
job -- the package manifest sidecar (``<archive>.manifest.json``) --
so the manifest is where the contract belongs.

Without this, a dashboard can only ask "which files are there?" and
never "is this the deliverable that was ASKED for?".

These tests fail on the old code: the manifest had no contract, so
the shipped deliverable did not say what it was supposed to be.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import brief as brief_contract  # noqa: E402
from agentkernel import package as pkg  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext, refresh_task_package  # noqa: E402

#: The contract a landing-page job declares.
CONTRACT = {
    "required_files": ["index.html", "styles.css", "app.js"],
    "entry": "index.html",
    "contains": ["Shop the Roast"],
    "package_format": "zip",
}


def _write_landing_page(job: Path) -> Path:
    """A small landing page: an entry point, a stylesheet, a script."""
    job.mkdir(parents=True, exist_ok=True)
    (job / "index.html").write_text(
        "<!doctype html><html><head><title>Acme</title>"
        "<link rel='stylesheet' href='styles.css'></head>"
        "<body><h1>Shop the Roast</h1><p>Pricing and Contact</p>"
        "<script src='app.js'></script></body></html>",
        encoding="utf-8")
    (job / "styles.css").write_text("body { font-family: sans-serif; }",
                                    encoding="utf-8")
    (job / "app.js").write_text("console.log('hello');", encoding="utf-8")
    return job


def _make_job(folder: Path) -> Path:
    """A job folder holding a landing page."""
    return _write_landing_page(folder / "jobs" / "task-1")


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class _Harness:
    """A landing-page job: a task, a deliverable subtask, and its folder.

    The subtask carries the DECLARED contract, so the kernel knows what
    the deliverable is supposed to be -- and the product does not.
    """

    def __init__(self, tmp: str, deliverable_spec: Any = None):
        self.root = Path(tmp)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = self.cid
        self.task = Task.new("Tico Coffee Roasters landing page",
                             spec={"brief": "Build the page."},
                             created_by="OWNER")
        self.store.save(self.task)
        spec: dict[str, Any] = {
            "brief": "Build the page.",
            "output_path": f"jobs/{self.task.id}/index.html",
            "package_format": "zip",
        }
        if deliverable_spec is not None:
            spec["deliverable_spec"] = deliverable_spec
        self.sub = Subtask.new(parent_id=self.task.id,
                               assigned_to="Programmer",
                               title="Build the landing page", final=True,
                               spec=spec)
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.sub.deliverable_path = f"jobs/{self.task.id}/index.html"
        self.store.save_subtask(self.sub)
        self.folder = (self.root / "companies" / self.cid / "workspace"
                       / "jobs" / self.task.id)
        _write_landing_page(self.folder)

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def ctx(self, role: str = "CEO") -> ToolContext:
        return ToolContext(
            role=role, company_id=self.cid, bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=self.sub.id)

    def sidecar(self) -> dict[str, Any]:
        """The manifest sidecar the product reads."""
        path = self.folder / "deliverable.zip.manifest.json"
        return json.loads(path.read_text(encoding="utf-8"))


class TestTheManifestCarriesTheContract(unittest.TestCase):
    """The manifest is the record of what the deliverable is."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.job = _make_job(self.root)
        self.addCleanup(self.tmp.cleanup)

    def test_a_manifest_built_with_a_contract_carries_it(self) -> None:
        """THE DEFECT: the contract was nowhere in the manifest."""
        out = self.job / "landing-page.zip"
        manifest = pkg.package_directory(self.job, out, "zip",
                                         contract=CONTRACT)
        self.assertEqual(manifest.as_dict()["contract"], CONTRACT)
        self.assertEqual(manifest.contract, CONTRACT)

    def test_the_written_sidecar_carries_the_contract(self) -> None:
        """The product reads the JSON, not the object."""
        out = self.job / "landing-page.zip"
        pkg.package_directory(self.job, out, "zip", contract=CONTRACT)
        sidecar = self.job / "landing-page.zip.manifest.json"
        data = json.loads(sidecar.read_text(encoding="utf-8"))
        self.assertEqual(data["contract"], CONTRACT)

    def test_a_manifest_with_no_contract_has_an_empty_one(self) -> None:
        """The old case still works: no contract means an empty one."""
        out = self.job / "landing-page.zip"
        manifest = pkg.package_directory(self.job, out, "zip")
        self.assertEqual(manifest.contract, {})
        self.assertEqual(manifest.as_dict()["contract"], {})
        sidecar = self.job / "landing-page.zip.manifest.json"
        data = json.loads(sidecar.read_text(encoding="utf-8"))
        self.assertEqual(data["contract"], {})

    def test_a_contract_that_cannot_be_written_is_not_fatal(self) -> None:
        """A ship that cannot record the contract must still SHIP.

        The archive and the file list are the deliverable; the contract
        is extra information about it. One odd value in a spec must not
        cost a customer their landing page.
        """
        out = self.job / "landing-page.zip"
        manifest = pkg.package_directory(
            self.job, out, "zip",
            contract={"required_files": ["index.html"], "weird": object()})
        self.assertTrue(out.is_file(), "the package must still be built")
        self.assertEqual(manifest.contract, {"required_files": ["index.html"]})
        sidecar = self.job / "landing-page.zip.manifest.json"
        data = json.loads(sidecar.read_text(encoding="utf-8"))
        self.assertEqual(data["contract"], {"required_files": ["index.html"]})

    def test_the_contract_does_not_change_the_package(self) -> None:
        """The old case still works: same files, same archive, same text."""
        plain = _make_job(self.root / "plain")
        with_contract = _make_job(self.root / "declared")
        one = pkg.package_directory(plain, plain / "landing-page.zip", "zip")
        two = pkg.package_directory(with_contract,
                                   with_contract / "landing-page.zip", "zip",
                                   contract=CONTRACT)
        self.assertEqual(one.paths(), two.paths())
        with zipfile.ZipFile(plain / "landing-page.zip") as zf:
            before = sorted(zf.namelist())
            before_text = zf.read("MANIFEST.txt").decode("utf-8")
        with zipfile.ZipFile(with_contract / "landing-page.zip") as zf:
            after = sorted(zf.namelist())
            after_text = zf.read("MANIFEST.txt").decode("utf-8")
        self.assertEqual(before, after)
        self.assertEqual(before_text, after_text,
                         "the contract is extra information: the archive "
                         "must be exactly what it was before")


class TestTheShipRecordsTheContract(unittest.TestCase):
    """The kernel is the only component that knows the contract."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _Harness(self.tmp.name, deliverable_spec=CONTRACT)
        # LIFO: the bus is closed BEFORE its folder is removed, or the
        # open messages file keeps the folder alive.
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.h.close)

    def test_the_shipped_manifest_records_the_declared_contract(self) -> None:
        """THE DEFECT: the shipped deliverable did not say what it was."""
        rel, manifest, problems = refresh_task_package(
            self.h.ctx(), self.h.task.id)
        self.assertEqual(rel, f"jobs/{self.h.task.id}/deliverable.zip")
        self.assertFalse(problems, problems)
        contract = self.h.sidecar()["contract"]
        self.assertEqual(contract.get("required_files"),
                         ["index.html", "styles.css", "app.js"])
        self.assertEqual(contract.get("entry"), "index.html")
        self.assertEqual(manifest.get("contract", {}).get("entry"),
                         "index.html")

    def test_a_job_with_no_contract_ships_an_empty_one(self) -> None:
        """Nothing is invented for a job that declared nothing."""
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        h = _Harness(tmp.name)
        self.addCleanup(h.close)
        refresh_task_package(h.ctx(), h.task.id)
        self.assertEqual(h.sidecar()["contract"], {})

    def test_an_unreadable_contract_does_not_stop_the_ship(self) -> None:
        """The archive and the file list are the deliverable.

        The contract is read out of a spec, and a spec is data the
        kernel does not own. A contract the reader hands back that
        cannot be written as JSON must cost the customer nothing: the
        package still ships, and the manifest still lists the files.
        """
        with mock.patch.object(
                brief_contract, "contract_for",
                return_value={"required_files": ["index.html"],
                              "weird": object()}):
            rel, manifest, problems = refresh_task_package(
                self.h.ctx(), self.h.task.id)
        self.assertEqual(rel, f"jobs/{self.h.task.id}/deliverable.zip")
        self.assertFalse(problems, problems)
        self.assertTrue((self.h.folder / "deliverable.zip").is_file())
        listed = {f["path"] for f in manifest.get("files") or []}
        self.assertIn("index.html", listed)


if __name__ == "__main__":
    unittest.main()
