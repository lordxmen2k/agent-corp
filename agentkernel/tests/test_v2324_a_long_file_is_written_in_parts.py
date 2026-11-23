"""A FILE LONGER THAN ONE MESSAGE IS WRITTEN IN PARTS (v2.2.324).

Found LIVE, in the customer's own job (company ``b0882d0f5ac3``, job
``44c4247c-b201-4c5f-aa68-6a773cb85135``), measured on the deployed
v2.2.322 build on 2026-11-22.

WHAT HAPPENED
-------------

The customer named thirty files. Three of them are big:

    backend/src/routes.ts       96,478 bytes
    backend/src/worker.ts       47,021 bytes
    tests/e2e/flows.spec.ts     35,672 bytes

and every one of them failed, with the same words:

    hand-off on disk REFUSED for 44c4247c: the piece 7451d7d0 is a
    revision and the worker wrote nothing this turn, so the file at
    jobs/44c4247c-.../backend/src/routes.ts is the old one. Telling the
    worker to redo the work.

    hand-off on disk REFUSED and CAPPED for 44c4247c: the worker did not
    redo the work the QC asked for after 3 refusals ... failing the piece
    so the COO can re-plan it

WHY THE WORKER WROTE NOTHING
----------------------------

The kernel tells a worker that has not moved its file exactly what to do,
and it refuses every other tool first:

    piece file not written: refusing read_file for Copywriter (piece
    8b601ae2) -- the file is jobs/.../frontend/src/App.tsx and a read
    cannot produce it

    piece file not written: refusing run_python for Programmer (piece
    0da25e44) -- the file is .../tests/integration/api.test.ts and a
    script cannot produce it

So the ONLY way to satisfy the kernel is ``write_file`` with the WHOLE
file. And the note that says so says:

    Write it now: write_file(path="jobs/.../backend/src/routes.ts",
    content=...) with the finished file

-- one call, the whole file. A 96 KB file does not fit in one message.
The worker wrote it, the provider cut the answer off, the kernel refused
the cut-off write (v2.2.319), the worker tried again, and the piece died
after three refusals.

THE MECHANISM WAS ALREADY THERE
--------------------------------

``write_file`` takes an ``append`` flag, and its OWN description says:

    To write a file that is longer than one message can carry, write the
    first part with this tool and every part after it with append=true.

The note the kernel sends when the provider CUTS THE ANSWER OFF says it
too (v2.2.319). The note that asks the worker to REDO the reviewer's
rejected work -- the one the worker reads when it is about to write the
file -- did not say it, and neither did the piece's brief.

THE RULE
--------

**Every message that tells a worker to write a file says how to write a
file that does not fit in one message.** One sentence, one builder, in
every variant: the redo note with notes, the redo note without them, and
the piece's brief.

These tests fail on the old tree on the ASSERTION and not on an import.
"""

from __future__ import annotations

import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import agent as agent_mod  # noqa: E402
from agentkernel import paths as job_paths  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

NAME = "backend/src/routes.ts"


class TestTheSentenceThatSaysHowToWriteALongFile(unittest.TestCase):
    """One builder, so the two notes cannot disagree."""

    def test_the_builder_exists(self):
        builder = getattr(job_paths, "write_it_in_parts", None)
        self.assertIsNotNone(
            builder,
            "there is no builder for the sentence that says how to write a "
            "file that is longer than one message: every message that "
            "tells a worker to write a file must say it")
        text = builder("jobs/x/y.ts")
        self.assertIn("append=true", text,
                      "the sentence does not say how to append: %r" % text)
        self.assertIn("jobs/x/y.ts", text,
                      "the sentence does not name the path: %r" % text)

    def test_the_redo_note_says_it(self):
        """THE LIVE CASE: the note the worker reads when it is about to
        rewrite the file the reviewer rejected."""
        builder = getattr(job_paths, "write_it_in_parts", None)
        self.assertIsNotNone(
            builder,
            "there is no builder for the sentence that says how to write a "
            "long file")
        note = job_paths.revision_redo_note(
            "the reviewer said something", wrote_nothing=True,
            path="jobs/x/backend/src/routes.ts")
        self.assertIn("append=true", note,
                      "the redo note does not say how to write a file that "
                      "does not fit in one message: %r" % note)

    def test_the_redo_note_for_a_rejected_file_says_it(self):
        builder = getattr(job_paths, "write_it_in_parts", None)
        self.assertIsNotNone(
            builder,
            "there is no builder for the sentence that says how to write a "
            "long file")
        note = job_paths.revision_redo_note(
            "the reviewer said something", wrote_nothing=False,
            path="jobs/x/backend/src/routes.ts")
        self.assertIn("append=true", note,
                      "the redo note does not say how to write a file that "
                      "does not fit in one message: %r" % note)


