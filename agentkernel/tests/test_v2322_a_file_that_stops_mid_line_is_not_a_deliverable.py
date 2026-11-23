"""A FILE THAT STOPS IN THE MIDDLE OF A LINE IS NOT A DELIVERABLE (v2.2.322).

Found LIVE on the customer's own job, measured on the deployed v2.2.321
build, 2026-11-22: the LumiGreet job
``44c4247c-b201-4c5f-aa68-6a773cb85135`` (Software Developer Corp
``b0882d0f5ac3``).

WHAT HAPPENED
-------------

The provider cut two of the thirty files the customer named off in the
middle of an expression. ``frontend/src/App.tsx`` ended at::

    value={token

and ``tests/e2e/flows.spec.ts`` ended at::

    const pwned = await page.evaluate(() => (window as unknown as Record<string,

The project's own typecheck reports six errors in the first and one in
the second. They are not deliverables; they are the first half of two files.

AND THE QC PASSED ONE OF THEM
-----------------------------

The measurement that matters is in the piece's own record. The file on
disk and the verdict agree, byte for byte::

    ON DISK  bytes=32815  sha256=4a22ac3aaa8a60dc417ec174f6b5a3551c8c7e228b8fc8a4b1ef3064d4b6fa22
    passed   id=1c40e6ae  qc_file_hash=4a22ac3aaa8a60dc417ec174f6b5a3551c8c7e228b8fc8a4b1ef3064d4b6fa22

So the QC judged the TRUNCATED bytes and passed them, and the kernel
recorded that verdict as final. The customer would have received a file
that does not compile, and the kernel had no opinion about it at all.

WHY NOTHING CAUGHT IT
---------------------

Because there is no check for it. ``static_check`` reads HTML and CSS;
``drafts`` reads prose and CSV; ``imagecheck`` reads pictures. A
TypeScript file is read by NONE of them. The model reviewer cannot
compile the file either, and a file that stops mid-expression reads like
a file that ends a little early.

THE RULE
--------

**A file that stops in the middle of a line is not a deliverable.** A
source file whose brackets do not balance does not parse, in any of the
languages the kernel ships, and a file that does not parse is not
something a customer can run.

THREE PLACES, ONE READER
------------------------

* the QC may not PASS a file that is not a whole file;
* a file that is not a whole file is still OWED, even when a piece owns
  it -- so a replacement piece is planned for it;
* a PASSED piece does not SETTLE a file that is not a whole file -- so
  the replacement piece is allowed to write it.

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

JOB = "44c4247c-b201-4c5f-aa68-6a773cb85135"

#: The real tail of the customer's ``frontend/src/App.tsx`` on the
#: deployed v2.2.321 build: the provider's answer stopped here.
APP_TAIL = (
    '        <input\n'
    '          id="join-token"\n'
    '          className="lg-input"\n'
    '          type="text"\n'
    '          autoComplete="off"\n'
    '          spellCheck={false}\n'
    '          value={token'
)

#: The real tail of the customer's ``tests/e2e/flows.spec.ts``.
FLOWS_TAIL = (
    "    const pwned = await page.evaluate(() => (window as "
    "unknown as Record<string,"
)

#: A complete file of the same kind: the rule must not fire on it.
WHOLE_APP = (
    "export default function App() {\n"
    "  return (\n"
    "    <div className=\"lg-shell\">\n"
    "      <input value={token} onChange={(e) => setToken(e.target.value)} />\n"
    "    </div>\n"
    "  );\n"
    "}\n"
)


def _complete():
    """The reader module, or None. NEVER a bare import.

    A test that fails on an IMPORT proves nothing about the fix, so the
    module is looked up at run time and the test fails on the ASSERTION.
    """
    try:
        return importlib.import_module("agentkernel.complete")
    except Exception:  # noqa: BLE001 -- the old tree has no such module
        return None


class TestTheReader(unittest.TestCase):
    """THE ONE READER OF "IS THIS A WHOLE FILE?"."""

    def setUp(self) -> None:
        self.mod = _complete()

    def test_the_reader_exists(self) -> None:
        self.assertIsNotNone(self.mod,
                             "the kernel needs ONE reader of whether a "
                             "source file is a whole file")

    def test_the_reader_has_the_entry_point(self) -> None:
        self.assertIsNotNone(self.mod)
        self.assertTrue(callable(getattr(self.mod, "incomplete_reason",
                                          None)),
                        "the reader answers 'is this text a whole file?'")

    def test_a_file_that_stops_mid_expression_is_not_whole(self) -> None:
        self.assertIsNotNone(self.mod)
        reason = self.mod.incomplete_reason(APP_TAIL, "App.tsx")
        self.assertTrue(reason,
                        "a file that ends at 'value={token' is not a whole "
                        "file: %r" % (reason,))

    def test_the_real_flows_tail_is_not_whole(self) -> None:
        self.assertIsNotNone(self.mod)
        reason = self.mod.incomplete_reason(FLOWS_TAIL, "flows.spec.ts")
        self.assertTrue(reason,
                        "the second truncated file is not a whole file "
                        "either: %r" % (reason,))

    def test_a_whole_file_is_whole(self) -> None:
        self.assertIsNotNone(self.mod)
        self.assertEqual("", self.mod.incomplete_reason(WHOLE_APP, "App.tsx"),
                         "a complete file is a whole file")

    def test_a_markdown_file_is_not_a_source_file(self) -> None:
        self.assertIsNotNone(self.mod)
        self.assertFalse(self.mod.is_source_file("README.md"),
                         "a markdown file has no brackets to count")
        self.assertFalse(self.mod.is_source_file("package.json"),
                         "a JSON file is read by the manifest check")
        self.assertTrue(self.mod.is_source_file("App.tsx"),
                        "a TypeScript file IS source")

    def test_a_file_the_reader_cannot_read_confidently_makes_no_claim(
            self) -> None:
        """An apostrophe in JSX text is not an unclosed quote."""
        self.assertIsNotNone(self.mod)
        text = ("export default function App() {\n"
                "  return <p>It's fine</p>;\n"
                "}\n")
        self.assertEqual("", self.mod.incomplete_reason(text, "App.tsx"),
                         "a reader that guesses sends a good file round the "
                         "loop for ever: it must say nothing instead")


class TestTheLanguage(unittest.TestCase):
    """THE SCANNER IS ABOUT THE LANGUAGE, NOT ABOUT THE TEXT.

    Every one of these was a false positive on this repository's own
    source, measured on 2026-11-22: ten files of 532 were reported as
    broken, and every report was the scanner's fault.
    """

    def setUp(self) -> None:
        self.mod = _complete()

    def test_a_python_floor_division_is_not_a_comment(self) -> None:
        self.assertIsNotNone(self.mod)
        text = ("x = len(words) // 2)\n"
                "y = max(1, len(other) // 3)\n")
        self.assertEqual("", self.mod.incomplete_reason(text, "a.py"),
                         "// is floor division in Python: a reader that "
                         "treats it as a comment swallows the closing "
                         "bracket and the file with it")

    def test_a_python_comment_with_an_apostrophe_is_whole(self) -> None:
        self.assertIsNotNone(self.mod)
        text = ("# don't do this (really)\n"
                "value = compute()\n")
        self.assertEqual("", self.mod.incomplete_reason(text, "a.py"),
                         "a '#' comment is a comment, apostrophe and all")

    def test_a_python_docstring_is_one_string(self) -> None:
        self.assertIsNotNone(self.mod)
        text = ('"""A helper (with a bracket) that does things."""\n'
                "def f():\n"
                "    return 1\n")
        self.assertEqual("", self.mod.incomplete_reason(text, "a.py"),
                         'a """ docstring is one string, not three')

    def test_a_jsx_closing_tag_is_not_a_regex(self) -> None:
        self.assertIsNotNone(self.mod)
        text = ("export default function App() {\n"
                "  return (\n"
                "    <p className=\"x\">\n"
                "      {props.message}\n"
                "    </p>\n"
                "  );\n"
                "}\n")
        self.assertEqual("", self.mod.incomplete_reason(text, "App.tsx"),
                         "</p> is a closing tag, not the start of a regex "
                         "literal")

    def test_a_self_closing_tag_is_not_a_regex(self) -> None:
        self.assertIsNotNone(self.mod)
        text = ("export default function App() {\n"
                "  return (\n"
                "    <input value={token} />\n"
                "  );\n"
                "}\n")
        self.assertEqual("", self.mod.incomplete_reason(text, "App.tsx"),
                         "/> closes a tag, it does not open a regex")

    def test_a_real_regex_literal_is_still_a_regex(self) -> None:
        self.assertIsNotNone(self.mod)
        text = ("const re = /\\{/;\n"
                "const ok = /[{}]/.test(s);\n")
        self.assertEqual("", self.mod.incomplete_reason(text, "a.ts"),
                         "a regex literal is one token: its brackets are "
                         "not the file's brackets")


