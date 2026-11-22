"""THE CAP ENDS THE FILE'S REWORK, AND THE WORKER IS TOLD HOW (v2.2.325).

Found LIVE, in the customer's own job (company ``b0882d0f5ac3``, job
``44c4247c-b201-4c5f-aa68-6a773cb85135``), measured on the deployed
v2.2.324 build on 2026-11-22.

WHAT HAPPENED
-------------

The job had **859 pieces**, 823 of them SUPERSEDED, and 203 lines in the
company's own log read::

    hand-off on disk REFUSED and CAPPED for 44c4247c: the worker did not
    redo the work the QC asked for after 3 refusals (the file on disk is
    still the version the QC rejected) -- failing the piece so the COO
    can re-plan it

Measured with ``job_file_refusal_count``, **EVERY file of the job sat at
the cap**: README.md 3, compose.yaml 3, backend/src/routes.ts 3,
frontend/src/App.tsx 3, tests/e2e/flows.spec.ts 3, and the icons 6.

WHY THE JOB COULD NOT CONVERGE
------------------------------

The cap is read across the whole job for the same file (v2.2.286), and
the piece the COO re-plans is **born at the cap**. So every new piece
died on its FIRST refusal, the COO was asked to re-plan the same file,
and the round repeated:

    tests/e2e/flows.spec.ts  33 re-plans in 18 hours
    frontend/src/App.tsx       8 re-plans in the same window

And the refusals themselves were refusals of an IMPOSSIBLE instruction.
The kernel refuses every tool except ``write_file`` for a revision whose
file has not moved, and the sentence that tells the worker what to do
said::

    Write the file NOW, in ONE call: write_file(path="...", content=...)
    with the finished file.

A 35 KB spec and a 72 KB component do not fit in one message. The worker
wrote it, the provider cut the answer off, the kernel refused the
cut-off write, and the piece died. So the three refusals were not the
worker's: they were the kernel's own guidance being counted against the
worker.

THE RULE
--------

1. **Every message that tells a worker to write a file says how to write
   a file that does not fit in one message.** v2.2.324 gave the redo
   notes and the rescue briefs ONE builder (``paths.write_it_in_parts``)
   -- and missed two more places that say the same thing: the sentence
   the worker reads when it is refused a read (which said "in ONE call",
   contradicting the parts sentence), the refusal of a SCRIPT (which
   ended with "write the file" and never said WHICH tool), and the
   OWED-file brief (the one these two files were given, over and over).

2. **A refusal is counted under the rule that produced it.** Every
   refusal carries the rule it was made under, and the count only counts
   refusals made under the CURRENT rule. A refusal recorded under an
   older rule is history, not debt.

3. **The cap ends the FILE's rework, not only the piece.** A piece whose
   file spent its cap is marked EXHAUSTED; the replacement planner does
   not plan that file again; the plan may not revive it; and the job's
   failure reason names it. The cap ends in a STATE -- it does not end
   in "the COO can re-plan it".

These tests fail on the old tree on the ASSERTION and not on an import.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import agent as agent_mod  # noqa: E402
from agentkernel import paths as job_paths  # noqa: E402
from agentkernel import tools as tools_mod  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

NAME = "tests/e2e/flows.spec.ts"


class _NeverModel:
    """A model that never answers. The tests here never call it."""

    async def complete(self, *a, **kw):  # pragma: no cover - not used
        return {"text": "", "tool_calls": []}


class TestEveryMessageThatSaysHowToWriteTheFile(unittest.TestCase):
    """Rule 1. One builder, every variant."""

    def test_the_sentence_the_worker_reads_when_it_is_refused_says_it(self):
        """THE LIVE CASE: the sentence the kernel sends when it refuses a
        read. It is the sentence the worker reads at the moment it has to
        decide what to do."""
        builder = getattr(job_paths, "write_it_in_parts", None)
        self.assertIsNotNone(
            builder,
            "there is no builder for the sentence that says how to write a "
            "file that is longer than one message")
        how = getattr(agent_mod, "_how_to_write_the_file", None)
        self.assertIsNotNone(how, "there is no sentence that says how to "
                                  "write the file")
        text = how("jobs/x/%s" % NAME)
        self.assertIn("append=true", text,
                      "the sentence the worker reads when it is refused does "
                      "not say how to write a file that does not fit in one "
                      "message: %r" % text)
        self.assertNotIn("in ONE call", text,
                         "the sentence still says the file is written in ONE "
                         "call, which is the instruction no model can follow "
                         "for a 35 KB file: %r" % text)

    def test_the_script_refusal_names_the_tool_that_can_produce_the_file(self):
        """THE LIVE CASE: the kernel refuses a script with 'a script cannot
        produce your file' -- and then never says which tool CAN."""
        self._assert_the_refusal_says_it("run_python")

    def test_the_read_refusal_still_says_it(self):
        """THE OLD CASE MUST NOT CHANGE: the read refusal keeps naming
        the tool, and keeps telling the worker it has what it needs."""
        self._assert_the_refusal_says_it("read_file")

    # -- the helper ------------------------------------------------------
    def _assert_the_refusal_says_it(self, tool_name: str) -> None:
        agent = self._agent_for(tool_name)
        result = asyncio.run(
            agent._piece_file_explore_refusal(
                types.SimpleNamespace(name=tool_name)))
        self.assertIsNotNone(
            result,
            "the kernel did not refuse the %s: the refusal is what tells "
            "the worker to write the file instead" % tool_name)
        note = str(result.get("note") or "")
        self.assertIn("write_file", note,
                      "the refusal does not name the tool that can produce "
                      "the file: %r" % note)
        self.assertIn("append=true", note,
                      "the refusal does not say how to write a file that "
                      "does not fit in one message: %r" % note)

    def _agent_for(self, tool_name: str):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(lambda: tmp.cleanup())
        old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = tmp.name
        self.addCleanup(self._restore_env, old)
        cid = "co-v2325"
        root = Path(tmp.name) / "companies" / cid
        (root / "workspace" / "jobs").mkdir(parents=True, exist_ok=True)
        store = TaskStore(root / "tasks.json")
        job = Task.new(
            "job",
            spec={"deliverable_spec": {"required_files": [NAME],
                                       "entry": NAME}},
            created_by="OWNER")
        store.save(job)
        rel = "jobs/%s/%s" % (job.id, NAME)
        path = job_paths.job_dir(cid, job.id) / NAME
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("import { test, expect } from '@playwright/test';\n",
                        encoding="utf-8")
        piece = Subtask.new(
            parent_id=job.id, assigned_to="Programmer",
            title="write %s" % NAME, spec={"output_path": rel})
        piece.state = SubtaskState.RUNNING
        store.save_subtask(piece)
        bus = MessageBus(Path(tmp.name) / "messages.jsonl")
        self.addCleanup(self._close_bus, bus)
        cfg = agent_mod.AgentConfig(
            role="Programmer", company_id=cid, system_prompt="",
            inbox=asyncio.Queue(), preferred_model="test-model")
        agent = agent_mod.Agent(config=cfg, bus=bus, tasks=store,
                                meter=None, model_client=_NeverModel())
        agent.current_task_id = job.id
        agent.current_subtask_id = piece.id
        agent._piece_file_written = False
        agent._piece_file_rel = rel
        agent._piece_file_abs = path
        agent._piece_file_start = agent_mod.Agent._file_fingerprint(path)
        agent._piece_file_nags = 1
        # v2.2.264. A read is allowed while the worker is inside its look
        # budget -- so the budget has to be spent for the read to be
        # refused at all.
        agent._piece_file_reads = 99
        return agent

    def _restore_env(self, old) -> None:
        if old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = old

    def _close_bus(self, bus) -> None:
        try:
            bus.close()
        except Exception:  # noqa: BLE001
            pass


