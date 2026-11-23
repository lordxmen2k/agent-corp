"""A PIECE IS OWED A REWORK ONLY WHEN IT WAS REALLY REJECTED (v2.2.333).

Found LIVE in the customer's own job (company ``b0882d0f5ac3``, job
``44c4247c-b201-4c5f-aa68-6a773cb85135``), measured on the deployed
v2.2.332 build on 2026-11-22.

WHAT HAPPENED
-------------

The job could not ship. Seven FAILED pieces held it -- the ship gate
asks, for every failed piece, "is this rejection still owed?", and seven
times the answer was "yes".

**Six of the seven had never been rejected for anything.**

```
99396aae  README.md                     no verdict, no notes
f1f372e3  tests/e2e/flows.spec.ts       the verdict was about vite.config.ts
4757e0df  frontend/src/main.tsx         the verdict was about package-lock.json
78756d62  frontend/public/icons/icon-192.png   the notes say the file was REWRITTEN
3e3d2f6a  .github/workflows/deploy.yml  the notes say the file was REWRITTEN
30cdcdbd  backend/src/worker.ts          the notes are "null"
cfc72419  backend/src/scheduler.ts       there are no notes at all
```

Every one of those files was WHOLE on disk -- 36,825 B of README, 11,969
B of main.tsx, 11,211 B of a REAL 512x512 PNG, 19,085 B of deploy.yml,
47,021 B of worker.ts, 15,501 B of scheduler.ts -- and the PLANNER, the
reader that decides what the job owes, agreed: the only file the job
still owed was ``tests/e2e/flows.spec.ts``.

So the job had ONE file of real work to do and SEVEN pieces it would
never finish, and the two readers disagreed about what was owed. The
gate waited for seven pieces that the planner was never going to plan.

THE RULE
--------

A failed piece holds the job only when ALL of these are true:

1. the notes NAME A DEFECT;
2. the notes are ABOUT THAT PIECE'S OWN FILE;
3. the file on disk has not been rewritten since the notes were written;
   and
4. the file on disk is still the version that was rejected.

A real rejection of a real file still holds the job until the file is
rewritten. What stops holding the job is a rejection that was never
made, a rejection of a DIFFERENT file, and a rejection of a version that
is gone.

These tests fail on the old tree on the ASSERTION.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import bus  # noqa: E402
from agentkernel.paths import _STALE_NOTES_WARNING  # noqa: E402
from agentkernel.tools import _file_content_hash  # noqa: E402

CID = "co-v2333"
TID = "task0000000333"
FILE = "frontend/src/App.tsx"

#: A real finding about THIS file.
REAL = ("DEFECT: frontend/src/App.tsx does not close the component, "
        "so the build fails at the end of the file.")


class _Harness(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp.name
        self.addCleanup(self._restore_env)
        root = Path(self._tmp.name) / "companies" / "companies" / CID
        self.folder = root / "workspace" / "jobs" / TID
        self.folder.mkdir(parents=True, exist_ok=True)
        self.file = self.folder / FILE
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_text("export const App = 1;\n", encoding="utf-8")

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _piece(self, file_name: str = FILE, verdict: str = "",
               notes: str = "", qc_feedback: str = "",
               hash_: str = "") -> dict:
        return {
            "id": "p1",
            "parent_id": TID,
            "state": "failed",
            "assigned_to": "Programmer",
            "last_verdict": verdict,
            "last_notes": notes,
            "qc_file_hash": hash_,
            "deliverable_path": "jobs/%s/%s" % (TID, file_name),
            "spec": {"output_path": "jobs/%s/%s" % (TID, file_name),
                     "qc_feedback": qc_feedback},
        }

    def _hash_now(self, file_name: str = FILE) -> str:
        return _file_content_hash(CID, TID, "jobs/%s/%s" % (TID, file_name))

    def _owed(self, piece: dict) -> bool:
        return bus._failed_piece_is_still_owed(CID, TID, piece)


class TestTheLiveCases(_Harness):
    """v2.2.333. THE SIX REJECTIONS THAT WERE NEVER MADE."""

    def test_a_piece_with_no_verdict_and_no_notes_is_not_owed(self) -> None:
        """THE LIVE CASE. README.md, piece 99396aae."""
        self.assertFalse(
            self._owed(self._piece()),
            "a piece with no verdict and no notes was never rejected: "
            "there is no rejection to answer, so the job must not wait for "
            "one for ever")

    def test_a_rejection_of_another_file_is_not_owed(self) -> None:
        """THE LIVE CASE. tests/e2e/flows.spec.ts, piece f1f372e3."""
        verdict = ("FAIL -- 2 must-fix defects in the delivered file set "
                   "for job 44c4247c. (1) frontend/vite.config.ts DOES NOT "
                   "EXIST on disk -- the manifest names it but no file is "
                   "there. (2) frontend/public/icons/icon-512.png is 0 "
                   "bytes.")
        piece = self._piece(file_name="tests/e2e/flows.spec.ts",
                             verdict="fail", qc_feedback=verdict)
        self.assertFalse(
            self._owed(piece),
            "the verdict was about frontend/vite.config.ts and the PWA "
            "icons, NOT about this piece's file: a piece owns ONE file, "
            "so a rejection of another file is not this piece's rejection")

    def test_a_rejection_of_another_file_is_not_owed_even_with_a_hash(
            self) -> None:
        """THE LIVE CASE. frontend/src/main.tsx, piece 4757e0df."""
        verdict = ("FAIL -- the deliverable set contains no file matching "
                   "the required regenerated lockfile. The write to "
                   "jobs/%s/package-lock.json was refused by the harness."
                   % TID)
        piece = self._piece(verdict="fail", qc_feedback=verdict,
                            hash_=self._hash_now())
        self.assertFalse(
            self._owed(piece),
            "the verdict was about package-lock.json: the file on disk "
            "being the rejected one is not enough -- the rejection must "
            "be about THIS file")

    def test_a_stale_rejection_is_not_owed(self) -> None:
        """THE LIVE CASE. icon-192.png, piece 78756d62.

        The notes carry the kernel's own warning: the file on disk has
        been rewritten since the reviewer wrote them. The rejection is
        about a version that is gone.
        """
        stale = (_STALE_NOTES_WARNING
                 + "DEFECT: frontend/public/icons/icon-192.png is not a "
                   "real PNG: its bytes are not a PNG header.")
        piece = self._piece(file_name="frontend/public/icons/icon-192.png",
                             qc_feedback=stale)
        self.assertFalse(
            self._owed(piece),
            "the notes say the file on disk has been rewritten since the "
            "reviewer wrote them: the rejection is history, and it must "
            "not hold the job")

    def test_notes_that_say_null_are_not_a_rejection(self) -> None:
        """THE LIVE CASE. backend/src/worker.ts, piece 30cdcdbd."""
        piece = self._piece(file_name="backend/src/worker.ts",
                             notes="null")
        self.assertFalse(
            self._owed(piece),
            "'null' names no defect: nothing was rejected, so nothing is "
            "owed")

    def test_a_piece_with_no_notes_at_all_is_not_owed(self) -> None:
        """THE LIVE CASE. backend/src/scheduler.ts, piece cfc72419."""
        piece = self._piece(file_name="backend/src/scheduler.ts")
        self.assertFalse(
            self._owed(piece),
            "there are no notes at all: nothing was rejected, so nothing "
            "is owed")


class TestTheOldCasesStillHoldTheJob(_Harness):
    """v2.2.333. A REAL REJECTION STILL HOLDS THE JOB."""

    def test_a_real_rejection_of_this_file_is_still_owed(self) -> None:
        """THE OLD CASE. The gate never ships a job on a guess."""
        piece = self._piece(verdict="fail", notes=REAL,
                            hash_=self._hash_now())
        self.assertTrue(
            self._owed(piece),
            "the reviewer rejected THIS file, the notes name a defect in "
            "it, and the file on disk is still the one they rejected: the "
            "work is still owed")

    def test_a_real_rejection_with_no_hash_is_still_owed(self) -> None:
        """THE OLD CASE. The gate never ships on a guess."""
        piece = self._piece(verdict="fail", notes=REAL)
        self.assertTrue(
            self._owed(piece),
            "a piece with no recorded hash is still owed: the gate never "
            "ships a job on a guess")

    def test_a_piece_failed_by_the_deterministic_check_is_still_owed(
            self) -> None:
        """THE OLD CASE. It was not the reviewer who failed it."""
        piece = self._piece(verdict="", notes=REAL,
                            hash_="something")
        self.assertTrue(
            self._owed(piece),
            "a piece that failed for another reason -- the deterministic "
            "check, the budget, the COO -- is not a rejection of a file, "
            "and it still has to be dealt with")

    def test_a_missing_file_is_still_owed(self) -> None:
        """THE OLD CASE. A file that is gone is work that is owed."""
        self.file.unlink()
        piece = self._piece(verdict="fail", notes=REAL,
                            hash_="a-hash")
        self.assertTrue(
            self._owed(piece),
            "a file that is gone is work that is still owed")

    def test_a_rewritten_file_releases_the_job(self) -> None:
        """THE OLD CASE (v2.2.235). The work was done."""
        piece = self._piece(verdict="fail", notes=REAL,
                            hash_="a-hash-of-the-rejected-version")
        self.assertFalse(
            self._owed(piece),
            "the file on disk is not the version that was rejected: the "
            "work was done and the rejection is history")


class TestTheReaderIsOnePlace(_Harness):
    """v2.2.333. ONE reader of 'what was this piece rejected for'."""

    def test_the_reader_is_defined_once(self):
        import ast
        import io
        from agentkernel import bus as bus_mod
        source = io.open(bus_mod.__file__, encoding="utf-8").read()
        tree = ast.parse(source)
        counts: dict[str, int] = {}
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                counts[node.name] = counts.get(node.name, 0) + 1
        self.assertEqual(counts.get("_the_rejection_of_a_piece"), 1,
                         "the reader is defined %s times -- the second one "
                         "silently replaces the first"
                         % (counts.get("_the_rejection_of_a_piece"),))

    def test_the_reader_returns_the_notes_and_the_file(self):
        reader = getattr(bus, "_the_rejection_of_a_piece", None)
        self.assertIsNotNone(reader, "there is no reader")
        notes, name = reader(self._piece(notes=REAL), TID)
        self.assertEqual(name, FILE,
                         "the reader must answer with the JOB-relative "
                         "name: %r" % (name,))
        self.assertIn("does not close the component", notes,
                      "the reader must return the reviewer's notes")

    def test_the_reader_says_nothing_when_there_is_nothing(self):
        reader = getattr(bus, "_the_rejection_of_a_piece", None)
        self.assertIsNotNone(reader, "there is no reader")
        notes, _name = reader(self._piece(), TID)
        self.assertEqual(notes, "",
                         "a piece with no notes has no rejection")


class TestTheRefusalRuleMoves(unittest.TestCase):
    """v2.2.333. THE DEBT THE v2.2.332 RULE PRODUCED IS HISTORY.

    The v2.2.332 rule fixed the BRIEF. The same wrong notes still
    FAILED the piece, and the ship gate still held the job for it --
    which is the same debt, one layer up. The cap is NOT lost: it
    re-arms under the current rule, so a hand-over that is genuinely
    refused still ends the file's rework in a state.
    """

    def test_the_rule_is_not_the_one_that_produced_the_debt(self) -> None:
        from agentkernel import paths as job_paths
        rule = getattr(job_paths, "REVISION_REFUSAL_RULE", None)
        self.assertIsNotNone(rule, "there is no rule to read the debt under")
        self.assertNotEqual(
            str(rule), "v2.2.332",
            "the rule that produced the debt is still the CURRENT rule: "
            "the refusals it made were caused by notes about another file "
            "-- fixed by v2.2.333 -- so those files would stay exhausted "
            "and never be worked on again")

    def test_a_mark_under_the_old_rule_is_history(self) -> None:
        from agentkernel import paths as job_paths
        reader = getattr(job_paths, "piece_is_exhausted", None)
        self.assertIsNotNone(reader, "there is no reader for the cap")
        self.assertFalse(
            reader({"notes": [{"kind": "revision_exhausted",
                                "rule": "v2.2.332"}]}),
            "the mark was made by a rule whose refusals were caused by a "
            "brief about another file: the file must be worked on again")

    def test_a_mark_under_the_current_rule_is_still_the_cap(self) -> None:
        """THE OLD CASE. The cap still ends the file's rework."""
        from agentkernel import paths as job_paths
        rule = getattr(job_paths, "REVISION_REFUSAL_RULE", None)
        self.assertIsNotNone(rule, "there is no rule to read the mark under")
        reader = getattr(job_paths, "piece_is_exhausted", None)
        self.assertIsNotNone(reader, "there is no reader for the cap")
        self.assertTrue(
            reader({"notes": [{"kind": "revision_exhausted",
                                "rule": str(rule)}]}),
            "the cap must still end the file's rework: the job ends with "
            "the file named instead of looping")


if __name__ == "__main__":
    unittest.main()
