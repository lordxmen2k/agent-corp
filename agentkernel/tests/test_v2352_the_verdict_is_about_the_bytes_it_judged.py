"""v2.2.352 -- A VERDICT IS ABOUT THE BYTES IT JUDGED, AND A PIECE THAT
CANNOT PROGRESS MUST END.

THE SIX DEADLOCKS, IN ONE BATCH
-------------------------------

The measurement of the nine-brief ladder on the v2.2.351 build found
that SIMPLE completes (ridgeline-standfirst, 1.000, three minutes) and
that MEDIUM and HARD do not. The on-disk evidence named six defects,
and this release fixes all of them at once.

1. A VERDICT IS NOT ATOMIC. ``_record_qc_verdict`` wrote the notes the
   reviewer produced and the hash of a LATER read of the file. Two
   reads, one verdict -- so the record could describe bytes the
   reviewer never saw. The hand-over gate then compared the file with
   itself, called every rewrite a no-op and told the worker it had
   changed nothing. Live proof -- the Bolt brand-voice job (18b30851):
   the verdict said "byte-identical to the version QC already rejected"
   (7,039 bytes) while the hash the SAME verdict recorded was the
   12,513-byte file on disk. The piece failed three times and the job
   died on the re-plan cap.

2. THE PIN MOVES A PIECE OFF ITS OWN FILE. ``_pin_deliverable_filename``
   writes the job's ENTRY file onto every final piece. A revision is a
   final piece often enough, and a revision owns the file of the piece
   it revises. Live proof -- the NimbusDesk job (f7ae2aff): "Revise
   NimbusDesk stylesheet" was handed the HTML, the CSS was never fixed,
   and the job made three revisions of a file nobody was working on.

3. THE INHERITANCE RUNS AFTER THE PIN. ``_inherit_the_replaced_piece_path``
   only fills an EMPTY path, so when the pin ran first the revision
   inherited nothing and kept the wrong file.

4. A LOST REVIEW IS INVISIBLE. The stall detector's ``qc_review``
   branch asked for a ``deliverable_path`` before it counted a piece in
   ``in_qc``, and the branch ended in ``continue`` -- so a piece the
   reviewer was given without a path was invisible to the whole
   detector. Live proof -- the Beacon & Form job (6fc6d094) sat in
   qc_review for 55 minutes: the delivery gate said "a subtask QC has
   not ruled on yet", the re-plan ask said "1 piece(s) still working",
   and the runner gave up.

5. THE RE-PLAN ASK WAITS FOR A PIECE NOBODY IS WORKING ON. A piece in
   ``in_qc`` is a review that is OWED, not a worker writing a file, and
   a review owed for longer than the stall window is a review that is
   LOST. Waiting for it is waiting for ever, and the job's only escape
   was behind that wait.

6. A MARKUP TOKEN IS NOT AN UNFILLED FIELD. The banned-phrase check
   failed a stylesheet for styling ``::placeholder`` and a form for
   ``placeholder="Acme Support"``. Live proof -- the NimbusDesk job:
   the stylesheet's piece was auto-failed for "contains banned phrase:
   'placeholder'" and the file was correct.

These tests fail on the tree BEFORE this release, on ASSERTIONS: every
one of them asks for a fact the old code did not have.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


class _StubState:
    def __init__(self) -> None:
        self.calls: list = []


class _JobCase(unittest.TestCase):
    """A job whose brief declares a three-file set with an entry point."""

    FILES = ("index.html", "app.css", "app.js")

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        self._old_stall = os.environ.get("AGENT_STALL_SECONDS")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        # A short stall window, so the tests do not have to wait for the
        # real one (which is derived from the turn budget).
        os.environ["AGENT_STALL_SECONDS"] = "30"
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new(
            "job",
            spec={
                "brief": "build the three-file offline checker",
                "deliverable_spec": {
                    "required_files": list(self.FILES),
                    "entry": "index.html",
                },
            },
            created_by="test")
        self.store.save(self.task)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus._company_id = "c1"
        self.ctx = ToolContext(
            role="COO", company_id="c1", bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=None)

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        self.tmp.cleanup()
        for name, old in (("AGENT_CORP_DATA", self._old_env),
                          ("AGENT_STALL_SECONDS", self._old_stall)):
            if old is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = old

    # -- helpers ---------------------------------------------------------

    def _plan(self, subtasks: list) -> dict:
        from agentkernel.tools import _submit_plan
        return asyncio.new_event_loop().run_until_complete(
            _submit_plan.fn({"task_id": self.task.id, "subtasks": subtasks},
                            self.ctx))

    def _piece(self, title: str, role: str, name: str,
               final: bool = False) -> dict:
        return {
            "title": title,
            "assigned_to": role,
            "final": final,
            "spec": {
                "brief": "write %s" % name,
                "assignment": "write %s" % name,
                "output_path": "jobs/%s/%s" % (self.task.id, name),
            },
        }


class TestTheVerdictIsAboutTheBytesItJudged(_JobCase):
    """DEFECT 1 -- a verdict is ATOMIC: one read, one verdict."""

    def _show_the_reviewer(self, piece: Subtask, rel: str) -> None:
        """The ONE builder of the reviewer's view."""
        from agentkernel.tools import _ReviewCtx, attach_review_input
        rctx = _ReviewCtx("c1", self.task.id, piece.id, self.bus, self.store)
        body = {"deliverable_path": rel}
        attach_review_input(rctx, body, piece, self.task.id)

    def _rule(self, piece: Subtask, rel: str) -> None:
        from agentkernel.tools import _record_qc_verdict
        ctx = ToolContext(
            role="QC", company_id="c1", bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=piece.id)
        asyncio.new_event_loop().run_until_complete(
            _record_qc_verdict(
                piece, "fail",
                "the deliverable at %s does not carry the three voice "
                "examples the brief asks for" % rel,
                rel, ctx))

    def _rejected_piece_with_a_file(self) -> tuple[Subtask, Subtask, str, str]:
        """The live shape: a piece the reviewer rejected, and its revision.

        The file is rewritten BETWEEN the review request and the verdict,
        which is what the live job did: the reviewer saw one version and
        the record was made against another.
        """
        rel = "jobs/%s/brand-voice.md" % self.task.id
        path = self.root / "companies" / "c1" / "workspace" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# Brand voice\n\nThe first version.\n",
                        encoding="utf-8")
        judged = hashlib.sha256(path.read_bytes()).hexdigest()
        old = Subtask.new(
            parent_id=self.task.id, assigned_to="Copywriter",
            title="the brand voice",
            spec={"output_path": rel, "brief": "Write the brand voice."},
            final=False)
        old.state = SubtaskState.RUNNING
        self.store.save_subtask(old)
        self._show_the_reviewer(old, rel)
        # The worker rewrites the file BEFORE the verdict lands.
        path.write_text("# Brand voice\n\nThe rewritten version, longer.\n",
                        encoding="utf-8")
        self._rule(old, rel)
        # The revision: it OWNS THE SAME FILE and carries the notes.
        rev = Subtask.new(
            parent_id=self.task.id, assigned_to="Copywriter",
            title="the brand voice (revision)",
            spec={"output_path": rel, "revision_of": old.id,
                  "qc_feedback": "the file at %s is missing the three voice "
                                 "examples the brief asks for" % rel},
            final=False)
        rev.last_notes = ("the file at %s is missing the three voice "
                          "examples the brief asks for" % rel)
        rev.state = SubtaskState.RUNNING
        self.store.save_subtask(rev)
        return old, rev, rel, judged

    def test_the_reviewers_bytes_are_recorded_when_the_reviewer_is_shown_them(self):
        """THE FIX. The bytes the reviewer is shown are hashed."""
        piece, _rev, rel, digest = self._rejected_piece_with_a_file()
        recorded = getattr(piece, "qc_judged_file_hash", "")
        self.assertTrue(
            recorded,
            "the kernel showed the reviewer a file and recorded NO hash of "
            "the bytes it showed it: the verdict cannot say what it judged")
        self.assertEqual(digest, recorded,
                         "the recorded hash is not the hash of the file the "
                         "reviewer was shown")

    def test_the_verdict_records_the_hash_of_the_judged_bytes(self):
        """THE FIX. The verdict carries the hash of what it judged.

        This is the assertion that fails on the old tree: the old code
        re-read the file at record time, so the verdict described a
        version the reviewer never saw.
        """
        old, _rev, _rel, digest = self._rejected_piece_with_a_file()
        self.assertEqual(
            digest, old.qc_file_hash,
            "the verdict recorded the hash of a LATER read of the file, so "
            "the record describes bytes the reviewer never saw")

    def test_a_rewritten_file_is_not_the_rejected_version(self):
        """THE PAYOFF. The hand-over gate stops refusing good work.

        On the old tree the rejected piece recorded the hash of the
        CURRENT file, so the gate compared the file with itself, called
        it the rejected version and refused to hand over a correct
        deliverable.
        """
        from agentkernel.tools import rejected_bytes_on_disk
        _old, rev, rel, _digest = self._rejected_piece_with_a_file()
        answer = rejected_bytes_on_disk(self.store, "c1", self.task.id,
                                        rev, rel)
        self.assertEqual(
            "", answer,
            "the file on disk was rewritten and the gate still calls it the "
            "version the QC rejected: the job can never hand it over")


