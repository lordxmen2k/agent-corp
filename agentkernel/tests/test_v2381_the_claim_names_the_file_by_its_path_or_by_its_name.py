"""A CLAIM NAMES THE FILE BY ITS PATH OR BY ITS NAME (v2.2.381).

THE BUG (live, 2026-11-30, the Northwind Labs job 48f3ba8f).

The job declared six files::

    data/fetcher.py, server/main.py, frontend/index.html,
    frontend/styles.css, tests/test_fetcher.py, packaging/build.py

The customer's change was about ``server/main.py``, so the kernel built a
REVISION piece for that file. The piece's own brief says, word for word::

    The customer asked for a change in main.py. THAT is the file you write.

``paths.piece_is_a_packaging_piece`` decided that piece was the PACKAGER,
because it looked for the declared file's PATH ("server/main.py") inside
the ownership sentence, and the sentence names the file by its NAME
("main.py"). The path is not in the sentence, so NO declared file was
claimed, and the reader fell through to its other branch: "the claim names
a file-like thing, so this piece ships the package".

The consequence was not cosmetic. ``_replacement_output_path`` gives a
replacement piece the JOB FOLDER for a packaging piece, so the way out of
the failed revision was::

    The output_path each replacement MUST reuse is:
    ec25b572 -> jobs/48f3ba8f-e02f-4f17-9d46-4a391bb33de7/

-- a folder, not the file the customer asked about. The COO was told to
plan a piece that owns no file of the set.

And the SECOND claim in that same brief is the kernel's own sentence,
appended to EVERY piece::

    The kernel builds deliverable.zip and deliverable.zip.manifest.json
    itself, at delivery, from the files you write.

That sentence is file-like too, so it made the reader's answer true for
the wrong reason: the piece did not claim the archive, the KERNEL told it
not to.

THE RULE
--------
1. A claim names a declared file by its PATH or by its NAME.
2. THE KERNEL'S OWN WORDS ARE NOT THE PIECE'S CLAIM.
3. A file given to ANOTHER worker is not this piece's claim.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import paths  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

#: The customer's own words, word for word from the live job. The contract
#: is parsed out of this text.
CUSTOMER_TEXT = (
    "Build a stock dashboard web app. It must have: a Python data layer "
    "(data/fetcher.py) that pulls quotes from the Yahoo Finance API; a "
    "FastAPI server (server/main.py) that serves them; a browser front end "
    "(frontend/index.html) that draws a price chart; a static stylesheet "
    "(frontend/styles.css); a test suite (tests/test_fetcher.py) that "
    "checks the fetcher against recorded fixtures; and a packaging script "
    "(packaging/build.py) that produces the release archive."
)

DECLARED = [
    "data/fetcher.py",
    "server/main.py",
    "frontend/index.html",
    "frontend/styles.css",
    "tests/test_fetcher.py",
    "packaging/build.py",
]

#: The kernel's paragraph. It is appended to EVERY piece's brief.
KERNEL_PARAGRAPH = (
    "3. THE KERNEL BUILDS THE PACKAGE:\n"
    "\n"
    "   The kernel builds deliverable.zip and deliverable.zip.manifest.json "
    "itself, at delivery, from the files you write. Write ONLY the "
    "deliverable files named above. NEVER write a zip, an archive, a "
    "manifest, or a second copy of the files anywhere else."
)

#: The revision piece's own claim, word for word from the live job.
THE_CLAIM = (
    "   The customer asked for a change in main.py. THAT is the file you "
    "write. It is already on disk at the path above -- change it in place "
    "and write it back to the same path."
)

REVISION_SPEC = {
    "brief": THE_CLAIM + "\n\n" + KERNEL_PARAGRAPH,
    "output_path": "jobs/JOB/server/main.py",
}

#: The packaging piece, word for word from the customer's LumiGreet job.
PACKAGING_BRIEF = (
    "Rebuild the customer package from the ACTUAL tree on disk and prove "
    "it: (a) the deliverable.zip at the job root, (b) a regenerated "
    "deliverable.zip.manifest.json, (c) a short package report.\n\n"
    "Do not rewrite another piece's source file. If you find a defect in "
    "one (for example a non-YAML compose.yaml), list it with its path and "
    "what it should be -- defects are listed, not papered over."
)

PACKAGING_ASSIGNMENT = (
    "Rebuild and prove the customer package from the ACTUAL tree on disk, "
    "and hand over the proof.\n\n"
    "Deliverables you own (you may write these, and only these):\n"
    "- deliverable.zip at the job root (rebuilt from the real tree).\n"
    "- deliverable.zip.manifest.json at the job root (regenerated FROM the "
    "zip you just built).\n"
    "- a package report md at the job root.\n\n"
    "Your job is to assemble and verify, not to rewrite other people's "
    "files."
)

LUMIGREET_DECLARED = [
    "package.json",
    "README.md",
    "backend/src/server.ts",
    "compose.yaml",
]


class TestTheContractIsRead(unittest.TestCase):
    """The fixture has to be the live shape, or the test proves nothing."""

    def test_the_customer_text_declares_the_six_files(self) -> None:
        from agentkernel.brief import contract_for
        contract = contract_for({"text": CUSTOMER_TEXT}) or {}
        self.assertEqual(
            sorted(str(f) for f in (contract.get("required_files") or [])),
            sorted(DECLARED),
            "the fixture's declaration block does not parse into the six "
            "files, so the rest of this test would prove nothing")


class TestTheClaimNamesTheFile(unittest.TestCase):
    """v2.2.381 rule 1 -- the PATH or the NAME."""

    def test_the_claim_names_the_declared_file(self) -> None:
        claims = paths.piece_claimed_files(REVISION_SPEC, DECLARED)
        self.assertIn(
            "server/main.py", claims,
            "the claim says 'main.py' and the file is 'server/main.py': the "
            "claim names the file by its NAME, so the piece owns it. "
            "claims=%s" % claims)

    def test_the_revision_piece_is_not_the_packager(self) -> None:
        self.assertFalse(
            paths.piece_is_a_packaging_piece(REVISION_SPEC, DECLARED),
            "the piece claims main.py, which IS a file of the set, so it is "
            "not the piece that ships the package")

    def test_the_claim_by_full_path_still_names_the_file(self) -> None:
        spec = {"brief": "You own server/main.py for this job."}
        self.assertEqual(
            paths.piece_claimed_files(spec, DECLARED), ["server/main.py"])

    def test_a_file_given_to_another_worker_is_not_claimed(self) -> None:
        """v2.2.381 rule 3 -- and the v2.2.213 contract still holds."""
        spec = {"brief": "You own data/fetcher.py and server/main.py. "
                         "Another worker owns frontend/index.html."}
        self.assertEqual(
            sorted(paths.piece_claimed_files(spec, DECLARED)),
            ["data/fetcher.py", "server/main.py"])

    def test_a_mention_is_not_a_claim(self) -> None:
        spec = {"brief": "Write the runtime. It must serve the static "
                         "shell (frontend/index.html) and the JSON API."}
        self.assertEqual(paths.piece_claimed_files(spec, DECLARED), [])


class TestTheKernelsOwnWordsAreNotAClaim(unittest.TestCase):
    """v2.2.381 rule 2 -- the kernel's paragraph is appended to EVERY piece."""

    def test_the_kernels_paragraph_claims_nothing(self) -> None:
        spec = {"brief": KERNEL_PARAGRAPH}
        self.assertEqual(
            paths.piece_claimed_files(spec, DECLARED), [],
            "the kernel's own sentence is not the piece's claim")

    def test_a_piece_with_only_the_kernels_paragraph_is_not_the_packager(
            self) -> None:
        spec = {"brief": KERNEL_PARAGRAPH,
                "output_path": "jobs/JOB/server/main.py"}
        self.assertFalse(
            paths.piece_is_a_packaging_piece(spec, DECLARED),
            "the kernel tells every piece not to write the archive; that "
            "does not make every piece the packager")

    def test_the_packaging_piece_is_still_the_packager(self) -> None:
        """v2.2.302's contract must not break."""
        spec = {"brief": PACKAGING_BRIEF,
                "assignment": PACKAGING_ASSIGNMENT}
        self.assertTrue(
            paths.piece_is_a_packaging_piece(spec, LUMIGREET_DECLARED),
            "the piece that claims deliverable.zip and the manifest owns "
            "the PACKAGE, not a file of the set")


