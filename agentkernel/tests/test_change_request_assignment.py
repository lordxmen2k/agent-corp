"""The assignment a change-request revision gets is FOCUSED.

v2.2.85.

The live symptom this file pins: the Tico Coffee Roasters landing page
(job fd52ea79) and its revision piece e94f366c. The customer asked for
one thing -- three class names that disagree between index.html,
styles.css and app.js. The revision piece inherited the WHOLE original
job brief, and that brief said:

    - SOURCE OF TRUTH: workspace/jobs/<task>/  -> index.html, styles.css,
      app.js, plus a stale deliverable.zip and deliverable.zip.manifest.json
    - REQUIRED FINAL LOCATION (the job dir the harness packages):
      jobs/<task>/  -> currently EMPTY
    - Mirror the same five files into workspace/jobs/<task>/ so both
      copies are byte-identical

So the worker was told to work out of one directory, write to another,
keep two byte-identical copies, and rebuild the archive and its
manifest -- all to change three class names. It spent its whole 900 s
model budget on ~20 ``run_python`` calls (hashing files, listing
directories, comparing ``jobs/`` against ``workspace/jobs/``) and wrote
NOTHING.

The rules the brief broke are the KERNEL's own:

    * the PATHS   -- one path: the one the current version is on;
    * the PACKAGE -- the kernel builds the archive and the manifest;
    * the SCOPE   -- only the requested change, everything else as it is.

These tests assert the assignment the kernel builds now. They are
written so that a reader can see they cannot pass against the old
behaviour: the old brief APPENDED the change at the END of the
inherited brief, carried the mirroring and packaging instructions into
the piece, and never told the worker where the current content was.

The requirement the QC needs is still reachable: the original brief
survives as clearly-labelled context, and the file contract, the
requirements and the brand guardrails are still on the spec.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import brief as brief_contract  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.changes import CONTEXT_HEADING  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


#: The brief the DELIVERED piece carried, in the shape the live one had:
#: the trap (two locations, two copies, the archive and the manifest) and
#: the content requirements the QC checks.
DELIVERED_BRIEF = """Build a landing page for a specialty coffee roaster.

Required sections (use these exact markdown headers):
## Concept
## Layout

Deliverable contract:
  files: index.html, styles.css, app.js
  entry: index.html
  package: zip

- SOURCE OF TRUTH: workspace/jobs/<task>/  -> index.html, styles.css,
  app.js, plus a stale deliverable.zip and deliverable.zip.manifest.json
- REQUIRED FINAL LOCATION (the job dir the harness packages):
  jobs/<task>/  -> currently EMPTY. The final index.html, styles.css and
  app.js MUST land here, together with a regenerated deliverable.zip and
  deliverable.zip.manifest.json.
- Mirror the same five files into workspace/jobs/<task>/ so both copies
  are byte-identical and the harness and QC see the same content.