class TestThePinDoesNotMoveAPieceOffItsFile(_JobCase):
    """DEFECTS 2 and 3 -- the pin and the inheritance."""

    def test_a_revision_keeps_the_file_of_the_piece_it_revises(self):
        """THE FIX. A revision rewrites the file it revises.

        Live proof -- the NimbusDesk job (f7ae2aff): the CSS piece
        failed, the plan made a revision of it and marked it final, and
        the pin moved the revision onto the job's ENTRY file.
        """
        from agentkernel.tools import _pin_deliverable_filename
        css_path = "jobs/%s/app.css" % self.task.id
        spec = {"output_path": css_path, "revision_of": "some-piece"}
        out = _pin_deliverable_filename(
            spec, self.store.get(self.task.id), self.task.id, True)
        self.assertEqual(
            css_path, str(out.get("output_path") or ""),
            "the pin moved a revision off the file it revises and onto the "
            "job's entry file: the worker is asked to revise the stylesheet "
            "and handed the HTML")

    def test_a_piece_that_owns_a_file_of_the_set_keeps_it(self):
        """THE FIX. The pin is for a piece that owns NOTHING declared."""
        from agentkernel.tools import _pin_deliverable_filename
        css_path = "jobs/%s/app.css" % self.task.id
        spec = {"output_path": css_path}
        out = _pin_deliverable_filename(
            spec, self.store.get(self.task.id), self.task.id, True)
        self.assertEqual(
            css_path, str(out.get("output_path") or ""),
            "the pin moved a piece off a file of the job's own set and onto "
            "the entry file")

    def test_the_plan_gives_a_revision_the_file_of_the_piece_it_revises(self):
        """THE FIX, end to end: the plan creates the revision.

        The old order (pin, then inherit) wrote the entry onto the
        revision and the inheritance, which only fills an EMPTY path,
        left it there.
        """
        self._plan([
            self._piece("Build the page markup", "Programmer", "index.html"),
            self._piece("Build the stylesheet", "Programmer", "app.css"),
            self._piece("Build the behaviour", "Programmer", "app.js"),
        ])
        pieces = list(self.store.all_subtasks(parent_id=self.task.id))
        css = [p for p in pieces if "app.css" in str(
            p.spec.get("output_path") or "")]
        self.assertTrue(css, "the stylesheet piece was never created")
        css = css[0]
        css.state = SubtaskState.FAILED
        css.last_verdict = "fail"
        self.store.save_subtask(css)
        # The plan replaces the stylesheet with a revision of it.
        self._plan([{
            "title": "Revise the stylesheet",
            "assigned_to": "Programmer",
            "final": True,
            "spec": {
                "brief": "fix the palette",
                "assignment": "fix the palette",
                "output_path": "jobs/%s/app.css" % self.task.id,
                "revision_of": css.id,
            },
        }])
        made = [p for p in self.store.all_subtasks(parent_id=self.task.id)
                if str(p.spec.get("revision_of") or "") == css.id]
        self.assertTrue(made, "the revision was never created")
        self.assertEqual(
            "jobs/%s/app.css" % self.task.id,
            str(made[0].spec.get("output_path") or ""),
            "the revision was created owning the job's entry file instead of "
            "the file it revises: the worker was asked to revise the "
            "stylesheet and handed the HTML")


    def test_a_revision_ignores_the_wrong_file_the_plan_named(self):
        """THE FIX. The plan does not get to rename the file a revision owns.

        Live proof -- the NimbusDesk job (f7ae2aff): the revision of the
        stylesheet carried the job's entry file, so the worker was asked
        to revise the stylesheet and handed the HTML.
        """
        from agentkernel.tools import _inherit_the_replaced_piece_path
        css_path = "jobs/%s/app.css" % self.task.id
        old = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="the stylesheet",
            spec={"output_path": css_path, "brief": "write the stylesheet"},
            final=False)
        old.state = SubtaskState.FAILED
        old.last_verdict = "fail"
        self.store.save_subtask(old)
        spec = {"output_path": "jobs/%s/index.html" % self.task.id,
                "revision_of": old.id}
        out = _inherit_the_replaced_piece_path(self.ctx, self.task.id, spec)
        self.assertEqual(
            css_path, str(out.get("output_path") or ""),
            "the revision took the file the plan named for it instead of "
            "the file of the piece it revises: the worker was asked to "
            "revise the stylesheet and handed the HTML")