class TestTheBriefSaysItToo(unittest.TestCase):
    """The piece's brief is the FIRST thing the worker reads."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self.tmp.name
        self.addCleanup(self._restore_env)
        self.cid = "co-v2324"
        self.root = Path(self.tmp.name) / "companies" / self.cid
        (self.root / "workspace" / "jobs").mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new(
            "LumiGreet",
            spec={"deliverable_spec": {
                "required_files": [NAME], "entry": NAME}},
            created_by="OWNER")
        self.store.save(self.task)
        self.rel = "jobs/%s/%s" % (self.task.id, NAME)
        path = job_paths.job_dir(self.cid, self.task.id) / NAME
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("export const routes = [];\n", encoding="utf-8")
        self.path = path

    def tearDown(self) -> None:
        try:
            self.tmp.cleanup()
        except Exception:  # noqa: BLE001
            pass

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _failed_piece(self, judged: bool) -> Subtask:
        sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="write %s" % NAME,
            spec={"output_path": self.rel})
        sub.state = SubtaskState.FAILED
        sub.last_verdict = "fail"
        if judged:
            sub.last_notes = ("FAIL -- the route table is missing the auth "
                              "guard: add it.")
            digest = hashlib.sha256(self.path.read_bytes()).hexdigest()
            sub.qc_file_hash = digest
            sub.qc_content_hash = digest
        else:
            # The reviewer never ruled on this file: no verdict, no notes.
            sub.last_notes = ""
            # v2.2.337. AND THE WORKER NEVER WROTE IT.
            #
            # The reader that decides what the job OWES reads the bytes
            # now: a file that is whole on disk and that nobody has
            # rejected is DELIVERED, so it is not planned again -- and
            # that is what stops the customer's job (44c4247c) from
            # reaching 1,391 pieces.
            #
            # So the case this fixture protects is the one that is still
            # OWED: the file was never written. The piece failed without
            # producing anything, so the file is not on disk.
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass
        self.store.save_subtask(sub)
        return sub

    def _briefs(self) -> list[str]:
        plan = agent_mod._replacement_rescue_plan(
            self.store, self.task.id, self.cid)
        return [str((it.get("spec") or {}).get("brief") or "")
                for it in (plan or [])]

    def test_the_brief_for_a_judged_file_says_it(self):
        self._failed_piece(judged=True)
        briefs = [b for b in self._briefs() if b]
        self.assertTrue(
            briefs,
            "the rescue plan produced no brief: the worker would be told "
            "nothing about the file it has to write")
        self.assertIn(
            "append=true", briefs[0],
            "the brief does not say how to write a file that is longer than "
            "one message: %r" % briefs[0])

    def test_the_brief_for_an_unjudged_file_says_it(self):
        """THE LIVE CASE: seventeen of the twenty running revisions carried
        NO feedback, and every one of them opened with that lie."""
        self._failed_piece(judged=False)
        briefs = [b for b in self._briefs() if b]
        self.assertTrue(
            briefs,
            "the rescue plan produced no brief: the worker would be told "
            "nothing about the file it has to write")
        self.assertIn(
            "append=true", briefs[0],
            "the brief does not say how to write a file that is longer than "
            "one message: %r" % briefs[0])

    def test_the_brief_still_says_what_is_true(self):
        """THE OLD CASE MUST NOT CHANGE: the brief names the path, names
        the action, and does not claim a rejection that did not happen."""
        self._failed_piece(judged=False)
        briefs = [b for b in self._briefs() if b]
        self.assertTrue(briefs, "the rescue plan produced no brief")
        brief = briefs[0]
        self.assertIn(self.rel, brief,
                      "the brief does not name the path: %r" % brief)
        self.assertIn("write_file", brief,
                      "the brief does not name the action: %r" % brief)
        self.assertIn("OWED", brief,
                      "the brief does not say the file is owed: %r" % brief)
        self.assertNotIn("REJECTED", brief,
                         "the brief claims a rejection that did not happen: "
                         "%r" % brief)


if __name__ == "__main__":
    unittest.main()