class TestTheCorpus(unittest.TestCase):
    """NO FILE IN THIS REPOSITORY MAY BE REPORTED AS BROKEN.

    This is the evidence that the reader does not invent defects. It is
    the guard against the failure mode that matters: a reader that
    reports a good file as broken sends the job round the loop for ever.
    """

    def test_every_source_file_in_the_repository_is_whole(self) -> None:
        mod = _complete()
        self.assertIsNotNone(mod)
        roots = [REPO / "agentkernel" / "agentkernel",
                 REPO / "agentkernel" / "tests",
                 REPO / "control-plane",
                 REPO / "company-image",
                 REPO / "scripts"]
        claimed: list[str] = []
        scanned = 0
        for root in roots:
            if not root.is_dir():
                continue
            for path in sorted(root.rglob("*")):
                if not path.is_file() or not mod.is_source_file(path.name):
                    continue
                try:
                    text = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                scanned += 1
                reason = mod.incomplete_reason_for_content(text, path.name)
                if reason:
                    claimed.append("%s: %s"
                                    % (path.relative_to(REPO), reason))
        self.assertTrue(scanned > 100,
                        "the corpus is too small to be evidence: %d files"
                        % scanned)
        self.assertEqual([], claimed,
                         "the reader reported whole files as broken:\n%s"
                         % "\n".join(claimed[:20]))