class TestTheReplacementOwnsTheFile(unittest.TestCase):
    """The live consequence: the way out names the FILE, not the folder."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.store = TaskStore(Path(self.tmp.name) / "tasks.json")
        self.task = Task.new(
            "Northwind Labs: the stock dashboard", spec={"text": CUSTOMER_TEXT},
            created_by="test")
        self.store.save(self.task)

    def _add_revision(self) -> Subtask:
        job = self.task.id
        spec = {
            "brief": THE_CLAIM + "\n\n" + KERNEL_PARAGRAPH,
            "output_path": "jobs/%s/server/main.py" % job,
        }
        sub = Subtask.new(job, "Engineer", "revise server/main.py", spec)
        sub.state = SubtaskState.FAILED
        self.store.save_subtask(sub)
        return sub

    def test_the_replacement_owns_the_file_the_customer_asked_about(self) -> None:
        self._add_revision()
        ways_out = paths.failed_piece_replacements(self.store, self.task.id)
        self.assertTrue(ways_out, "the failed revision owes a replacement")
        out = str(ways_out[0].get("output_path") or "")
        self.assertEqual(
            out, "jobs/%s/server/main.py" % self.task.id,
            "the replacement was handed the JOB FOLDER instead of the "
            "file: %s" % out)

    def test_the_owed_files_are_not_lost(self) -> None:
        """The file the failed revision owns is not OWED twice."""
        self._add_revision()
        owed = paths.owed_declared_files(self.store, self.task.id, DECLARED)
        names = [str(o.get("file") or "") for o in owed]
        self.assertNotIn(
            "server/main.py", names,
            "the failed revision owns the file, so it is not owed: %s" % names)


if __name__ == "__main__":
    unittest.main()