class TestTheOwedFileBriefSaysIt(unittest.TestCase):
    """Rule 1, the THIRD builder v2.2.324 missed.

    THE LIVE CASE: this is the brief the customer's two unwriteable files
    were given, over and over, for eighteen hours.
    """

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self.tmp.name
        self.addCleanup(self._restore_env)
        self.cid = "co-v2325"
        self.root = Path(self.tmp.name) / "companies" / self.cid
        (self.root / "workspace" / "jobs").mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new(
            "LumiGreet",
            spec={"deliverable_spec": {"required_files": [NAME],
                                       "entry": NAME}},
            created_by="OWNER")
        self.store.save(self.task)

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

    def test_the_owed_file_brief_says_how_to_write_a_long_file(self):
        items = agent_mod._owed_file_plan_items(
            self.store, self.task.id, self.cid)
        briefs = [str((it.get("spec") or {}).get("brief") or "")
                  for it in (items or [])]
        briefs = [b for b in briefs if b]
        self.assertTrue(
            briefs,
            "the owed-file plan produced no brief: the worker would be told "
            "nothing about the file it has to write")
        self.assertIn(
            "append=true", briefs[0],
            "the owed-file brief does not say how to write a file that is "
            "longer than one message: %r" % briefs[0])

    def test_the_owed_file_brief_still_says_what_is_true(self):
        """THE OLD CASE MUST NOT CHANGE: the brief names the path, names
        the action, and says the file is owed."""
        items = agent_mod._owed_file_plan_items(
            self.store, self.task.id, self.cid)
        briefs = [str((it.get("spec") or {}).get("brief") or "")
                  for it in (items or [])]
        briefs = [b for b in briefs if b]
        self.assertTrue(briefs, "the owed-file plan produced no brief")
        brief = briefs[0]
        self.assertIn("jobs/%s/%s" % (self.task.id, NAME), brief,
                      "the brief does not name the path: %r" % brief)
        self.assertIn("write_file", brief,
                      "the brief does not name the action: %r" % brief)
        self.assertIn("OWED", brief,
                      "the brief does not say the file is owed: %r" % brief)


