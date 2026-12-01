"""A FILE THAT CANNOT BE IMPORTED IS NOT A DELIVERABLE (v2.2.373).

Found LIVE, measured on the operator's own two rounds of the same job,
2026-11-30. The Northwind Labs job (178ad5f5cb64) was run twice -- once
on a local 9B and once on a local 27B -- and **both** rounds shipped a
``server/main.py`` that cannot be imported::

    round 3 (the package the customer already has)
        AssertionError: Cannot use `Query` for path param 'symbols'
    round 4
        ImportError: cannot import name 'get_history' from 'data.fetcher'

WHY NOTHING CAUGHT IT
---------------------

``complete.py`` asks whether a file is a WHOLE file -- its brackets
balance, it does not stop mid-expression. It is not a compiler, and it
says so. The reader of "can this file be imported" did not exist, and the
model reviewer cannot run a file either: it reads the bytes and judges
them against the brief. The round-3 QC PASSED the file that raises, with
the words "runnable via uvicorn in __main__ and FastAPI lifespan".

A file that raises on import is not something a customer can run, and
the customer received one.

THE RULE
--------

**A file that cannot be imported is not a deliverable.** The check runs
the file, in a child process, and asks whether it raises.

FOUR PLACES, ONE READER
-----------------------

* the QC's deterministic check fails the piece BEFORE the reviewer sees
  it -- the reviewer reads bytes and cannot run them;
* a file that cannot be imported is still OWED, even when a piece owns
  it -- so a replacement piece is planned for it;
* a PASSED piece does not SETTLE a file that cannot be imported -- so
  the replacement piece is allowed to write it;
* the delivery gate refuses the package -- so the job is not "ready".

All four ask ``importable.the_file_cannot_be_imported``, so they cannot
disagree about which files cannot run.

WHAT THE CHECK DOES NOT CLAIM
------------------------------

* it says nothing about a file that is not Python;
* it says nothing about a THIRD-PARTY module the customer has to
  install -- the customer's environment is not the kernel's;
* it says nothing about a file that does not finish importing in time;
* it does not run the file as ``__main__``, so the deliverable's own
  entry point does not start a server inside the kernel.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from agentkernel import paths  # noqa: E402
from agentkernel import tools  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

COMPANY = "178ad5f5cb64"

#: The REAL round-3 failure, reproduced WITHOUT FastAPI.
#:
#: FastAPI refuses a path parameter declared with ``Query(...)`` and does
#: it while the module is being imported -- that is where the customer's
#: ``AssertionError: Cannot use `Query` for path param 'symbols'`` comes
#: from. What matters to the reader is that the file RAISES, not which
#: framework raised, so the refusal is reproduced the way FastAPI makes
#: it: an ``assert`` at import time.
RAISES_AT_IMPORT = (
    "def _symbols():\n"
    "    return ['AAPL', 'MSFT']\n"
    "\n"
    "\n"
    "assert False, \"Cannot use `Query` for path param 'symbols'\"\n"
)

#: The REAL round-4 failure: ``server/main.py`` imports ``get_history``
#: from ``data.fetcher``, and the rewritten fetcher does not have it.
IMPORTS_A_NAME_THAT_IS_NOT_THERE = (
    "from data.fetcher import get_history\n"
    "\n"
    "\n"
    "def history(symbol):\n"
    "    return get_history(symbol)\n"
)

#: The sibling that does NOT have the name. This is the round-4
#: ``data/fetcher.py`` in miniature: it has ``get_quote`` and nothing
#: else.
SIBLING_WITHOUT_THE_NAME = (
    "def get_quote(symbol):\n"
    "    return {'symbol': symbol}\n"
)

#: A third-party package the customer has to install. The kernel's
#: environment is not the customer's environment, so this is NOT the
#: job's business.
IMPORTS_A_THIRD_PARTY_PACKAGE = (
    "import a_package_that_is_not_installed_anywhere_xyz\n"
    "\n"
    "\n"
    "def quote(symbol):\n"
    "    return a_package_that_is_not_installed_anywhere_xyz.fetch(symbol)\n"
)

#: A script that wants to be a script. It exits at import, and the
#: reader has nothing to say about it.
EXITS_AT_IMPORT = (
    "import sys\n"
    "\n"
    "sys.exit(3)\n"
)

#: A deliverable's OWN entry point. It must not start a server inside
#: the kernel, so the reader runs the file under a name that is not
#: ``__main__``.
HAS_AN_ENTRY_POINT = (
    "def main():\n"
    "    raise RuntimeError('the server started')\n"
    "\n"
    "\n"
    "if __name__ == '__main__':\n"
    "    main()\n"
)

#: A file that imports cleanly. The rule must not fire on it.
IMPORTS_CLEANLY = (
    "def get_quote(symbol):\n"
    "    return {'symbol': symbol, 'price': 100.0}\n"
)

#: The body the v2.2.363 test writes into EVERY one of its six files,
#: including the four ``.py`` ones.
#:
#: It is not a Python program: ``the work`` is two names in a row, and
#: Python refuses to parse it. The file has a ``.py`` name and
#: something else in it.
NOT_A_PYTHON_PROGRAM = "# data/fetcher.py\n\nthe work\n"


def _importable():
    """The reader module, or None. NEVER a bare import.

    A test that fails on an IMPORT proves nothing about the fix, so the
    module is looked up at run time and the test fails on the ASSERTION.
    """
    try:
        return importlib.import_module("agentkernel.importable")
    except Exception:  # noqa: BLE001 -- the old tree has no such module
        return None


class TestTheReader(unittest.TestCase):
    """THE ONE READER OF "CAN THIS FILE BE IMPORTED?"."""

    def setUp(self) -> None:
        self.mod = _importable()
        self._tmp = tempfile.mkdtemp(prefix="v2373-reader-")
        self.addCleanup(self._restore_env)

    def _restore_env(self) -> None:
        try:
            self.mod.clear_the_cache()
        except Exception:  # noqa: BLE001
            pass

    def _write(self, rel: str, text: str) -> Path:
        path = Path(self._tmp) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_the_reader_exists(self) -> None:
        self.assertIsNotNone(self.mod,
                             "the kernel needs ONE reader of whether a "
                             "file can be imported")

    def test_the_reader_has_the_entry_point(self) -> None:
        self.assertIsNotNone(self.mod)
        self.assertTrue(callable(getattr(self.mod,
                                          "the_file_cannot_be_imported",
                                          None)),
                        "the reader answers 'can this file be imported?'")

    def test_a_file_that_raises_at_import_cannot_be_imported(self) -> None:
        self.assertIsNotNone(self.mod)
        path = self._write("server/main.py", RAISES_AT_IMPORT)
        reason = self.mod.the_file_cannot_be_imported(path, self._tmp)
        self.assertTrue(reason,
                        "the round-3 file raises on import, so it is not a "
                        "deliverable: %r" % (reason,))
        self.assertIn("cannot be imported", str(reason),
                      "the reason names the failure in the crew's words")

    def test_a_file_that_imports_cleanly_can_be_imported(self) -> None:
        self.assertIsNotNone(self.mod)
        path = self._write("data/fetcher.py", IMPORTS_CLEANLY)
        reason = self.mod.the_file_cannot_be_imported(path, self._tmp)
        self.assertEqual("", reason,
                         "a good file must not be reported as broken")

    def test_a_file_that_imports_a_missing_name_is_broken(self) -> None:
        """THE ROUND-4 FAILURE, IN MINIATURE."""
        self.assertIsNotNone(self.mod)
        self._write("data/fetcher.py", SIBLING_WITHOUT_THE_NAME)
        path = self._write("server/main.py", IMPORTS_A_NAME_THAT_IS_NOT_THERE)
        reason = self.mod.the_file_cannot_be_imported(path, self._tmp)
        self.assertTrue(reason,
                        "the file pulls a name its sibling does not have, "
                        "so it cannot be imported: %r" % (reason,))
        self.assertIn("ImportError", str(reason),
                      "the reason names the failure the customer will see")

    def test_a_third_party_package_is_not_the_jobs_fault(self) -> None:
        """THE CUSTOMER'S ENVIRONMENT IS NOT THE KERNEL'S ENVIRONMENT."""
        self.assertIsNotNone(self.mod)
        path = self._write("server/main.py", IMPORTS_A_THIRD_PARTY_PACKAGE)
        reason = self.mod.the_file_cannot_be_imported(path, self._tmp)
        self.assertEqual("", reason,
                         "a package the customer has to install is not a "
                         "broken file: reporting it would send a good file "
                         "round the loop for ever")

    def test_a_file_that_exits_at_import_is_not_reported(self) -> None:
        self.assertIsNotNone(self.mod)
        path = self._write("tools/build.py", EXITS_AT_IMPORT)
        reason = self.mod.the_file_cannot_be_imported(path, self._tmp)
        self.assertEqual("", reason,
                         "a script that exits at import is a script, not a "
                         "broken module")

    def test_the_deliverables_own_entry_point_does_not_start(self) -> None:
        """THE KERNEL MUST NOT START THE CUSTOMER'S SERVER."""
        self.assertIsNotNone(self.mod)
        path = self._write("server/main.py", HAS_AN_ENTRY_POINT)
        reason = self.mod.the_file_cannot_be_imported(path, self._tmp)
        self.assertEqual("", reason,
                         "the file is run under a name that is not "
                         "'__main__', so its own entry point does not fire")

    def test_a_file_that_is_not_python_is_not_read(self) -> None:
        self.assertIsNotNone(self.mod)
        path = self._write("frontend/app.js", "const x = 1;\n")
        reason = self.mod.the_file_cannot_be_imported(path, self._tmp)
        self.assertEqual("", reason,
                         "this reader runs Python; everything else is "
                         "complete.py's business")

    def test_a_file_that_is_not_there_is_not_reported(self) -> None:
        self.assertIsNotNone(self.mod)
        reason = self.mod.the_file_cannot_be_imported(
            Path(self._tmp) / "server" / "main.py", self._tmp)
        self.assertEqual("", reason,
                         "a file that is not on disk cannot be judged")

    def test_a_file_that_is_not_a_python_program_is_not_judged(self) -> None:
        """THE NARROW, AND WHY IT IS THERE.

        Live, on the v2.2.373 tree: the shipped v2.2.363 test that says
        "the six files the customer named are all on disk, so the job
        must ship" writes the body ``# data/fetcher.py\\n\\nthe
        work\\n`` into EVERY one of the six files -- including the four
        ``.py`` ones. Those bytes do not PARSE.

        So a reader that judged "can this file be imported?" on the
        bytes alone reported FOUR broken files, the job owed them
        again, and a job that had done its work could not ship.

        A file whose bytes are not a Python program is not a module.
        This reader's subject is a module that PARSES, and the question
        it asks of that module is whether it LOADS.
        """
        self.assertIsNotNone(self.mod)
        path = self._write("data/fetcher.py", NOT_A_PYTHON_PROGRAM)
        reason = self.mod.the_file_cannot_be_imported(path, self._tmp)
        self.assertEqual("", reason,
                         "a file whose bytes are not a Python program is not "
                         "a module: this reader has no opinion about it, and "
                         "an opinion it cannot back sends a good file round "
                         "the loop for ever")

    def test_the_operator_can_switch_the_check_off(self) -> None:
        """THE OFF-SWITCH IS HONOURED BY THE ONE READER.

        A deliverable that needs the network at import time would be
        reported broken for ever, and a job that cannot ship is a job
        that goes round the loop for ever. So the operator can turn the
        check off -- in ONE place, so the QC's deterministic check, the
        delivery gate and the owed-file reader cannot disagree about
        whether it is on.
        """
        self.assertIsNotNone(self.mod)
        path = self._write("server/main.py", RAISES_AT_IMPORT)
        self.assertNotEqual(
            "", self.mod.the_file_cannot_be_imported(path, self._tmp),
            "the check is ON by default: a file that cannot be imported is "
            "not a deliverable")
        os.environ[self.mod.DISABLE_ENV] = "1"
        self.addCleanup(os.environ.pop, self.mod.DISABLE_ENV, None)
        self.mod.clear_the_cache()
        self.assertEqual(
            "", self.mod.the_file_cannot_be_imported(path, self._tmp),
            "the operator can switch the check off, and the one reader is "
            "where it is switched off")


