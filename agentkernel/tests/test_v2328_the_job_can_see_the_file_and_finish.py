"""THE JOB CAN SEE THE FILE, AND SO IT CAN FINISH (v2.2.328).

Found LIVE, in the customer's own job (company ``b0882d0f5ac3``, job
``44c4247c-b201-4c5f-aa68-6a773cb85135``), measured on the deployed
v2.2.327 build on 2026-11-22.

WHAT WAS TRUE ON THE DISK
-------------------------

Twenty-nine of the thirty declared files were whole, and the two that
were not were not what the reader said they were:

* ``frontend/public/icons/icon-512.png`` -- a REAL 512x512 PNG, 74,364
  bytes -- was at ``<job folder>/jobs/<job id>/frontend/public/icons/
  icon-512.png``. A path that names the job folder twice. The packer
  re-roots it (v2.2.321), so the archive and the manifest hold the right
  name; the DELIVERY GATE asked the deliverable folder, found nothing,
  and said the file was MISSING.
* ``tests/e2e/flows.spec.ts`` was cut off mid-expression
  (``const pwned = await page.evaluate(() => (window as unknown as
  Record<string,``) -- 8 unclosed brackets.

And ``compose.yaml`` -- the file the customer named first -- was a real,
PARSING compose file with six services (postgres, migrate, api, worker,
scheduler, caddy). It was never judged.

WHY THE JOB NEVER FINISHED
---------------------------

Three readers disagreed, and one of them was blind.

**1. The gate read the FOLDER; the packer read the SHIPPED tree.** The
file the customer was going to get was called missing.

**2. The reviewer was shown NO FILE.** The pieces the COO re-planned
named their file in ``spec.output_path`` while their
``deliverable_path`` was EMPTY, so ``_attach_deliverable_content``
returned at once -- "no path, nothing to attach". The reviewer has no
``read_file`` (v2.2.15): the kernel hands it the bytes. It got none, and
it said so in its verdict::

    (A) compose.yaml (the file of record) -- NOT PASSED. The Programmer
    reports a rewritten 382-line file, but in this QC session I cannot
    open the file (no read access in this lane), so I will not certify
    content I have not seen.

**3. A blind verdict was RECORDED as a verdict.** The kernel has a list
of the sentences a reviewer writes when it cannot review
(``verdicts.NOTES_THAT_NAME_THE_REVIEWERS_OWN_TROUBLE``), and a fail
built on one of them is REFUSED -- the piece is not failed, the worker
is not sent back, and the reviewer is asked again WITH the file
attached. "no read access" and "will not certify" were not in that
list, so the blind verdict was recorded, the piece was sent back for a
redo, and the redo brief told the worker to answer EVERY point of it --
including "frontend/vite.config.ts DOES NOT EXIST on disk", about a
file that DOES exist (7,610 bytes, verified on the same build).

The refusals that followed were charged to the worker's file, and when
the cap was spent the file's rework ENDED (v2.2.325). Eight files were
finished being worked on, and the job waited for pieces that could not
be planned.

THE RULE
--------

1. **The gate reads the file that SHIPS.** The gate asks the PACKER's
   reader (``package.the_shipped_file``), so the gate and the packer
   cannot disagree about the deliverable.
2. **A request that names no file gets the file.** It falls back to the
   path the CONTRACT pins -- the same reader the
   path-that-does-not-resolve fallback already uses (v2.2.135).
3. **A verdict that says the reviewer was BLIND is not a verdict.** It is
   refused, and the reviewer is asked again with the file attached.
4. **The cap is read under the CURRENT rule.** The exhaustion mark
   carries the rule that produced it, exactly like the refusal does: a
   mark made under a superseded rule is HISTORY, not debt.

These tests fail on the old tree on the ASSERTION and not on an import.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import package as pkg_mod  # noqa: E402
from agentkernel import paths as job_paths  # noqa: E402
from agentkernel import tools as tools_mod  # noqa: E402
from agentkernel import verdicts as verdicts_mod  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

CID = "co-v2328"
ICON = "frontend/public/icons/icon-512.png"
COMPOSE = "compose.yaml"
WHOLE = "export function App() {\n  return (\n    <div>hello</div>\n  );\n}\n"
TRUNCATED = "export function App() {\n  return (\n    <div>hello\n"
YAML = ("name: lumigreet\nservices:\n  postgres:\n    image: postgres:16\n"
        "  api:\n    build:\n      context: .\n")


class _Job:
    """A company, a job, a piece, and the files on disk."""

    def __init__(self, case: unittest.TestCase, name: str = ICON,
                 content: str = WHOLE) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        case.addCleanup(lambda: tmp.cleanup())
        old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = tmp.name
        case.addCleanup(_Job._restore_env, old)
        root = Path(tmp.name) / "companies" / CID
        (root / "workspace" / "jobs").mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(root / "tasks.json")
        self.job = Task.new(
            "job",
            spec={"deliverable_spec": {"required_files": [name],
                                       "entry": name}},
            created_by="OWNER")
        self.store.save(self.job)
        self.folder = job_paths.job_dir(CID, self.job.id)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.name = name
        self.content = content
        self.spec = {"deliverable_spec": {"required_files": [name],
                                          "entry": name}}

    def write_plain(self, rel: str, content: str) -> Path:
        p = self.folder / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return p

    def write_doubled(self, rel: str, content: str) -> Path:
        """The file as a worker's script wrote it: the job folder TWICE."""
        p = self.folder / "jobs" / self.job.id / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return p

    @staticmethod
    def _restore_env(old: str | None) -> None:
        if old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = old


