"""ONE path: the kernel and the worker must agree where the files live.

The live failure this file pins: the Tico Coffee Roasters landing page
(job ``fd52ea79``), revision ``e94f366c``.

The kernel resolved a deliverable under
``<AGENT_CORP_DATA>/companies/<company_id>/workspace/jobs/<task_id>/``,
but the worker's working directory was the company root -- so the
relative path ``jobs/<task_id>/index.html`` meant
``<company_id>/jobs/<task_id>/index.html`` to the worker. And because
``tools._write_file`` resolved ``base / path``, an ABSOLUTE path threw
``base`` away entirely and wrote outside the workspace, where the
kernel never looks.

The revision worker was handed an assignment that still carried the
absolute job path ``/data/companies/companies/<cid>/jobs/<task_id>/
index.html`` from the inherited brief. It wrote there three times (and
then hit ``FileNotFoundError`` after a stale duplicate folder was
deleted), while the kernel was reading
``<company>/workspace/jobs/<task_id>/index.html``. The job could not
ship.

Why the inherited path survived: ``changes._strip_kernel_owned()``
removes inherited lines that mention ``workspace/jobs``,
``deliverable.zip``, ``manifest`` or ``required final location`` -- but
an ABSOLUTE job path matches none of those, so a SECOND path walked
straight into the revision assignment.

The rules these tests pin:

  * ``paths.normalize_write_path`` turns anything a worker says into
    the ONE workspace-relative path ``jobs/<task_id>/<file>`` -- or
    refuses, by name, with the correct path in the message;
  * an absolute path INSIDE the job folder is folded into that same
    relative path, so a worker that resolves the folder absolutely
    still lands in the right place;
  * an absolute path ANYWHERE ELSE is refused -- the old
    ``<company>/jobs/<task_id>/`` layout included;
  * ``paths.strip_job_paths`` removes the second path from inherited
    text, and leaves prose, relative paths and non-path text alone;
  * the revision brief names the relative path, names the same folder
    once in full, and lists EVERY file of a set deliverable.

These tests fail on the old code: ``agentkernel.paths`` does not exist
there, and the inherited absolute path survives ``_strip_kernel_owned``
in the old ``changes``.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import paths  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.changes import open_change_request  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

CID = "c1"
TASK = "t1"


class _PathsCase(unittest.TestCase):
    """A company with one job, in a temporary data root."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.addCleanup(self._restore)

    def _restore(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _job_folder(self, task_id: str = TASK) -> Path:
        return paths.job_dir(CID, task_id)

    def _inside(self, name: str = "index.html") -> str:
        """An absolute path INSIDE the job folder."""
        return str(self._job_folder() / name)


class TestTheDataRootIsReadAtCallTime(_PathsCase):
    """``AGENT_CORP_DATA`` is read when it is needed, not when imported."""

    def test_the_data_root_follows_the_environment(self):
        """A test that points the kernel at a temp dir must work."""
        self.assertEqual(str(self.root), str(paths.data_root()))

        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        os.environ["AGENT_CORP_DATA"] = other.name
        self.assertEqual(str(Path(other.name)), str(paths.data_root()),
                         "the data root was frozen at import time")

    def test_the_job_folder_is_under_the_workspace(self):
        self.assertEqual(self._job_folder(),
                         self.root / "companies" / CID / "workspace" / "jobs"
                         / TASK)


class TestNormalizeWritePath(_PathsCase):
    """Everything a worker says becomes the ONE path -- or a refusal."""

    def test_a_bare_file_name_lands_in_the_job_folder(self):
        """The worker said ``index.html``; the kernel reads one folder."""
        rel, error = paths.normalize_write_path(CID, TASK, "index.html")
        self.assertEqual("", error)
        self.assertEqual("jobs/%s/index.html" % TASK, rel)

    def test_a_bare_file_name_without_a_task_id_stays_bare(self):
        rel, error = paths.normalize_write_path(CID, "", "index.html")
        self.assertEqual("", error)
        self.assertEqual("index.html", rel)

    def test_a_jobs_path_is_left_alone(self):
        """The worker may name its own job folder."""
        rel, error = paths.normalize_write_path(CID, TASK,
                                                "jobs/%s/index.html" % TASK)
        self.assertEqual("", error)
        self.assertEqual("jobs/%s/index.html" % TASK, rel)

    def test_the_workspace_prefix_is_dropped(self):
        """The workspace root is implicit: it is the base of every path."""
        rel, error = paths.normalize_write_path(CID, TASK,
                                                "workspace/jobs/x/y.html")
        self.assertEqual("", error)
        self.assertEqual("jobs/x/y.html", rel)

    def test_an_absolute_path_inside_the_job_folder_becomes_relative(self):
        """A worker that resolves the folder absolutely still lands right."""
        rel, error = paths.normalize_write_path(CID, TASK,
                                                self._inside("index.html"))
        self.assertEqual("", error)
        self.assertEqual("jobs/%s/index.html" % TASK, rel)

    def test_an_absolute_path_outside_the_job_folder_is_refused(self):
        """Outside the job folder, the kernel would never read the file."""
        outside = str(self.root / "elsewhere" / "index.html")
        rel, error = paths.normalize_write_path(CID, TASK, outside)
        self.assertEqual("", rel)
        self.assertIn("jobs/%s/index.html" % TASK, error,
                      "the refusal must name the correct path")
        self.assertIn("NOT written", error,
                      "the refusal must say the file was not written")

    def test_a_windows_path_counts_as_absolute(self):
        """``C:\\...`` is absolute on a Linux kernel too."""
        rel, error = paths.normalize_write_path(
            CID, TASK, "C:\\data\\companies\\x\\jobs\\t1\\index.html")
        self.assertEqual("", rel)
        self.assertIn("jobs/%s/index.html" % TASK, error)

    def test_an_empty_path_is_refused(self):
        rel, error = paths.normalize_write_path(CID, TASK, "")
        self.assertEqual("", rel)
        self.assertTrue(error)


class TestTheOldLayoutIsRefused(_PathsCase):
    """``<company>/jobs/<task_id>/`` is a SECOND answer, and it is wrong."""

    def test_a_write_to_the_old_layout_is_refused_by_name(self):
        """The live failure: the worker wrote to the old layout."""
        old_layout = str(self.root / "companies" / CID / "jobs" / TASK
                         / "index.html")
        rel, error = paths.normalize_write_path(CID, TASK, old_layout)
        self.assertEqual("", rel, "the old layout must not be accepted")
        self.assertIn("jobs/%s/index.html" % TASK, error,
                      "the refusal must name the correct path")
        self.assertIn("NOT written", error)


class TestStripJobPaths(_PathsCase):
    """The SECOND path comes out of inherited text."""

    def test_an_absolute_job_path_becomes_the_relative_form(self):
        stale = str(self.root / "companies" / CID / "jobs" / TASK
                    / "index.html")
        text = "Write the deliverable to %s and nothing else." % stale
        out = paths.strip_job_paths(text)
        self.assertNotIn(stale, out,
                         "the absolute job path survived into the text")
        self.assertIn("jobs/%s/index.html" % TASK, out)

    def test_a_path_outside_a_job_folder_says_so(self):
        """Not under ``jobs/<task_id>/``: the worker is sent nowhere."""
        other = str(self.root / "companies" / CID / "workspace" / "scratch"
                    / "notes.txt")
        out = paths.strip_job_paths("See %s for details." % other)
        self.assertNotIn(other, out)
        self.assertIn("(the job folder)", out)

    def test_ordinary_prose_is_untouched(self):
        text = "The hero image is not centred. Change nothing else."
        self.assertEqual(text, paths.strip_job_paths(text))

    def test_a_relative_path_is_untouched(self):
        text = "Write jobs/%s/index.html and stop." % TASK
        self.assertEqual(text, paths.strip_job_paths(text))

    def test_it_never_raises(self):
        self.assertEqual("", paths.strip_job_paths(""))
        self.assertIsInstance(paths.strip_job_paths("/x/y"), str)


class TestTheInheritedBriefLosesTheSecondPath(_PathsCase):
    """``changes._strip_kernel_owned`` -- the filter that let it through."""

    def test_the_absolute_job_path_does_not_survive_the_filter(self):
        """The live proof: the line matched no kernel-owned word."""
        from agentkernel import changes

        stale = ("/data/companies/companies/%s/jobs/%s/index.html"
                 % (CID, TASK))
        inherited = ("Build a landing page.\n"
                     "- Write the deliverable to %s.\n"
                     "The page must have a pricing section." % stale)
        kept = changes._strip_kernel_owned(inherited)
        self.assertNotIn(stale, kept,
                         "the inherited absolute job path survived into the "
                         "revision assignment")
        self.assertIn("jobs/%s/index.html" % TASK, kept)
        self.assertIn("The page must have a pricing section.", kept,
                      "the content of the brief must survive")


class _RevisionCase(_PathsCase):
    """A shipped job whose delivered piece wrote three files."""

    def setUp(self) -> None:
        super().setUp()
        self.store = TaskStore(self.root / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.addCleanup(self.bus.close)
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = CID

        self.task = Task.new("Tico Coffee Roasters landing page",
                             spec={"brief": "Build the landing page."},
                             created_by="OWNER")
        self.store.save(self.task)

        folder = self._job_folder(self.task.id)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "index.html").write_text("<html>v1</html>",
                                           encoding="utf-8")

        self.piece = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="the landing page", final=True,
            spec={"output_path": "jobs/%s/index.html" % self.task.id,
                  "deliverable_spec": {
                      "required_files": ["index.html", "styles.css",
                                         "app.js"],
                      "entry": "index.html"}},
        )
        self.piece.state = SubtaskState.PASSED
        self.piece.deliverable_path = "jobs/%s/index.html" % self.task.id
        self.store.save_subtask(self.piece)

        self.task.transition(TaskState.IN_PROGRESS, by="CEO")
        self.task.transition(TaskState.DELIVERED, by="CEO")
        self.store.save(self.task)

    def _stale_absolute_path(self) -> str:
        """The path the inherited brief carried on the live run."""
        return str(self.root / "companies" / CID / "jobs" / self.task.id
                   / "index.html")

    def _open(self, inherited: str) -> str:
        """Ask for a change; return the brief the worker was handed."""
        self.piece.spec["brief"] = inherited
        self.store.save_subtask(self.piece)

        inbox = self.bus.subscribe("Programmer")
        result = asyncio.run(open_change_request(
            company_id=CID, task_id=self.task.id,
            text="the hero image is not centred",
            tasks=self.store, bus=self.bus))
        self.assertNotIn("error", result, result)

        messages = []
        while True:
            try:
                messages.append(inbox.get_nowait())
            except Exception:  # noqa: BLE001
                break
        self.assertTrue(messages, "the worker was never dispatched")
        spec = messages[-1].body.get("spec") or {}
        return str(spec.get("brief") or "")