class TestTheStallDetectorSeesThePieceThatCannotProgress(unittest.TestCase):
    """DEFECT 4 -- a lost review and a piece nobody picked up."""

    def _task(self) -> dict:
        return {
            "id": "job-1",
            "state": "qc_review",
            "created_at": 0.0,
            "updated_at": 0.0,
            "history": [{"to": "qc_review", "at": time.time() - 600.0}],
        }

    def test_a_review_in_progress_without_a_file_is_a_stall(self):
        """THE FIX. A piece in ``in_qc`` is a review, with or without a path.

        Live proof -- the Beacon & Form job (6fc6d094): the piece was
        invisible to the detector, so the job sat in qc_review for 55
        minutes with every gate closed.
        """
        from agentkernel.stall import stalled_tasks
        subs = [{
            "id": "p1", "parent_id": "job-1", "state": "in_qc",
            "deliverable_path": "", "assigned_to": "Programmer",
            "created_at": time.time() - 600.0,
            "updated_at": time.time() - 600.0,
        }]
        out = stalled_tasks([self._task()], subs, now=time.time(),
                            stall_seconds=30.0)
        self.assertTrue(
            out,
            "a piece that has been in review for ten minutes is invisible to "
            "the stall detector: the job waits for a verdict nobody is "
            "going to give")
        self.assertEqual("QC", out[0]["role"])

    def test_a_piece_nobody_picked_up_is_a_stall(self):
        """THE FIX. A READY piece in the qc_review phase is a stall too.

        Live proof -- the same job: its last piece sat in ``ready`` with
        no path and no verdict, and nothing was ever going to pick it up.
        """
        from agentkernel.stall import stalled_tasks
        subs = [{
            "id": "p2", "parent_id": "job-1", "state": "ready",
            "deliverable_path": "", "assigned_to": "Programmer",
            "depends_on": [],
            "created_at": time.time() - 600.0,
            "updated_at": time.time() - 600.0,
        }]
        out = stalled_tasks([self._task()], subs, now=time.time(),
                            stall_seconds=30.0)
        self.assertTrue(
            out,
            "a piece that was planned, dispatched and never picked up is "
            "invisible to the stall detector in the qc_review phase: the job "
            "can neither ship nor fail")


