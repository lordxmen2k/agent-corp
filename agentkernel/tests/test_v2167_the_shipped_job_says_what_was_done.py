"""Every job that ships carries a README (v2.2.167).

The customer asked for it: a job that ships should say **what was done**,
and -- for code -- **how it works** and **how to use it**.

Before this, a shipped job handed the customer an archive of files and
nothing else. The files were the work, but the customer had to guess
what each one was, which role wrote it, whether it was reviewed, and
where to start. On the customer's own Neuragreet job the deliverable was
two substantial documents -- ``philosophy-economics.md`` (7,416 B) and
``visual-design-spec.md`` (13,778 B) -- with nothing that said what the
job had been, or what to do with them.

THE RULE: a deliverable that cannot explain itself is half delivered.

WHAT THIS DOES NOT CHANGE. The README is written at DELIVERY, not at
hand-off, so the QC still reviews exactly the package it was given. The
files are still the deliverable: the README is written BY the kernel from
the job's own record, it never claims work nobody did, and a job that
cannot get one still ships.

These tests fail on the old code.
"""
from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.changes import job_folder  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

try:
    from agentkernel.tools import ship_task
except ImportError:  # pragma: no cover - the old code has no such function
    ship_task = None  # type: ignore[assignment]

README = "README.md"


class _ShippedJob(unittest.TestCase):
    """A job with a real deliverable on disk, ready to ship."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new(
            "job",
            spec={
                "brief": (
                    "Build an interactive brew calculator for Tico Coffee "
                    "Roasters. It must show a ratio dial and a temperature "
                    "slider."
                ),
                "deliverable_spec": {
                    "required_files": ["index.html", "app.js"],
                    "entry": "index.html",
                },
            },
            created_by="OWNER",
        )
        self.task.state = TaskState.IN_PROGRESS
        self.store.save(self.task)
        self.folder = job_folder(self.cid, self.task.id)
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "index.html").write_text(
            "<html><body><input id='ratio'></body></html>", encoding="utf-8")
        (self.folder / "app.js").write_text(
            "const ratio = document.getElementById('ratio');\n",
            encoding="utf-8")
        self.sub = Subtask.new(self.task.id, "Programmer", "Build the app",
                               {}, final=True)
        self.sub.state = SubtaskState.PASSED
        self.sub.last_verdict = "pass"
        self.sub.deliverable_path = f"jobs/{self.task.id}/index.html"
        self.store.save_subtask(self.sub)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _ctx(self) -> SimpleNamespace:
        return SimpleNamespace(company_id=self.cid, tasks=self.store)

    def _ship(self) -> None:
        out = ship_task(self._ctx(), self.task.id, TaskState.DELIVERED,
                        note="approved by the customer")
        self.assertNotIn("error", out)

    def _readme(self) -> str:
        path = self.folder / README
        self.assertTrue(
            path.exists(),
            "the job shipped without a README: a deliverable that cannot "
            "explain itself is half delivered")
        return path.read_text(encoding="utf-8")


class TestAShippedJobCarriesAReadme(_ShippedJob):
    """THE DEFECT: the customer got files and nothing else."""

    def test_the_readme_is_written_when_the_job_ships(self) -> None:
        self._ship()
        self._readme()

    def test_the_readme_is_inside_the_package(self) -> None:
        """The customer downloads the ARCHIVE, so the README must be in it."""
        self._ship()
        archive = self.folder / "deliverable.zip"
        self.assertTrue(archive.exists(), "the package was not built")
        with zipfile.ZipFile(archive) as zf:
            names = zf.namelist()
        self.assertIn(
            README, names,
            "the archive the customer downloads does not carry the README: "
            f"it holds {names}")

    def test_the_readme_says_what_was_asked(self) -> None:
        self._ship()
        text = self._readme()
        self.assertIn("What was asked", text)
        self.assertIn("brew calculator", text,
                      "the README must quote the brief it was given")

    def test_the_readme_says_what_was_done(self) -> None:
        self._ship()
        text = self._readme()
        self.assertIn("What was done", text)
        self.assertIn("Programmer", text,
                      "the README must name the role that did the work")
        self.assertIn("index.html", text,
                      "the README must name the file that was produced")

    def test_the_readme_says_how_to_use_it(self) -> None:
        self._ship()
        text = self._readme()
        self.assertIn("How to use it", text)
        self.assertIn(
            "index.html", text.split("How to use it")[-1],
            "the README must point at the entry point the contract names")

    def test_the_readme_says_how_it_works(self) -> None:
        self._ship()
        text = self._readme()
        self.assertIn("How it works", text)

    def test_the_readme_lists_the_package(self) -> None:
        self._ship()
        text = self._readme()
        self.assertIn("What is in this package", text)
        for name in ("index.html", "app.js"):
            self.assertIn(name, text,
                          f"the README must list {name}: it is in the package")


class TestTheOldCasesStillWork(_ShippedJob):
    """The change must not break the shape that already worked."""

    def test_the_package_still_holds_the_deliverable(self) -> None:
        self._ship()
        archive = self.folder / "deliverable.zip"
        with zipfile.ZipFile(archive) as zf:
            names = zf.namelist()
        for name in ("index.html", "app.js"):
            self.assertIn(name, names,
                          f"the deliverable itself must still be in the "
                          f"package: {names}")

    def test_the_manifest_still_describes_the_package(self) -> None:
        self._ship()
        sidecar = self.folder / "deliverable.zip.manifest.json"
        self.assertTrue(sidecar.exists(),
                        "the package must still carry its manifest")
        import json
        data = json.loads(sidecar.read_text(encoding="utf-8"))
        paths = [f.get("path") for f in data.get("files") or []]
        self.assertIn("index.html", paths)
        self.assertIn("app.js", paths)
        # and the README is IN the manifest, because the manifest
        # describes exactly what is in the archive.
        self.assertIn(README, paths,
                      "the manifest must describe the archive exactly, and "
                      "the archive carries the README")

    @unittest.skipUnless(
        importlib.util.find_spec("agentkernel.readme") is not None,
        "this tree has no README module at all: there is nothing to "
        "simulate failing, and the rest of the suite fails on assertions")
    def test_a_job_that_cannot_get_a_readme_still_ships(self) -> None:
        """A missing guide is not a reason to withhold the work."""
        import agentkernel.readme as readme_mod
        original = readme_mod.write_job_readme
        readme_mod.write_job_readme = lambda ctx, task_id: (_ for _ in ()).throw(
            RuntimeError("no README today"))
        try:
            self._ship()
        finally:
            readme_mod.write_job_readme = original
        archive = self.folder / "deliverable.zip"
        self.assertTrue(archive.exists(),
                        "the job must still ship when the README cannot be "
                        "written: the FILES are the deliverable")


if __name__ == "__main__":
    unittest.main()