class TestTheGateReadsTheFileThatShips(unittest.TestCase):
    """Rule 1. The gate and the packer must not disagree."""

    def test_there_is_a_reader_of_the_shipped_file(self) -> None:
        reader = getattr(pkg_mod, "the_shipped_file", None)
        self.assertIsNotNone(
            reader,
            "there is no reader of the file that ships under a name: the "
            "packer decides that name (v2.2.321) and the gate has to ask "
            "the SAME reader, or the two disagree about the deliverable")

    def test_a_file_that_ships_is_not_missing(self) -> None:
        """THE LIVE CASE. The gate called a shipped file missing."""
        job = _Job(self)
        job.write_doubled(ICON, WHOLE)
        missing = tools_mod.missing_deliverable_files(CID, job.job.id,
                                                       job.spec)
        self.assertEqual(
            [], missing,
            "the packer re-roots a path that names the job folder twice, so "
            "the archive holds %s under its declared name -- the gate must "
            "read the file that SHIPS" % ICON)

    def test_the_declared_path_wins_when_both_hold_a_file(self) -> None:
        """THE OLD CASE. One file, one name, one customer."""
        job = _Job(self)
        job.write_plain(ICON, WHOLE)
        job.write_doubled(ICON, "the other copy\n")
        missing = tools_mod.missing_deliverable_files(CID, job.job.id,
                                                       job.spec)
        self.assertEqual([], missing)

    def test_a_shipped_file_that_is_not_whole_is_still_missing(self) -> None:
        """THE OLD CASE. The whole-file rule applies to the shipped bytes."""
        src = "frontend/src/App.tsx"
        job = _Job(self, name=src, content=TRUNCATED)
        job.write_doubled(src, TRUNCATED)
        missing = tools_mod.missing_deliverable_files(CID, job.job.id,
                                                       job.spec)
        self.assertIn(
            src, missing,
            "the file that ships must be a WHOLE file: the delivery gate "
            "reads the bytes (v2.2.327), and it reads the bytes of the "
            "file that ships")

    def test_a_file_that_is_nowhere_is_missing(self) -> None:
        """THE OLD CASE. A file that was never written is still missing."""
        job = _Job(self)
        missing = tools_mod.missing_deliverable_files(CID, job.job.id,
                                                       job.spec)
        self.assertIn(ICON, missing)

    def test_a_plain_declared_file_is_deliverable(self) -> None:
        """THE OLD CASE. The gate has always passed a whole file."""
        job = _Job(self)
        job.write_plain(ICON, WHOLE)
        missing = tools_mod.missing_deliverable_files(CID, job.job.id,
                                                       job.spec)
        self.assertEqual([], missing)


