"""Regression tests: the deliverable that ships is the BEST draft.

v2.2.32. The pinned deliverable was "the file the worker wrote last", not
"the best draft produced so far". Write-once-per-turn did not protect it,
because a revision is a NEW turn. Live symptom on the verification run: a
19 003-byte draft that passed every deterministic check was replaced by an
887-byte draft that was missing required sections -- and the job shipped
the worse file.

The rules, in one place:

* a candidate that is STRICTLY WORSE than the draft on disk is refused and
  parked in a sidecar; the pinned file is not touched;
* a candidate that is not worse replaces it -- a TIE goes to the incoming
  draft, so a revision of equal quality still takes effect and the job
  cannot loop forever;
* a refused draft MAY be rewritten in the same turn, because the model was
  told exactly which checks failed;
* nothing is ever lost: the parked candidate and the replaced version both
  land in ``<job>/.revisions/``.
"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.drafts import compare, score_content  # noqa: E402
from agentkernel.task import Subtask, SubtaskState  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402

# The Designer role card: min_words 80, five required sections, and the
# banned phrases that must never ship.
CHECKS = {
    "file_exists": True,
    "min_words": 80,
    "required_sections": ["concept", "dimensions", "palette", "typography",
                          "on-asset text"],
    "no_banned_phrases": ["TODO", "FIXME", "placeholder", "TBD",
                          "lorem ipsum"],
}

GOOD = """# Asset specification

## Concept
A bold geometric mark built from three overlapping shapes.

## Dimensions
1200 x 1200 px, safe area 80 px, exported at 2x for retina displays.

## Palette
Primary #1B2A41, accent #F4B942, neutral #F7F7F5.

## Typography
Inter SemiBold for the headline, Inter Regular for the body copy.

## On-asset text
"Move with purpose" set on two lines, centred, in the primary colour.

""" + ("word " * 120)

BAD = "# Spec\n\nTODO: write the palette."  # no sections, too short


class _StubTasks:
    def __init__(self, subs=None):
        self._subs = {s.id: s for s in (subs or [])}

    def get_subtask(self, sid):
        return self._subs.get(sid)

    def all_subtasks(self, parent_id=None):
        subs = list(self._subs.values())
        if parent_id is not None:
            subs = [s for s in subs if s.parent_id == parent_id]
        return subs


class _StubState:
    def __init__(self) -> None:
        self.calls: list = []


class TestScoring(unittest.TestCase):
    def test_a_complete_draft_passes(self) -> None:
        s = score_content(GOOD, CHECKS, path="jobs/t-1/spec.md")
        self.assertTrue(s.ok, s.failures)
        self.assertEqual(s.failures, [])
        self.assertGreaterEqual(s.words, 80)
        self.assertEqual(s.sections_found, 5)

    def test_a_stub_draft_fails_with_reasons(self) -> None:
        s = score_content(BAD, CHECKS, path="jobs/t-1/spec.md")
        self.assertFalse(s.ok)
        self.assertTrue(s.failures)
        joined = " ".join(s.failures)
        self.assertIn("missing required section", joined)
        self.assertIn("banned phrase", joined)
        self.assertIn("word count", joined)

    def test_the_checks_agree_with_the_qc_path(self) -> None:
        """The scorer and the QC's deterministic check must not disagree."""
        from agentkernel.tools import _run_deterministic_checks
        tmp = tempfile.TemporaryDirectory()
        try:
            os.environ["AGENT_CORP_DATA"] = tmp.name
            company = "c-agree"
            ws = Path(tmp.name) / "companies" / company / "workspace"
            (ws / "jobs" / "t-1").mkdir(parents=True, exist_ok=True)
            target = ws / "jobs" / "t-1" / "spec.md"
            target.write_text(BAD, encoding="utf-8")
            failures = _run_deterministic_checks(
                "jobs/t-1/spec.md", CHECKS, company_id=company, task_id="t-1")
            scored = score_content(BAD, CHECKS, path="jobs/t-1/spec.md")
            self.assertEqual(bool(failures), not scored.ok)
        finally:
            tmp.cleanup()


