"""A file lookup must never leave the job (v2.2.77).

The live failure this pins: the Verdem Coffee job's Copywriter handed
its copy deck to the QC and was auto-failed TWICE with

    deterministic check failed: contains banned phrase: 'placeholder'

The deck never contained the word "placeholder". The kernel's own log
said why:

    22:17:19 corrected the reported deliverable path:
            jobs/da93c06c-.../copy-deck.md -> jobs/da93c06c-.../index.html
    22:17:19 deterministic QC failed for 5e31d89d:
            ["contains banned phrase: 'placeholder'"]

Two defects compounded:

1. THE SET'S ENTRY WAS APPLIED TO EVERY SUBTASK.

   The brief declared a set (index.html, styles.css, app.js; entry
   index.html) and the plan was Copywriter (the deck) -> Programmer (the
   page). The deck is an INPUT to the page, not a member of the
   declared set -- but the entry was applied to it anyway, so the
   kernel "corrected" the deck's path to the page's entry. The page did
   not exist yet, so that path could only be resolved by reaching into
   ANOTHER job.

2. THE RESOLVER CROSSED JOB BOUNDARIES.

   ``_resolve_workspace_file`` ended with a name-only sweep of the
   whole workspace ("any task dir", then "any file whose name matches").
   So ``jobs/<job>/index.html`` -- which did not exist -- resolved to
   another job's ``index.html``, which DID contain the word. The
   deterministic check, the QC, and the revision hand-off all judged
   that other job's artifact.

   The Copywriter rewrote a clean deck twice and was told twice that
   the defect was still there. Then the job stalled.

The rules:

  * a lookup may search the job the agent is working on and the job
    the subtask belongs to -- and no other;
  * the set's ENTRY is the deliverable of the subtask that DELIVERS
    the set, not of every subtask in the job.

These tests fail on the old code.
"""
from __future__ import annotations

import inspect
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import (  # noqa: E402
    ToolContext,
    _resolve_deliverable_path,
    _resolve_workspace_file,
    _run_deterministic_checks,
)

# The bus is an optional argument added with the fix. The tests call
# through these wrappers so that on the OLD code they fail on the
# BEHAVIOUR (another job's file came back) and not on a TypeError for
# an argument the old signature does not have.
_RESOLVE_HAS_BUS = "bus" in inspect.signature(
    _resolve_workspace_file).parameters
_CHECKS_HAS_BUS = "bus" in inspect.signature(
    _run_deterministic_checks).parameters


class _State:
    calls: list = []