class TestTheReplanAskDoesNotWaitForALostReview(unittest.TestCase):
    """DEFECT 5 -- the re-plan ask must not wait for ever."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self._old_stall = os.environ.get("AGENT_STALL_SECONDS")
        os.environ["AGENT_STALL_SECONDS"] = "30"
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.store = TaskStore(self.root / "tasks.json")
        self.bus.set_task_store(self.store)
        self.bus._task_lookup_fn = self.store.get
        self.bus._company_id = "c1"
        self.task = Task.new("the job", spec={"text": "Build the app."},
                             created_by="owner")
        self.task.state = TaskState.QUOTED
        self.store.save(self.task)
        self.published: list = []
        self.bus.publish = self._capture()
        self.failed = Subtask.new(
            self.task.id, "Programmer", "the migration",
            spec={"output_path": "jobs/%s/001.sql" % self.task.id,
                  "brief": "Write the migration."})
        self.failed.deliverable_path = "jobs/%s/001.sql" % self.task.id
        self.failed.state = SubtaskState.FAILED
        self.failed.last_notes = "the worker did not redo the work"
        self.store.save_subtask(self.failed)
        # A piece the reviewer was given ten minutes ago and never ruled
        # on: a LOST review, not work in progress.
        self.lost = Subtask.new(
            self.task.id, "Programmer", "the page",
            spec={"output_path": "jobs/%s/index.html" % self.task.id,
                  "brief": "Write the page."})
        self.lost.deliverable_path = "jobs/%s/index.html" % self.task.id
        self.lost.state = SubtaskState.IN_QC
        self.lost.created_at = time.time() - 600.0
        self.lost.updated_at = time.time() - 600.0
        self.store.save_subtask(self.lost)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.bus.close)

    def _capture(self):
        published = self.published

        async def _publish(msg):
            published.append(msg)
            return {"message_id": "m1"}
        return _publish

    def test_a_lost_review_does_not_block_the_replan(self):
        """THE FIX. The ask waits for work in progress, not for a lost review.

        Live proof -- the Beacon & Form job (6fc6d094): the gate said
        "1 piece(s) still working; the re-plan ask waits for them" for
        40 minutes, and the piece was a review nobody was going to give.
        """
        asked = asyncio.new_event_loop().run_until_complete(
            self.bus._request_a_replan_for_failed_pieces(self.task.id))
        self.assertTrue(
            asked,
            "the job has a failed piece and a review that was lost ten "
            "minutes ago: the COO must be asked to re-plan, and the ask is "
            "waiting for a verdict nobody is going to give")
        self.assertEqual(1, len(self.published))
        self.assertEqual("COO", self.published[0].to_role)


class TestAMarkupTokenIsNotAnUnfilledField(unittest.TestCase):
    """DEFECT 6 -- the word is banned for prose, not for markup."""

    def test_a_css_pseudo_element_is_not_a_banned_phrase(self):
        """THE FIX. ``::placeholder`` is a selector, not an empty field."""
        from agentkernel.drafts import check_text
        css = (":root { --ink: #101418; }\n"
               "input::placeholder { color: #6b7280; opacity: 1; }\n"
               "input:-ms-input-placeholder { color: #6b7280; }\n")
        failures = check_text(css, {"no_banned_phrases": ["placeholder"]})
        self.assertEqual(
            [], failures,
            "a stylesheet that styles ::placeholder was failed as an "
            "unfilled template: %s" % failures)

    def test_an_html_attribute_is_not_a_banned_phrase(self):
        """THE FIX. ``placeholder="Acme Support"`` is a filled field."""
        from agentkernel.drafts import check_text
        html = ('<label for="acct">Account name</label>\n'
                '<input id="acct" name="account" placeholder="Acme Support"'
                ' required>\n')
        failures = check_text(html, {"no_banned_phrases": ["placeholder"]})
        self.assertEqual(
            [], failures,
            "a form with a filled placeholder attribute was failed: %s"
            % failures)

    def test_the_word_in_prose_is_still_a_banned_phrase(self):
        """THE FIX MUST NOT WEAKEN THE RULE. Prose is still prose."""
        from agentkernel.drafts import check_text
        prose = "Put the placeholder text for the hero image here.\n"
        failures = check_text(prose, {"no_banned_phrases": ["placeholder"]})
        self.assertTrue(
            failures,
            "the word in prose is an unfilled field and the check must still "
            "fail it")

    def test_the_word_inside_a_tag_is_still_a_banned_phrase(self):
        """THE FIX MUST NOT WEAKEN THE RULE. A tag's TEXT is prose.

        ``<p>Lorem ipsum</p>`` is the visible prose of the page. The tag
        CLOSER is not a glue: a rule that reads it as one lets a page
        full of lorem ipsum through.
        """
        from agentkernel.drafts import check_text
        html = "<p>Lorem ipsum dolor sit amet</p>\n"
        failures = check_text(html, {"no_banned_phrases": ["lorem ipsum"]})
        self.assertTrue(
            failures,
            "the text inside a tag is prose and the check must still fail "
            "it: %s" % failures)


if __name__ == "__main__":
    unittest.main()