class TestARequestThatNamesNoFileGetsTheFile(unittest.TestCase):
    """Rule 2. The reviewer has no read_file: the kernel hands it the bytes."""

    def _ctx(self, case: unittest.TestCase, job: _Job):
        piece = Subtask.new(
            parent_id=job.job.id, assigned_to="Programmer",
            title="redo %s" % job.name,
            spec={"output_path": "jobs/%s/%s" % (job.job.id, job.name)})
        piece.state = SubtaskState.RUNNING
        job.store.save_subtask(piece)
        return tools_mod._ReviewCtx(CID, job.job.id, piece.id, None,
                                    job.store)

    def test_a_request_with_no_path_is_given_the_pinned_file(self) -> None:
        """THE LIVE CASE. The reviewer was shown nothing and said so."""
        job = _Job(self, name=COMPOSE, content=YAML)
        job.write_plain(COMPOSE, YAML)
        ctx = self._ctx(self, job)
        body = {"text": "Deliverable ready for review"}
        out = tools_mod._attach_deliverable_content(body, ctx)
        self.assertIn(
            "deliverable_content", out,
            "a request that names no file gave the reviewer NOTHING to "
            "judge: the reviewer has no read_file, so the kernel must hand "
            "it the bytes")
        self.assertIn("lumigreet", out.get("deliverable_content", ""),
                      "the attached content must be the FILE, not a "
                      "placeholder")

    def test_a_request_that_names_a_file_is_still_attached(self) -> None:
        """THE OLD CASE. The path that resolves is attached as it was."""
        job = _Job(self, name=COMPOSE, content=YAML)
        job.write_plain(COMPOSE, YAML)
        ctx = self._ctx(self, job)
        body = {"deliverable_path": "jobs/%s/%s" % (job.job.id, COMPOSE)}
        out = tools_mod._attach_deliverable_content(body, ctx)
        self.assertIn("lumigreet", out.get("deliverable_content", ""))

    def test_content_that_is_already_there_is_not_replaced(self) -> None:
        """THE OLD CASE. The kernel never overwrites what it attached."""
        job = _Job(self, name=COMPOSE, content=YAML)
        job.write_plain(COMPOSE, YAML)
        ctx = self._ctx(self, job)
        body = {"deliverable_path": "jobs/%s/%s" % (job.job.id, COMPOSE),
                "deliverable_content": "already attached"}
        out = tools_mod._attach_deliverable_content(body, ctx)
        self.assertEqual("already attached", out.get("deliverable_content"))


class TestABlindVerdictIsNotAVerdict(unittest.TestCase):
    """Rule 3. A report that the review did not happen is not a finding."""

    #: The reviewer's own words, measured on the deployed v2.2.327 build.
    LIVE = (
        "(A) compose.yaml (the file of record) -- NOT PASSED. The "
        "Programmer reports a rewritten 382-line file, but in this QC "
        "session I cannot open the file (no read access in this lane), "
        "so I will not certify content I have not seen. These three "
        "issues remain."
    )

    def test_the_live_blind_verdict_names_no_defect(self) -> None:
        self.assertTrue(
            verdicts_mod.fail_names_no_defect(self.LIVE),
            "a verdict that says the reviewer could not OPEN the file and "
            "will not certify what it has not seen is a report that the "
            "REVIEW did not happen: the worker cannot fix the reviewer's "
            "lane, and the job must not be sent round for ever against it")

    def test_a_real_finding_still_names_a_defect(self) -> None:
        """THE OLD CASE. A real finding is a finding."""
        notes = (
            "FAIL -- frontend/src/App.tsx mounts nothing: the component "
            "returns null, so the page renders blank. Fix: return the "
            "layout element."
        )
        self.assertFalse(
            verdicts_mod.fail_names_no_defect(notes),
            "a fail that names the file, the requirement it breaks and "
            "what to change is what the worker needs: it must not be "
            "swallowed with the blind ones")

    def test_a_finding_that_mentions_the_worker_still_counts(self) -> None:
        """THE OLD CASE. A note about the reviewer's own trouble is not
        a defect; a note about the file is."""
        self.assertTrue(verdicts_mod.fail_names_no_defect(
            "placeholder - not a real review"))
        self.assertTrue(verdicts_mod.fail_names_no_defect(
            "Not yet written -- I have not received the brief"))

    def test_a_finding_about_a_missing_file_is_still_a_finding(self) -> None:
        """THE OLD CASE. The word 'cannot' is not blindness by itself."""
        notes = ("the entry point references assets/logo.png, which is "
                 "not in the deliverable, so the page cannot load its logo")
        self.assertFalse(
            verdicts_mod.fail_names_no_defect(notes),
            "a finding that names a missing file names a defect: it must "
            "reach the worker")