class _Harness(unittest.TestCase):
    """One job, with a piece, in a store the kernel can read."""

    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="v2322-")
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp
        self.addCleanup(self._restore_env)
        self.cid = "co-v2322"
        self.company = Path(self._tmp) / "companies" / "companies" / self.cid
        self.company.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(self.company / "tasks.json")
        self.job = Task.new(
            "job",
            spec={"deliverable_spec": {
                "required_files": ["frontend/src/App.tsx"],
                "entry": "frontend/src/App.tsx",
            }},
            created_by="OWNER")
        self.store.save(self.job)
        self.job_dir = (self.company / "workspace" / "jobs" / self.job.id)
        (self.job_dir / "frontend" / "src").mkdir(parents=True, exist_ok=True)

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
    """THE QC MAY NOT PASS A FILE THAT IS NOT A WHOLE FILE."""

    def test_an_incomplete_file_fails_the_deterministic_check(self) -> None:
        self._write("frontend/src/App.tsx", APP_TAIL)
        failures = tools._run_deterministic_checks(
            "jobs/%s/frontend/src/App.tsx" % self.job.id, {},
            company_id=self.cid, task_id=self.job.id)
        self.assertTrue(failures,
                        "a file that stops mid-expression must fail before "
                        "the reviewer ever sees it")

    def test_a_whole_file_still_passes_the_deterministic_check(self) -> None:
        """The old case still works: a good file is not failed."""
        self._write("frontend/src/App.tsx", WHOLE_APP)
        failures = tools._run_deterministic_checks(
            "jobs/%s/frontend/src/App.tsx" % self.job.id, {},
            company_id=self.cid, task_id=self.job.id)
        self.assertEqual([], failures,
                         "a whole file must pass the check")