class TestComparison(unittest.TestCase):
    def test_the_passing_draft_wins(self) -> None:
        good = score_content(GOOD, CHECKS, path="spec.md")
        bad = score_content(BAD, CHECKS, path="spec.md")
        self.assertGreater(compare(good, bad), 0)
        self.assertLess(compare(bad, good), 0)

    def test_a_tie_goes_to_the_incoming_draft(self) -> None:
        """A revision of equal quality must still take effect."""
        a = score_content(GOOD, CHECKS, path="spec.md")
        b = score_content(GOOD + "extra ", CHECKS, path="spec.md")
        # Both are contract-valid, so they tie -- the caller keeps the
        # incoming one, otherwise a revision could never replace the
        # draft QC rejected.
        self.assertEqual(compare(b, a), 0)

    def test_without_checks_the_longer_draft_wins(self) -> None:
        a = score_content("one two three", {}, path="spec.md")
        b = score_content("one", {}, path="spec.md")
        self.assertGreater(compare(a, b), 0)
        self.assertLess(compare(b, a), 0)


class TestKeepTheBest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self.tmp.name
        self.bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")
        self.written: set[str] = set()
        self.base = Path(self.tmp.name) / "companies" / "c1" / "workspace"

    def tearDown(self) -> None:
        self.bus.close()
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

    # -- helpers ---------------------------------------------------------

    def _make_task(self, revision: bool = False):
        """A task with one subtask; with ``revision=True`` the subtask is
        a revision of a sibling the QC already rejected."""
        old = Subtask.new("t-1", "Designer", "old spec",
                           {"output_path": "jobs/t-1/spec.md"})
        old.deliverable_path = "jobs/t-1/spec.md"
        old.state = SubtaskState.FAILED
        old.last_verdict = "fail"
        subs = [old]
        if revision:
            new = Subtask.new("t-1", "Designer", "revised spec",
                               {"output_path": "jobs/t-1/spec.md"})
            subs.append(new)
            current = new
        else:
            current = old
        self.tasks = _StubTasks(subs)
        self.ctx = ToolContext(
            role="Designer",
            company_id="c1",
            bus=self.bus,
            tasks=self.tasks,
            state=_StubState(),
            meter=None,
            current_task_id="t-1",
            current_subtask_id=current.id,
            turn_written_paths=self.written,
        )
        return current

    def _write(self, path: str, content: str):
        from agentkernel.tools import _write_file
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                _write_file.fn({"path": path, "content": content}, self.ctx))
        finally:
            loop.close()

    def _target(self) -> Path:
        return self.base / "jobs" / "t-1" / "spec.md"

    # -- tests -----------------------------------------------------------

    def test_a_worse_revision_keeps_the_pinned_file(self) -> None:
        """The regression: a good draft replaced by a bad one."""
        self._make_task(revision=True)
        # The first draft is on disk (a previous attempt in this turn).
        self._target().parent.mkdir(parents=True, exist_ok=True)
        self._target().write_text(GOOD, encoding="utf-8")
        out = self._write("jobs/t-1/spec.md", BAD)
        self.assertTrue(out.get("kept_existing"))
        kept = self._target().read_text(encoding="utf-8")
        self.assertIn("## Concept", kept)
        self.assertNotIn("TODO", kept)
        self.assertEqual(self.bus.crutch_counters["draft_kept_best"], 1)

    def test_the_refused_draft_is_parked_not_lost(self) -> None:
        self._make_task(revision=True)
        self._target().parent.mkdir(parents=True, exist_ok=True)
        self._target().write_text(GOOD, encoding="utf-8")
        out = self._write("jobs/t-1/spec.md", BAD)
        parked = Path(out["candidate_path"])
        self.assertTrue(parked.exists())
        self.assertIn("TODO", parked.read_text(encoding="utf-8"))
        # A sidecar is never a deliverable.
        self.assertIn(".revisions", parked.parts)

    def test_a_better_revision_replaces_the_pinned_file(self) -> None:
        self._make_task(revision=True)
        self._target().parent.mkdir(parents=True, exist_ok=True)
        self._target().write_text(BAD, encoding="utf-8")
        better = GOOD + "\n## Revision note\nThe palette now matches the brand guide.\n"
        out = self._write("jobs/t-1/spec.md", better)
        self.assertNotIn("kept_existing", out)
        self.assertIn("Revision note", self._target().read_text(encoding="utf-8"))
        # The replaced version is archived.
        archive = Path(out["previous_version"])
        self.assertTrue(archive.exists())
        self.assertIn("TODO", archive.read_text(encoding="utf-8"))

    def test_an_equal_revision_replaces_the_pinned_file(self) -> None:
        """Otherwise a revision could never replace what QC rejected."""
        self._make_task(revision=True)
        self._target().parent.mkdir(parents=True, exist_ok=True)
        self._target().write_text(GOOD, encoding="utf-8")
        out = self._write("jobs/t-1/spec.md", GOOD)
        self.assertNotIn("kept_existing", out)

    def test_a_refused_draft_may_be_rewritten_in_the_same_turn(self) -> None:
        self._make_task(revision=True)
        self._target().parent.mkdir(parents=True, exist_ok=True)
        self._target().write_text(GOOD, encoding="utf-8")
        self._write("jobs/t-1/spec.md", BAD)
        out = self._write("jobs/t-1/spec.md", GOOD + "\n## Fixed\nThe palette is now correct.\n")
        self.assertNotIn("kept_existing", out)
        self.assertIn("Fixed", self._target().read_text(encoding="utf-8"))

    def test_an_accepted_draft_may_not_be_rewritten(self) -> None:
        """The v2.2.9 rule still holds for a draft that WAS accepted."""
        self._make_task(revision=True)
        self._target().parent.mkdir(parents=True, exist_ok=True)
        self._target().write_text(BAD, encoding="utf-8")
        self._write("jobs/t-1/spec.md", GOOD)
        out = self._write("jobs/t-1/spec.md", "something else entirely")
        self.assertTrue(out.get("already_written"))
        self.assertIn("## Concept", self._target().read_text(encoding="utf-8"))

    def test_the_first_write_is_never_refused(self) -> None:
        """A job with a bad first draft still gets a deliverable."""
        self._make_task(revision=False)
        out = self._write("jobs/t-1/spec.md", BAD)
        self.assertNotIn("kept_existing", out)
        self.assertTrue(self._target().exists())

    def test_a_sibling_deliverable_does_not_gate_the_write(self) -> None:
        """One subtask must not be able to freeze another's deliverable."""
        a = Subtask.new("t-1", "Designer", "a", {"output_path": "jobs/t-1/a.md"})
        b = Subtask.new("t-1", "Designer", "b", {"output_path": "jobs/t-1/b.md"})
        a.deliverable_path = "jobs/t-1/a.md"
        self.tasks = _StubTasks([a, b])
        self.ctx = ToolContext(
            role="Designer", company_id="c1", bus=self.bus, tasks=self.tasks,
            state=_StubState(), meter=None, current_task_id="t-1",
            current_subtask_id=b.id, turn_written_paths=self.written,
        )
        (self.base / "jobs" / "t-1").mkdir(parents=True, exist_ok=True)
        (self.base / "jobs" / "t-1" / "a.md").write_text(GOOD, encoding="utf-8")
        # b writes to ITS OWN path; a's good file must not interfere.
        out = self._write("jobs/t-1/b.md", BAD)
        self.assertNotIn("kept_existing", out)
        self.assertTrue((self.base / "jobs" / "t-1" / "b.md").exists())

    def test_the_number_of_rewrites_is_capped(self) -> None:
        from agentkernel import drafts
        self._make_task(revision=True)
        self._target().parent.mkdir(parents=True, exist_ok=True)
        self._target().write_text(GOOD, encoding="utf-8")
        for _ in range(drafts.MAX_DRAFT_ATTEMPTS):
            out = self._write("jobs/t-1/spec.md", BAD)
            self.assertTrue(out.get("kept_existing"))
        out = self._write("jobs/t-1/spec.md", BAD)
        self.assertTrue(out.get("draft_attempts_exhausted"))
        self.assertIn("Do NOT call write_file again", str(out.get("note")))


if __name__ == "__main__":
    unittest.main()