class TestTheRevisionBriefNamesTheOnePath(_RevisionCase):
    """What the revision worker is told, and what it is NOT told."""

    def test_the_brief_names_the_relative_path(self):
        """``jobs/<task_id>/<file>`` -- what the write_file tool expects."""
        stale = self._stale_absolute_path()
        brief = self._open("Write the deliverable to %s.\n" % stale)
        self.assertIn("jobs/%s/index.html" % self.task.id, brief,
                      "the brief must name the one path to write")

    def test_the_brief_does_not_carry_the_stale_absolute_path(self):
        """The inherited absolute path must not reach the worker."""
        stale = self._stale_absolute_path()
        brief = self._open("Write the deliverable to %s.\n" % stale)
        for spelling in (stale, stale.replace("\\", "/")):
            self.assertNotIn(spelling, brief,
                             "the stale absolute job path survived into the "
                             "revision assignment")

    def test_the_brief_says_the_folder_in_full_once(self):
        """A worker that resolves the folder absolutely lands right."""
        brief = self._open("Write the deliverable to %s.\n"
                           % self._stale_absolute_path())
        self.assertIn("The same folder, in full:", brief)
        self.assertIn(str(paths.job_dir(CID, self.task.id)), brief)
        self.assertIn("NO other path to write to", brief)

    def test_the_brief_lists_every_file_of_a_set(self):
        """Three files were delivered; all three must be named."""
        brief = self._open("Write the deliverable to %s.\n"
                           % self._stale_absolute_path())
        for name in ("index.html", "styles.css", "app.js"):
            self.assertIn("jobs/%s/%s" % (self.task.id, name), brief,
                          "the brief must name every file of the set")


if __name__ == "__main__":
    unittest.main()