class TestTheOwedFile(_Harness):
    """A FILE THAT IS NOT A WHOLE FILE IS STILL OWED."""

    def _owed(self, declared: list[str]) -> list[str]:
        try:
            owed = paths.owed_declared_files(self.store, self.job.id,
                                             declared, self.cid)
        except TypeError as exc:
            self.fail("owed_declared_files must accept the company id, so "
                      "the reader can look at the bytes: %s" % (exc,))
        return [str(o.get("file") or "") for o in (owed or [])]

    def test_a_broken_file_owned_by_a_passed_piece_is_still_owed(self) -> None:
        self._write("frontend/src/App.tsx", APP_TAIL)
        self._piece("frontend/src/App.tsx", SubtaskState.PASSED)
        self.assertIn("frontend/src/App.tsx", self._owed(
            ["frontend/src/App.tsx"]),
            "a piece that owns a broken file owns no deliverable: the job "
            "still owes the file and must plan a piece that writes it")

    def test_a_whole_file_owned_by_a_passed_piece_is_not_owed(self) -> None:
        """The old case still works: a passed piece owns its file."""
        self._write("frontend/src/App.tsx", WHOLE_APP)
        self._piece("frontend/src/App.tsx", SubtaskState.PASSED)
        self.assertEqual([], self._owed(["frontend/src/App.tsx"]),
                         "a passed piece owns a whole file: the job owes "
                         "nothing")

    def test_a_file_that_was_never_written_is_still_owed(self) -> None:
        """v2.2.337. THE CASE THE NEW RULE STILL PROTECTS.

        The old case was "a whole file with no owner is still owed". That
        was the rule that made the customer's job (44c4247c) reach 1,391
        pieces: the file was WHOLE on disk, nobody had rejected it, and
        the plan was told to write it again -- for ever.

        So the case is re-based onto the one the new rule still protects:
        a file that was NEVER WRITTEN is owed, whoever owns it.
        """
        self.assertIn("frontend/src/App.tsx", self._owed(
            ["frontend/src/App.tsx"]),
            "a file that was never written is owed")

    def test_a_whole_file_with_no_owner_is_delivered(self) -> None:
        """v2.2.337. THE NARROWING, PINNED WHERE THE OLD CASE WAS.

        A file that is whole on disk and that nobody has rejected is
        DELIVERED, whoever owns it: the bytes are the deliverable and
        there is no work anybody asked for.
        """
        self._write("frontend/src/App.tsx", WHOLE_APP)
        self.assertNotIn("frontend/src/App.tsx", self._owed(
            ["frontend/src/App.tsx"]),
            "a whole file that nobody rejected is delivered, whoever owns "
            "it")


class TestTheWriteGate(_Harness):
    """A PASSED PIECE DOES NOT SETTLE A FILE THAT IS NOT A WHOLE FILE."""

    class _Ctx:
        def __init__(self, company_id: str) -> None:
            self.company_id = company_id

    def test_the_reader_exists(self) -> None:
        reader = getattr(tools, "_the_file_is_not_a_whole_file", None)
        self.assertIsNotNone(reader,
                             "the write gate needs ONE reader of whether a "
                             "file is a whole file")

    def test_a_broken_file_is_not_settled(self) -> None:
        self._write("frontend/src/App.tsx", APP_TAIL)
        reader = getattr(tools, "_the_file_is_not_a_whole_file", None)
        self.assertIsNotNone(reader)
        broken = reader(self._Ctx(self.cid), self.job.id,
                        "jobs/%s/frontend/src/App.tsx" % self.job.id)
        self.assertTrue(broken,
                        "a file that is not a whole file was never "
                        "shipped, so a passed piece may not settle it")

    def test_a_whole_file_is_settled(self) -> None:
        """The old case still works: a whole file stays final."""
        self._write("frontend/src/App.tsx", WHOLE_APP)
        reader = getattr(tools, "_the_file_is_not_a_whole_file", None)
        self.assertIsNotNone(reader)
        whole = reader(self._Ctx(self.cid), self.job.id,
                       "jobs/%s/frontend/src/App.tsx" % self.job.id)
        self.assertFalse(whole,
                         "a whole file that the QC passed is final")


if __name__ == "__main__":
    unittest.main()