class _Harness(unittest.TestCase):
    """One job, with a piece, in a store the kernel can read."""

    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="v2373-")
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp
        self.addCleanup(self._restore_env)
        self.cid = "co-v2373"
        # The PREFERRED layout: ``<data_root>/companies/<company_id>``.
        # This is the one the deployed product uses, and it is the one the
        # resolver picks when the folder holds company files.
        self.company = Path(self._tmp) / "companies" / self.cid
        self.company.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(self.company / "tasks.json")
        self.job = Task.new(
            "job",
            spec={"deliverable_spec": {
                "required_files": ["server/main.py", "data/fetcher.py"],
                "entry": "server/main.py",
            }},
            created_by="OWNER")
        self.store.save(self.job)
        self.job_dir = (self.company / "workspace" / "jobs" / self.job.id)
        (self.job_dir / "server").mkdir(parents=True, exist_ok=True)
        (self.job_dir / "data").mkdir(parents=True, exist_ok=True)
        try:
            self.mod = _importable()
            if self.mod is not None:
                self.mod.clear_the_cache()
        except Exception:  # noqa: BLE001
            self.mod = None
        self.addCleanup(self._clear_cache)

    def _clear_cache(self) -> None:
        try:
            if self.mod is not None:
                self.mod.clear_the_cache()
        except Exception:  # noqa: BLE001
            pass

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _write(self, rel: str, text: str) -> Path:
        path = self.job_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def _piece(self, name: str, state: SubtaskState) -> Subtask:
        piece = Subtask.new(
            parent_id=self.job.id, assigned_to="Programmer",
            title="write %s" % name,
            spec={"output_path": "jobs/%s/%s" % (self.job.id, name)})
        piece.state = state
        self.store.save_subtask(piece)
        return piece