The page must have a pricing section and a contact form, and the hero
image must be centred.
"""

SHARED_BRIEF = ("Audience: specialty coffee buyers. Voice: warm and "
                 "plain. Brand guardrails: no green, no discount language.")

REQUIREMENTS = ("Three files: index.html, styles.css, app.js. A pricing "
                "section and a contact form.\nMirror the copies so both "
                "are byte-identical.")

CHANGE = "the hero image is not centred"


class TestTheRevisionAssignment(unittest.TestCase):
    """The spec the kernel builds for a change-request revision."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.task = Task.new("Tico Coffee Roasters landing page",
                             spec={"brief": DELIVERED_BRIEF},
                             created_by="OWNER")
        self.store.save(self.task)
        self.page = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="the landing page", final=True,
            spec={"brief": DELIVERED_BRIEF,
                  "shared_brief": SHARED_BRIEF,
                  "assignment": ("Build the three files and mirror them "
                                 "into workspace/jobs/<task>/."),
                  "requirements": REQUIREMENTS,
                  "output_path": f"jobs/{self.task.id}/index.html"},
        )
        self.page.state = SubtaskState.PASSED
        self.page.deliverable_path = f"jobs/{self.task.id}/index.html"
        self.store.save_subtask(self.page)
        self._deliver()

    def tearDown(self) -> None:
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

    def _folder(self) -> Path:
        return (Path(self.root) / "companies" / self.cid / "workspace"
                / "jobs" / self.task.id)

    def _deliver(self) -> None:
        """The job ships: version 1 is on disk."""
        folder = self._folder()
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "index.html").write_text(
            "<html><body><h1>Fourteen farms, one roast</h1></body></html>",
            encoding="utf-8")
        self.task.transition(TaskState.IN_PROGRESS, by="CEO")
        self.task.transition(TaskState.DELIVERED, by="CEO")
        self.store.save(self.task)

    def _open(self, text: str = CHANGE) -> dict:
        """Ask for the change and return the assignment the worker got."""
        from agentkernel.changes import open_change_request
        inbox = self.bus.subscribe("Programmer")
        result = asyncio.run(open_change_request(
            company_id=self.cid, task_id=self.task.id, text=text,
            tasks=self.store, bus=self.bus))
        msgs = []
        while True:
            try:
                msgs.append(inbox.get_nowait())
            except Exception:  # noqa: BLE001
                break
        self.assertTrue(msgs, "the worker was never dispatched")
        self.result = result
        self.body = msgs[-1].body or {}
        self.spec = self.body.get("spec") or {}
        self.brief = str(self.spec.get("brief") or "")
        return result

    # -- the assignment --------------------------------------------------

    def test_the_assignment_leads_with_the_customers_change(self):
        """The change comes FIRST -- in the customer's own words.

        The old behaviour APPENDED the change to the end of the
        inherited brief, so the worker read a job to investigate before
        it read the change.
        """
        self._open()
        self.assertIn(CHANGE, self.brief)
        self.assertLess(self.brief.index(CHANGE),
                        self.brief.index(f"jobs/{self.task.id}/index.html"),
                        "the change must come before the path")
        self.assertLess(self.brief.index(CHANGE),
                        self.brief.index(CONTEXT_HEADING),
                        "the change must come before the original brief")
        self.assertLess(self.brief.index(CHANGE), 400,
                        "the change must be at the top of the assignment")
        # And it is the customer's words, not a paraphrase of them.
        self.assertIn("in their words", self.brief)

    def test_the_assignment_states_the_one_path_to_write(self):
        """One path, and it is the path the current version is on."""
        self._open()
        path = f"jobs/{self.task.id}/index.html"
        self.assertIn(path, self.brief,
                      "the assignment must name the exact path to write")
        self.assertIn("the SAME path the current version is on", self.brief)
        # The path is the delivered one: the spec did not move.
        self.assertEqual(path, self.spec.get("output_path"))
        self.assertEqual(path, self.page.deliverable_path)
        # And there is no SECOND location to go looking for.
        #
        # v2.2.90: the assignment may name the job folder IN FULL -- once --
        # so that a worker which resolves the path absolutely still lands
        # in the right place. What it must not do is ask for a SECOND
        # copy, a mirror, or a rebuild: those are the instructions that
        # sent the worker looking for a job that does not exist.
        for trap in ("Mirror the same", "byte-identical", "SOURCE OF TRUTH",
                     "REQUIRED FINAL LOCATION", "regenerated deliverable.zip",
                     "the same folder, in full: jobs/"):
            self.assertNotIn(trap, self.brief,
                             "the assignment still asks for the trap: %r"
                             % trap)
        self.assertIn("There is NO other copy of these files", self.brief)

    def test_the_assignment_forbids_writing_the_archive_or_the_manifest(self):
        """The kernel builds the package. The worker must not."""
        self._open()
        self.assertIn("The kernel builds deliverable.zip", self.brief)
        self.assertIn("NEVER write a zip", self.brief)
        self.assertIn("manifest", self.brief)
        self.assertIn("Write ONLY the deliverable files", self.brief)

    def test_the_assignment_does_not_send_the_worker_investigating(self):
        """The current content is in the message. Do not go looking."""
        self._open()
        self.assertIn("previous_draft", self.brief,
                      "the worker must be told where the current content is")
        self.assertIn("Do NOT go looking for it", self.brief)
        self.assertIn("run python to inspect the workspace", self.brief)

    def test_the_assignment_never_asks_for_two_copies_or_a_rebuild(self):
        """No mirroring, no second location, no rebuilt package.

        Checked over the WHOLE spec -- the brief, the requirements and
        the assignment are all in it, so any one of them carrying the
        trap would fail this. The phrases are the INSTRUCTIONS of the
        trap, not the names of the files the kernel owns.
        """
        self._open()
        whole = " ".join(str(v) for v in self.spec.values())
        # v2.2.90: the bare NAME of the job folder is not the trap -- the
        # assignment may name the folder in full, once, so that a worker
        # which resolves it absolutely lands in the right place. The trap
        # is the INSTRUCTION to keep a second copy, or to rebuild the
        # package.
        for trap in ("Mirror the same", "byte-identical",
                     "SOURCE OF TRUTH", "REQUIRED FINAL LOCATION",
                     "regenerated deliverable.zip"):
            self.assertNotIn(trap, whole,
                             "the spec still carries the trap: %r" % trap)

    def test_the_assignment_scopes_the_work_to_the_change(self):
        """Only the requested change. Everything else stays as it is."""
        self._open()
        self.assertIn("MAKE ONLY THE REQUESTED CHANGE", self.brief)
        self.assertIn("Everything else stays exactly as it is", self.brief)
        self.assertIn("No rebuild", self.brief)

    # -- what the QC still needs ----------------------------------------

    def test_the_original_brief_is_still_available_as_labelled_context(self):
        """The content contract is not lost: it is labelled, and it is last."""
        self._open()
        self.assertIn(CONTEXT_HEADING, self.brief)
        self.assertIn("The page must have a pricing section and a contact "
                      "form", self.brief,
                      "the original brief's requirements must survive")
        self.assertLess(self.brief.index(CONTEXT_HEADING),
                        self.brief.index("The page must have a pricing "
                                         "section"))
        self.assertIn("CONTEXT ONLY", CONTEXT_HEADING)

    def test_the_requirements_the_qc_needs_are_still_reachable(self):
        """requirements, deliverable_spec, shared_brief, brand guardrails."""
        self._open()
        self.assertIn("pricing section", str(self.spec.get("requirements")))
        contract = brief_contract.contract_for(self.spec)
        self.assertEqual(["index.html", "styles.css", "app.js"],
                         contract.get("required_files"))
        self.assertEqual("index.html", contract.get("entry"))
        self.assertEqual("index.html",
                         str(self.spec.get("deliverable_spec", {}).get("entry")))
        self.assertIn("Brand guardrails", str(self.spec.get("shared_brief")))
        self.assertEqual(["Concept", "Layout"],
                         brief_contract.spec_required_sections(self.spec))

    def test_the_keys_other_code_reads_are_unchanged(self):
        """revision_of, change_request, qc_feedback, output_path."""
        self._open()
        self.assertEqual(self.page.id, self.spec.get("revision_of"))
        self.assertEqual(self.result["change_request"]["id"],
                         self.spec.get("change_request"))
        self.assertIn("not centred", str(self.spec.get("qc_feedback") or ""))
        self.assertIn(CHANGE, str(self.spec.get("qc_feedback") or ""))

    # -- nothing else changed -------------------------------------------

    def test_the_kernel_still_creates_the_piece_the_snapshot_and_the_dispatch(self):
        """The version, the snapshot and the dispatch are as they were."""
        result = self._open()
        self.assertNotIn("error", result, result)
        self.assertEqual(2, result["version"])
        self.assertEqual(1, result["previous_version"])
        snap = self._folder() / ".versions" / "v1" / "index.html"
        self.assertTrue(snap.is_file(), "the delivered version was not "
                                         "snapshotted")
        self.assertIn("Fourteen farms", snap.read_text(encoding="utf-8"))
        subs = self.store.all_subtasks(parent_id=self.task.id)
        revs = [s for s in subs if s.id != self.page.id]
        self.assertEqual(1, len(revs))
        self.assertEqual(SubtaskState.RUNNING, revs[0].state)
        self.assertEqual("Programmer", revs[0].assigned_to)
        self.assertEqual(self.page.id, revs[0].spec.get("revision_of"))
        # The worker still gets the delivered content inline.
        self.assertIn("previous_draft", self.body)
        self.assertIn("Fourteen farms", str(self.body.get("previous_draft")))


if __name__ == "__main__":
    unittest.main()