class TestALookupNeverLeavesTheJob(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.task = Task.new("job", spec={"brief": "Build the page."},
                             created_by="OWNER")
        self.store.save(self.task)

    def tearDown(self):
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self._tmp.cleanup()

    # -- helpers ---------------------------------------------------------

    def _workspace(self) -> Path:
        return Path(os.environ["AGENT_CORP_DATA"]) / "companies" / self.cid \
            / "workspace"

    def _write(self, job_id: str, name: str, content: str) -> Path:
        folder = self._workspace() / "jobs" / job_id
        folder.mkdir(parents=True, exist_ok=True)
        p = folder / name
        p.write_text(content, encoding="utf-8")
        return p

    def _other_job_with_the_banned_phrase(self) -> Path:
        """A DIFFERENT job's index.html that contains the banned word.

        Live truth: job 59861840's index.html held two occurrences of
        "placeholder", and it was what the Verdem deck was judged
        against.
        """
        return self._write(
            "59861840-8acd-4efa-8fb4-c0cf2bc83ef8",
            "index.html",
            "<html><body><p>This is a placeholder address.</p>"
            "<p>And another placeholder row.</p></body></html>",
        )

    def _ctx(self, role: str = "Copywriter",
             subtask_id: str | None = None) -> ToolContext:
        return ToolContext(
            role=role, company_id=self.cid, bus=self.bus,
            tasks=self.store, state=_State(), meter=None,
            current_task_id=self.task.id,
            current_subtask_id=subtask_id,
        )

    def _resolve(self, rel: str, task_id: str | None = None,
                 bus: MessageBus | None = None):
        if _RESOLVE_HAS_BUS:
            return _resolve_workspace_file(self.cid, rel, task_id, bus=bus)
        return _resolve_workspace_file(self.cid, rel, task_id)

    def _checks(self, path: str, checks: dict,
                bus: MessageBus | None = None) -> list[str]:
        if _CHECKS_HAS_BUS:
            return _run_deterministic_checks(path, checks, company_id=self.cid,
                                            task_id=self.task.id, bus=bus)
        return _run_deterministic_checks(path, checks, company_id=self.cid,
                                         task_id=self.task.id)

    def _copywriter_subtask(self) -> Subtask:
        sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Copywriter",
            title="the copy deck", final=False,
            spec={"brief": "Write the deck.",
                  "output_path": f"jobs/{self.task.id}/copy-deck.md"},
        )
        self.store.save_subtask(sub)
        return sub

    def _programmer_subtask(self) -> Subtask:
        sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="the page", final=True,
            spec={"brief": "Build the page.",
                  "output_path": f"jobs/{self.task.id}/index.html"},
        )
        self.store.save_subtask(sub)
        return sub

    def _task_with_a_declared_set(self) -> None:
        """The brief declares the page's three files and its entry."""
        self.task.spec = {
            "brief": "Build a static landing page.",
            "deliverable_spec": {
                "required_files": ["index.html", "styles.css", "app.js"],
                "entry": "index.html",
            },
        }
        self.store.save(self.task)

    # -- the resolver ----------------------------------------------------

    def test_a_missing_file_never_resolves_to_another_jobs_file(self):
        """THE DEFECT: the name-only sweep crossed job boundaries."""
        other = self._other_job_with_the_banned_phrase()
        wanted = f"jobs/{self.task.id}/index.html"
        p = self._resolve(wanted, self.task.id)
        self.assertIsNone(
            p,
            "the resolver answered with another job's file (%s) for %s"
            % (other, wanted))

    def test_a_bare_name_never_resolves_to_another_jobs_file(self):
        other = self._other_job_with_the_banned_phrase()
        p = self._resolve("index.html", self.task.id)
        self.assertIsNone(
            p,
            "a bare name resolved to another job's file (%s)" % other)

    def test_the_refusal_is_counted(self):
        """A refusal nobody can see is not a refusal."""
        self._other_job_with_the_banned_phrase()
        self._resolve("index.html", self.task.id, bus=self.bus)
        self.assertGreaterEqual(
            self.bus.crutch_counters.get("cross_job_file_refused", 0), 1,
            "the cross-job refusal was not counted")

    def test_the_own_job_file_is_still_found(self):
        """The old case must keep working: the job's own file resolves."""
        p = self._write(self.task.id, "copy-deck.md", "# The deck\n")
        got = self._resolve(f"jobs/{self.task.id}/copy-deck.md", self.task.id)
        self.assertIsNotNone(got)
        self.assertEqual(p, got)

    def test_the_wrong_folder_rescue_still_works(self):
        """A worker that named the wrong folder still gets ITS file.

        This is the case the old name-only search existed for, and it
        must keep working -- bounded to the job the agent is on.
        """
        self._write(self.task.id, "f.md", "# The deck\n")
        got = self._resolve("jobs/x/f.md", self.task.id)
        self.assertIsNotNone(
            got,
            "the worker named the wrong folder and lost its own file")
        self.assertEqual(self.task.id, got.parent.name)

    # -- the set's entry -------------------------------------------------

    def test_a_part_keeps_its_own_path(self):
        """THE DEFECT: the set's entry was applied to every subtask.

        The set's entry exists on disk here, so the old code resolved it
        and handed the COPYWRITER the page's path instead of the deck's.
        """
        self._task_with_a_declared_set()
        copy = self._copywriter_subtask()
        self._programmer_subtask()
        # The page is on disk (the Programmer wrote it first).
        self._write(self.task.id, "index.html", "<html></html>")
        ctx = self._ctx(subtask_id=copy.id)
        path = _resolve_deliverable_path(ctx, copy,
                                         f"jobs/{self.task.id}/copy-deck.md")
        self.assertNotIn(
            "index.html", str(path),
            "the copy deck was replaced by the page's entry: %s" % path)

    def test_a_part_keeps_its_own_path_when_the_entry_is_missing(self):
        """The live shape: the entry did not exist YET.

        The Programmer had not written the page, so the entry could only
        be resolved by reaching into another job. The deck's own path
        must stand.
        """
        self._task_with_a_declared_set()
        copy = self._copywriter_subtask()
        self._programmer_subtask()
        self._other_job_with_the_banned_phrase()
        ctx = self._ctx(subtask_id=copy.id)
        path = _resolve_deliverable_path(ctx, copy,
                                         f"jobs/{self.task.id}/copy-deck.md")
        self.assertNotIn(
            "index.html", str(path),
            "the copy deck was replaced by a page that does not exist: %s"
            % path)

    def test_the_delivering_subtask_gets_the_entry(self):
        """The old case must keep working: the final subtask IS the set."""
        self._task_with_a_declared_set()
        self._copywriter_subtask()
        page = self._programmer_subtask()
        self._write(self.task.id, "index.html", "<html></html>")
        ctx = self._ctx(role="Programmer", subtask_id=page.id)
        path = _resolve_deliverable_path(ctx, page,
                                         f"jobs/{self.task.id}/index.html")
        self.assertEqual(f"jobs/{self.task.id}/index.html", str(path))

    # -- the symptom -----------------------------------------------------

    def test_the_check_judges_the_deck_and_not_another_jobs_page(self):
        """THE SYMPTOM: the deck was failed for another job's word."""
        self._other_job_with_the_banned_phrase()
        self._write(self.task.id, "copy-deck.md",
                    "# Verdem Coffee Works — copy deck\n\n"
                    "Fourteen farms, one roast.\n")
        failures = self._checks(
            f"jobs/{self.task.id}/copy-deck.md",
            {"no_banned_phrases": ["placeholder"]},
            bus=self.bus,
        )
        self.assertEqual(
            [], failures,
            "the deck was judged against another job's file: %s" % failures)

    def test_the_live_chain_does_not_fail_the_deck(self):
        """THE LIVE CHAIN, reproduced end to end.

        This is what happened to the Verdem Coffee job, in order:

          1. the brief declares a set whose entry is index.html;
          2. the plan is Copywriter (the deck) -> Programmer (the page),
             and only the Programmer's subtask is final;
          3. the Copywriter's deck is on disk and contains no banned
             phrase;
          4. the page has NOT been written yet;
          5. another job in the same company HAS an index.html that
             contains the banned phrase;
          6. the hand-off resolves the deliverable path and runs the
             deterministic checks.

        On the old code the path was corrected to the set's entry (the
        page), the page did not exist, the resolver reached into the
        other job, and the deck was auto-failed with "contains banned
        phrase: 'placeholder'".
        """
        self._task_with_a_declared_set()
        copy = self._copywriter_subtask()
        self._programmer_subtask()
        # The deck is on disk and is clean.
        self._write(self.task.id, "copy-deck.md",
                    "# Verdem Coffee Works — copy deck\n\n"
                    "Fourteen farms, one roast.\n")
        # The page has not been written yet.
        # Another job has an index.html with the banned phrase.
        self._other_job_with_the_banned_phrase()

        ctx = self._ctx(subtask_id=copy.id)
        path = _resolve_deliverable_path(ctx, copy,
                                         f"jobs/{self.task.id}/copy-deck.md")
        failures = self._checks(str(path),
                                {"no_banned_phrases": ["placeholder"]},
                                bus=self.bus)
        self.assertEqual(
            [], failures,
            "the deck was failed for another job's phrase: %s" % failures)
        self.assertNotIn(
            "index.html", str(path),
            "the deck's path was replaced by the page's entry: %s" % path)


if __name__ == "__main__":
    unittest.main()