class TestOnlyARefusalUnderTheCurrentRuleCounts(unittest.TestCase):
    """Rule 2. A refusal is a count of what the worker did not do."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self.tmp.name
        self.addCleanup(self._restore_env)
        self.cid = "co-v2325"
        self.root = Path(self.tmp.name) / "companies" / self.cid
        (self.root / "workspace" / "jobs").mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new(
            "LumiGreet",
            spec={"deliverable_spec": {"required_files": [NAME],
                                       "entry": NAME}},
            created_by="OWNER")
        self.store.save(self.task)
        self.rel = "jobs/%s/%s" % (self.task.id, NAME)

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

    def _piece_with_refusals(self, rule: str) -> Subtask:
        piece = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="write %s" % NAME, spec={"output_path": self.rel})
        piece.state = SubtaskState.FAILED
        notes = []
        for i in range(3):
            note = {"kind": "revision_handoff_refused", "at": 1000.0 + i * 900,
                    "by": "Programmer", "attempt": i + 1,
                    "content_hash": "abc", "provider_refused": False}
            if rule:
                note["rule"] = rule
            notes.append(note)
        piece.notes = notes
        self.store.save_subtask(piece)
        return piece

    def test_there_is_a_rule_the_count_is_measured_under(self):
        rule = getattr(job_paths, "REVISION_REFUSAL_RULE", None)
        self.assertIsNotNone(
            rule,
            "there is no rule the refusal count is measured under: a refusal "
            "counts what the worker did not do, and what the worker does "
            "depends on what the kernel told it to do")

    def test_a_refusal_from_an_older_rule_does_not_count(self):
        """THE LIVE CASE: 203 refusals recorded under guidance that told
        the worker to write a 96 KB file in ONE call."""
        piece = self._piece_with_refusals(rule="")
        count = tools_mod.job_file_refusal_count(
            self.store, self.task.id, piece, self.rel)
        self.assertEqual(
            0, count,
            "a refusal recorded under an older rule still counts against "
            "the worker: %d" % count)

    def test_a_refusal_under_the_current_rule_counts(self):
        rule = getattr(job_paths, "REVISION_REFUSAL_RULE", None)
        self.assertIsNotNone(rule, "there is no rule to count under")
        piece = self._piece_with_refusals(rule=str(rule))
        count = tools_mod.job_file_refusal_count(
            self.store, self.task.id, piece, self.rel)
        self.assertEqual(
            3, count,
            "the refusals made under the current rule are not counted: %d"
            % count)

    def test_a_provider_refusal_still_does_not_count(self):
        """THE OLD CASE MUST NOT CHANGE: a refusal the provider caused is
        not the worker's refusal."""
        rule = getattr(job_paths, "REVISION_REFUSAL_RULE", None)
        self.assertIsNotNone(rule, "there is no rule to count under")
        piece = self._piece_with_refusals(rule=str(rule))
        piece.notes = [dict(n, provider_refused=True) for n in piece.notes]
        self.store.save_subtask(piece)
        count = tools_mod.job_file_refusal_count(
            self.store, self.task.id, piece, self.rel)
        self.assertEqual(
            0, count,
            "a refusal the provider caused is charged to the worker: %d"
            % count)