class TestTheCapIsReadUnderTheCurrentRule(unittest.TestCase):
    """Rule 4. A mark made under a superseded rule is history, not debt."""

    def test_a_mark_under_an_old_rule_is_history(self) -> None:
        rule = getattr(job_paths, "REVISION_REFUSAL_RULE", None)
        self.assertIsNotNone(rule, "there is no rule to read the mark under")
        reader = getattr(job_paths, "piece_is_exhausted", None)
        self.assertIsNotNone(reader, "there is no reader for the cap")
        self.assertFalse(
            reader({"notes": [{"kind": "revision_exhausted",
                                "rule": "v2.2.325"}]}),
            "the cap was spent under a rule the worker could not follow -- "
            "the reviewer was shown no file and the redo brief named a "
            "defect that no longer existed -- so that mark is HISTORY, and "
            "the file must be worked on again")

    def test_a_mark_under_the_current_rule_is_the_cap(self) -> None:
        """THE OLD CASE. The cap still ends the file's rework."""
        rule = getattr(job_paths, "REVISION_REFUSAL_RULE", None)
        self.assertIsNotNone(rule, "there is no rule to read the mark under")
        reader = getattr(job_paths, "piece_is_exhausted", None)
        self.assertIsNotNone(reader, "there is no reader for the cap")
        self.assertTrue(
            reader({"notes": [{"kind": "revision_exhausted",
                                "rule": str(rule)}]}),
            "the cap must still end the file's rework: the job ends with "
            "the file named instead of looping")

    def test_a_mark_with_no_rule_is_kept(self) -> None:
        """THE OLD CASE. A mark the kernel cannot attribute is not
        history."""
        reader = getattr(job_paths, "piece_is_exhausted", None)
        self.assertIsNotNone(reader, "there is no reader for the cap")
        self.assertTrue(reader({"notes": [{"kind": "revision_exhausted"}]}))

    def test_a_refusal_under_the_current_rule_still_counts(self) -> None:
        """THE OLD CASE. The refusal cap still bounds the rework."""
        rule = getattr(job_paths, "REVISION_REFUSAL_RULE", None)
        self.assertIsNotNone(rule, "there is no rule to count under")
        job = _Job(self)
        piece = Subtask.new(
            parent_id=job.job.id, assigned_to="Programmer",
            title="redo %s" % job.name,
            spec={"output_path": "jobs/%s/%s" % (job.job.id, job.name)})
        now = 1_000_000.0
        piece.notes = [
            {"kind": "revision_handoff_refused", "at": now - 300.0,
             "by": "Programmer", "rule": str(rule)},
            {"kind": "revision_handoff_refused", "at": now - 200.0,
             "by": "Programmer", "rule": str(rule)},
            {"kind": "revision_handoff_refused", "at": now - 100.0,
             "by": "Programmer", "rule": str(rule)},
        ]
        job.store.save_subtask(piece)
        count = tools_mod.job_file_refusal_count(
            job.store, job.job.id, piece,
            "jobs/%s/%s" % (job.job.id, job.name))
        self.assertEqual(
            3, count,
            "the refusal cap is what ends a file's rework, and it must "
            "still count the refusals made under the CURRENT rule")