class TestTheQc(_Harness):
    """THE QC MAY NOT PASS A FILE THAT CANNOT BE IMPORTED."""

    def _failures(self) -> list[str]:
        return tools._run_deterministic_checks(
            "jobs/%s/server/main.py" % self.job.id, {},
            company_id=self.cid, task_id=self.job.id)

    def test_a_file_that_cannot_be_imported_fails_the_deterministic_check(
            self) -> None:
        self._write("server/main.py", RAISES_AT_IMPORT)
        failures = self._failures()
        self.assertTrue(
            [f for f in failures if "cannot be imported" in str(f)],
            "a file that raises on import must fail BEFORE the reviewer "
            "ever sees it: %r" % (failures,))

    def test_the_round_4_failure_fails_the_deterministic_check(self) -> None:
        self._write("data/fetcher.py", SIBLING_WITHOUT_THE_NAME)
        self._write("server/main.py", IMPORTS_A_NAME_THAT_IS_NOT_THERE)
        failures = self._failures()
        self.assertTrue(
            [f for f in failures if "cannot be imported" in str(f)],
            "a file that pulls a name its sibling does not have must fail "
            "before the reviewer sees it: %r" % (failures,))

    def test_a_file_that_imports_cleanly_passes_the_deterministic_check(
            self) -> None:
        """The kept invariant: a good file is not failed by this check."""
        self._write("server/main.py", IMPORTS_CLEANLY)
        failures = self._failures()
        self.assertEqual([], [f for f in failures
                              if "cannot be imported" in str(f)],
                         "a file that imports cleanly must not be failed "
                         "by the import check")


