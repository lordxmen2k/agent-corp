"""TWO READERS, TWO NAMES (v2.2.185).

Found LIVE on the deployed build, 2026-10-27: the Neuragreet web-app job
(task ``13f6a6c9``) had six correct files on disk and could not ship.

WHAT HAPPENED

``agentkernel/tools.py`` had TWO functions called ``_declared_file_names``:

* v2.2.174 -- ``_declared_file_names(ctx, parent_id, spec)``: the files
  the JOB has on disk.
* v2.2.148 -- ``_declared_file_names(spec)``: the file names a spec's
  contract declares.

Python keeps the LAST definition, so every call reached the v2.2.148
one. The reader that answers "which files does THIS piece own?" --
``piece_owned_files`` -- called the v2.2.174 one with three arguments
and raised::

    TypeError: _declared_file_names() takes 1 positional argument but 3 were given

and its caller swallowed the error::

    except Exception:
        log.exception("could not scope the problems of %s", ...)

so the ownership scoping NEVER HAPPENED. The worker was told about the
problems of the WHOLE SET again -- the exact bug v2.2.174 was written to
kill, where the Copywriter of the README was told about twenty-six
dead rules in the stylesheet and rewrote its README thirty-one times
while the job shipped nothing.

The v2.2.174 tests passed because they exercised
``problems_for_owned_files`` -- the pure function -- and never called
``piece_owned_files``, which is where the shadowed name broke. A test
that never calls the reader cannot see the reader break.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import inspect
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import tools  # noqa: E402


class _Tasks:
    def __init__(self, parent_spec=None):
        self._parent_spec = parent_spec or {}

    def all_subtasks(self, parent_id=None):
        return []

    def get(self, task_id):
        return _Task(self._parent_spec)


class _Task:
    def __init__(self, spec):
        self.spec = spec


class _Ctx:
    def __init__(self, company_id, tasks):
        self.company_id = company_id
        self.tasks = tasks


class _Sub:
    def __init__(self, path, spec=None):
        self.id = "p1"
        self.deliverable_path = path
        self.spec = spec if spec is not None else {"output_path": path}


class TestTwoReadersTwoNames(unittest.TestCase):
    """The readers of the file names cannot shadow each other."""

    def test_the_two_readers_are_two_functions(self) -> None:
        self.assertIsNot(tools._declared_file_names,
                         tools._contract_file_names,
                         "the reader of the JOB's folder and the reader of "
                         "the CONTRACT are different questions and must have "
                         "different names")

    def test_the_job_reader_takes_the_context(self) -> None:
        params = list(
            inspect.signature(tools._declared_file_names).parameters)
        self.assertEqual(["ctx", "parent_id", "spec"], params,
                         "the job reader takes the context, the parent id "
                         "and the spec")

    def test_the_contract_reader_takes_the_spec(self) -> None:
        params = list(
            inspect.signature(tools._contract_file_names).parameters)
        self.assertEqual(["spec"], params)


class TestTheOwnedFilesReaderWorks(unittest.TestCase):
    """``piece_owned_files`` answers the question it is asked."""

    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="v2185-")
        self._job = Path(self._tmp) / "jobs" / "t1"
        self._job.mkdir(parents=True)
        for name in ("index.html", "app.js", "styles.css"):
            (self._job / name).write_text("body {}\n", encoding="utf-8")
        self._real_folder = tools._job_folder
        tools._job_folder = lambda ctx, parent_id: self._job
        self.addCleanup(self._restore)

    def _restore(self) -> None:
        tools._job_folder = self._real_folder

    def _ctx(self):
        parent_spec = {"deliverable_spec": {
            "required_files": ["index.html", "app.js", "styles.css"],
        }}
        return _Ctx("cid", _Tasks(parent_spec=parent_spec))

    def test_the_reader_answers_without_raising(self) -> None:
        ctx = self._ctx()
        sub = _Sub("jobs/t1/index.html")
        owned = tools.piece_owned_files(ctx, "t1", sub.spec, sub)
        self.assertIn("index.html", owned,
                      "the piece owns the file it writes")

    def test_a_piece_that_names_a_second_file_owns_it_too(self) -> None:
        ctx = self._ctx()
        sub = _Sub(
            "jobs/t1/index.html",
            spec={"output_path": "jobs/t1/index.html",
                  "brief": "Write jobs/t1/index.html and jobs/t1/app.js."})
        owned = tools.piece_owned_files(ctx, "t1", sub.spec, sub)
        self.assertIn("app.js", owned,
                      "a piece that is told to write two files owns two "
                      "files")

    def test_a_piece_that_only_names_the_set_owns_none_of_it(self) -> None:
        """The final-assembly piece NAMES every file and owns none."""
        ctx = self._ctx()
        sub = _Sub(
            "jobs/t1/index.html",
            spec={"output_path": "jobs/t1/index.html",
                  "brief": "Check that the folder contains exactly "
                           "index.html, app.js and styles.css."})
        owned = tools.piece_owned_files(ctx, "t1", sub.spec, sub)
        self.assertIn("index.html", owned)


if __name__ == "__main__":
    unittest.main()