class TestTheCapEndsTheFilesRework(unittest.TestCase):
    """Rule 3. The cap ends in a STATE."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self.tmp.name
        self.addCleanup(self._restore_env)
        self.cid = "co-v2325"
        self.root = Path(self.tmp.name) / "companies" / self.cid
        (self.root / "workspace" / "jobs").mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new(
            "LumiGreet",
            spec={"deliverable_spec": {"required_files": [NAME],
                                       "entry": NAME}},
            created_by="OWNER")
        self.store.save(self.task)
        self.rel = "jobs/%s/%s" % (self.task.id, NAME)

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

    def _failed_piece(self, exhausted: bool) -> Subtask:
        piece = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="write %s" % NAME, spec={"output_path": self.rel})
        piece.state = SubtaskState.FAILED
        piece.last_verdict = "fail"
        piece.last_notes = "FAIL -- the spec is cut off in the middle."
        if exhausted:
            piece.notes = [{"kind": "revision_exhausted", "at": 1000.0,
                             "by": "harness", "reason": "the cap was spent"}]
        self.store.save_subtask(piece)
        return piece

    def test_there_is_a_reader_for_an_exhausted_file(self):
        reader = getattr(job_paths, "piece_is_exhausted", None)
        self.assertIsNotNone(
            reader,
            "there is no reader for 'has this file had its chances?': the "
            "cap has to end in a state, and a state has to be readable")

    def test_a_capped_piece_is_marked_exhausted(self):
        piece = self._failed_piece(exhausted=False)
        asyncio.run(tools_mod.fail_unchanged_revision(
            _Bus(), self.store, self.task.id, self.cid, piece,
            "the worker did not redo the work after 3 refusals"))
        reader = getattr(job_paths, "piece_is_exhausted", None)
        self.assertIsNotNone(reader, "there is no reader for the mark")
        self.assertTrue(
            reader(piece),
            "the capped piece was not marked exhausted: the file will be "
            "planned again, and the round will repeat")
        self.assertEqual(
            "failed", str(getattr(piece.state, "value", piece.state)),
            "the capped piece must still be a failed piece")

    def test_an_exhausted_file_is_not_planned_again(self):
        """THE LIVE CASE: the replacement planner is the loop generator."""
        self._failed_piece(exhausted=True)
        replacements = job_paths.failed_piece_replacements(
            self.store, self.task.id)
        self.assertEqual(
            [], replacements,
            "the replacement planner still plans the exhausted file: the "
            "job will spin on it for ever")

    def test_a_failed_file_that_is_not_exhausted_is_still_planned(self):
        """THE OLD CASE MUST NOT CHANGE: a piece that failed for an
        ordinary reason still owes a replacement."""
        self._failed_piece(exhausted=False)
        replacements = job_paths.failed_piece_replacements(
            self.store, self.task.id)
        self.assertEqual(
            1, len(replacements),
            "a failed piece that has NOT spent its cap must still be "
            "replaced: %r" % (replacements,))
        self.assertEqual(self.rel, replacements[0]["output_path"],
                         "the replacement does not name the file")

    def test_the_exhausted_file_is_named_in_the_jobs_reason(self):
        self._failed_piece(exhausted=True)
        names = job_paths.exhausted_files_for_a_job(self.store, self.task.id)
        self.assertIn(NAME, names,
                      "the exhausted file is not named: the customer reads "
                      "the failure reason and has to see which file is "
                      "missing: %r" % (names,))


class _Bus:
    """The smallest bus the kernel needs to fail a piece."""

    def __init__(self) -> None:
        self.crutch_counters: dict[str, int] = {}
        self.published: list[object] = []

    async def publish(self, message) -> None:
        self.published.append(message)


if __name__ == "__main__":
    unittest.main()