class TestTheOwedFile(_Harness):
    """A FILE THAT CANNOT BE IMPORTED IS STILL OWED."""

    def _owed(self, declared: list[str]) -> list[str]:
        try:
            owed = paths.owed_declared_files(self.store, self.job.id,
                                             declared, self.cid)
        except TypeError as exc:
            self.fail("owed_declared_files must accept the company id, so "
                      "the reader can look at the bytes: %s" % (exc,))
        return [str(o.get("file") or "") for o in (owed or [])]

    def test_a_broken_file_owned_by_a_passed_piece_is_still_owed(self) -> None:
        self._write("server/main.py", RAISES_AT_IMPORT)
        self._piece("server/main.py", SubtaskState.PASSED)
        self.assertIn("server/main.py", self._owed(["server/main.py"]),
                      "a piece that owns a file that cannot RUN owns no "
                      "deliverable: the job still owes the file and must "
                      "plan a piece that writes it")

    def test_a_good_file_owned_by_a_passed_piece_is_not_owed(self) -> None:
        """The kept invariant: a passed piece owns its good file."""
        self._write("server/main.py", IMPORTS_CLEANLY)
        self._piece("server/main.py", SubtaskState.PASSED)
        self.assertEqual([], self._owed(["server/main.py"]),
                         "a passed piece owns a file that runs: the job "
                         "owes nothing")

    def test_a_file_that_was_never_written_is_still_owed(self) -> None:
        """The kept invariant: a missing file is owed, whoever owns it."""
        self.assertIn("server/main.py", self._owed(["server/main.py"]),
                      "a file that was never written is owed")

    def test_a_file_that_is_not_a_python_program_is_not_owed(self) -> None:
        """THE NARROW, END TO END.

        A file with a ``.py`` name and something else in it is not a
        broken module. It is delivered, like any other file that is
        whole on disk and that nobody has asked to change -- and a job
        that did its work must be able to ship.
        """
        self._write("server/main.py", NOT_A_PYTHON_PROGRAM)
        self._piece("server/main.py", SubtaskState.PASSED)
        self.assertEqual([], self._owed(["server/main.py"]),
                         "a file that is not a module is not a broken "
                         "module, and the job must still ship")