class TestTheRequestBuilderNamesThePinnedFile(unittest.TestCase):
    """Rule 2, at the place the request is built.

    The comment in ``_name_the_file_in_a_review_request`` promises "the
    piece's own pinned path is the fallback when the request names none".
    The code read ``deliverable_path`` -- a different field, which only a
    change request ever sets -- so the promise was not kept, and the
    request named no file at all.
    """

    def test_a_request_that_names_no_file_names_the_pinned_file(self) -> None:
        """THE LIVE CASE. The reviewer was shown nothing."""
        job = _Job(self, name=COMPOSE, content=YAML)
        job.write_plain(COMPOSE, YAML)
        piece = Subtask.new(
            parent_id=job.job.id, assigned_to="Programmer",
            title="redo %s" % job.name,
            spec={"output_path": "jobs/%s/%s" % (job.job.id, job.name)})
        piece.state = SubtaskState.RUNNING
        job.store.save_subtask(piece)

        class _Ctx:
            company_id = CID
            current_task_id = job.job.id
            current_subtask_id = piece.id
            bus = None
            tasks = job.store

        body = {"subtask_id": piece.id, "text": "ready for review"}
        out = tools_mod._name_the_file_in_a_review_request(_Ctx(), body)
        self.assertEqual(
            "jobs/%s/%s" % (job.job.id, COMPOSE),
            out.get("deliverable_path"),
            "the piece's pinned path is the fallback when the request names "
            "none: without it the request names no file, the reviewer is "
            "shown nothing, and it fails the piece for saying so")

    def test_a_request_that_names_a_file_keeps_it(self) -> None:
        """THE OLD CASE. A request that names the file keeps its name."""
        job = _Job(self, name=COMPOSE, content=YAML)
        body = {"deliverable_path": "jobs/x/compose.yaml"}
        out = tools_mod._name_the_file_in_a_review_request(None, body)
        self.assertEqual("jobs/x/compose.yaml", out.get("deliverable_path"))


class TestTheBusHandOverShowsTheFile(unittest.TestCase):
    """Rule 2, on the path that hands a piece to the reviewer."""

    def test_the_hand_over_attaches_the_file(self) -> None:
        """THE LIVE CASE. The reviewer was told WHERE, not WHAT."""
        import asyncio
        import json as _json

        from agentkernel.bus import MessageBus

        job = _Job(self, name=COMPOSE, content=YAML)
        job.write_plain(COMPOSE, YAML)
        piece = Subtask.new(
            parent_id=job.job.id, assigned_to="Programmer",
            title="redo %s" % job.name,
            spec={"output_path": "jobs/%s/%s" % (job.job.id, job.name)})
        piece.state = SubtaskState.IN_QC
        job.store.save_subtask(piece)

        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(lambda: tmp.cleanup())
        bus = MessageBus(Path(tmp.name) / "messages.jsonl")
        self.addCleanup(bus.close)
        bus._company_id = CID
        bus._task_store = job.store

        sent = asyncio.run(
            bus._hand_the_piece_to_the_reviewer(job.job.id, piece))
        self.assertTrue(sent, "the hand-over did not happen")
        lines = [ln for ln in
                 (Path(tmp.name) / "messages.jsonl").read_text(
                     encoding="utf-8").splitlines() if ln.strip()]
        self.assertTrue(lines, "the hand-over published nothing")
        body = _json.loads(lines[-1]).get("body") or {}
        self.assertIn(
            "deliverable_content", body,
            "the reviewer has no read_file: the kernel hands it the bytes, "
            "and this hand-over told it where the file was and gave it "
            "nothing to read")


if __name__ == "__main__":
    unittest.main()