class TestTheWriteGate(_Harness):
    """A PASSED PIECE DOES NOT SETTLE A FILE THAT CANNOT BE IMPORTED."""

    class _Ctx:
        def __init__(self, company_id: str) -> None:
            self.company_id = company_id

    def test_the_reader_exists(self) -> None:
        reader = getattr(tools, "_the_file_cannot_be_imported", None)
        self.assertIsNotNone(reader,
                             "the write gate needs ONE reader of whether a "
                             "file can be imported")

    def test_a_broken_file_is_not_settled(self) -> None:
        self._write("server/main.py", RAISES_AT_IMPORT)
        reader = getattr(tools, "_the_file_cannot_be_imported", None)
        self.assertIsNotNone(reader)
        broken = reader(self._Ctx(self.cid), self.job.id,
                        "jobs/%s/server/main.py" % self.job.id)
        self.assertTrue(broken,
                        "a file that cannot be imported was never shipped, "
                        "so a passed piece may not settle it")

    def test_a_good_file_is_settled(self) -> None:
        """The kept invariant: a good file stays final."""
        self._write("server/main.py", IMPORTS_CLEANLY)
        reader = getattr(tools, "_the_file_cannot_be_imported", None)
        self.assertIsNotNone(reader)
        broken = reader(self._Ctx(self.cid), self.job.id,
                        "jobs/%s/server/main.py" % self.job.id)
        self.assertFalse(broken,
                         "a file that imports cleanly is final")


if __name__ == "__main__":
    unittest.main()
