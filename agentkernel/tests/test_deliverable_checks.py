"""The checks that describe the DELIVERABLE belong to the subtask that
delivers it -- and a deliverable that forbids a phrase is not breaking it.

v2.2.74. The live Rainshadow Coffee job exposed two defects in the
deterministic gate that runs when a worker hands its work to the QC.

1. THE WHOLE-SET CHECKS RAN ON EVERY SUBTASK.

   The plan was Copywriter (copy-deck.md) -> Engineer (index.html) ->
   Integrator (the whole set). The Copywriter handed its deck over and
   was auto-failed with "the deliverable is missing the file
   'index.html'; ... 'styles.css'; ... 'app.js'" -- three files that
   belonged to the OTHER two subtasks. The job then sat with its
   remaining subtasks blocked on a part that had already failed, and
   never moved again.

   Only the subtask the plan marked ``final`` delivers the set, so only
   it is asked whether the set is complete.

2. THE BANNED-PHRASE CHECK FIRED ON THE RULE ITSELF.

   The copy deck said:

       - No placeholder text of any kind: no "Lorem ipsum", no "Your
         text here", no TODO, no bracketed blanks.

   The Copywriter was obeying the brief, and the check failed it for
   containing "placeholder". A rule the worker can only trip by writing
   the rule down punishes good work.

Every job that has ever shipped marks its subtasks ``final``, so their
behaviour is unchanged by (1).

These tests fail on the old code.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import drafts  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import (  # noqa: E402
    Subtask,
    SubtaskState,
    Task,
    TaskState,
)
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


class TestTheSetBelongsToTheFinalSubtask(unittest.TestCase):
    def setUp(self):
        # Imported here, not at the top, so the banned-phrase tests
        # below still run against a kernel that has no such function --
        # they have to be able to fail on their own.
        from agentkernel.tools import _delivers_the_whole_set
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

    def _subtask(self, role: str, out: str, final: bool) -> Subtask:
        sub = Subtask.new(
            parent_id=self.task.id, assigned_to=role, title=role, final=final,
            spec={"brief": "Build the page.",
                  "output_path": f"jobs/{self.task.id}/{out}"},
        )
        self.store.save_subtask(sub)
        return sub

    def _ctx(self):
        class _State:
            calls: list = []

        return ToolContext(
            role="Copywriter", company_id=self.cid, bus=self.bus,
            tasks=self.store, state=_State(), meter=None,
            current_task_id=self.task.id,
        )

    def _delivers(self, sub: Subtask) -> bool:
        from agentkernel.tools import _delivers_the_whole_set
        return _delivers_the_whole_set(self._ctx(), sub, self.task.id)

    def test_a_part_does_not_deliver_the_set(self):
        copy = self._subtask("Copywriter", "copy-deck.md", final=False)
        self._subtask("Engineer", "index.html", final=False)
        self._subtask("Integrator", "index.html", final=True)
        self.assertFalse(self._delivers(copy),
                         "a copy deck is not the whole deliverable")

    def test_the_final_subtask_delivers_the_set(self):
        self._subtask("Copywriter", "copy-deck.md", final=False)
        self._subtask("Engineer", "index.html", final=False)
        last = self._subtask("Integrator", "index.html", final=True)
        self.assertTrue(self._delivers(last))

    def test_a_single_subtask_job_still_delivers_the_set(self):
        """The shape every job that has ever shipped had."""
        only = self._subtask("Programmer", "index.html", final=True)
        self.assertTrue(self._delivers(only))

    def test_a_plan_that_marks_nothing_final_behaves_as_before(self):
        """No final subtask means every subtask is the deliverer."""
        copy = self._subtask("Copywriter", "copy-deck.md", final=False)
        self._subtask("Engineer", "index.html", final=False)
        self.assertTrue(self._delivers(copy),
                        "a plan with no final subtask keeps the old "
                        "behaviour")

    def test_a_revision_keeps_the_set(self):
        """A revision subtask is final too, so it is still checked."""
        first = self._subtask("Programmer", "index.html", final=True)
        first.transition(SubtaskState.FAILED, by="QC")
        self.store.save_subtask(first)
        revision = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="Programmer", final=True,
            spec={"brief": "Build the page.",
                  "output_path": f"jobs/{self.task.id}/index.html"},
        )
        self.store.save_subtask(revision)
        self.assertTrue(self._delivers(revision))


class TestAProhibitionIsNotAViolation(unittest.TestCase):
    """The banned-phrase check must not punish a deliverable that
    states the rule it is following."""

    def test_the_rule_written_down_is_not_a_violation(self):
        content = (
            "# Copy deck\n\n"
            "- No placeholder text of any kind: no \"Lorem ipsum\", no "
            "\"Your text here\", no TODO, no bracketed blanks.\n"
        )
        failures = drafts.check_text(
            content, {"no_banned_phrases": ["TODO", "placeholder"]},
            path="copy-deck.md")
        self.assertEqual([], failures,
                         "a deliverable that quotes the rule must not be "
                         "failed for it")

    def test_a_real_placeholder_is_still_caught(self):
        content = "# Copy deck\n\nHeadline: TODO\n"
        failures = drafts.check_text(
            content, {"no_banned_phrases": ["TODO"]}, path="copy-deck.md")
        self.assertTrue(any("TODO" in f for f in failures), failures)

    def test_real_lorem_ipsum_is_still_caught(self):
        content = "<p>Lorem ipsum dolor sit amet</p>\n"
        failures = drafts.check_text(
            content, {"no_banned_phrases": ["lorem ipsum"]},
            path="index.html")
        self.assertTrue(any("lorem ipsum" in f for f in failures), failures)

    def test_a_prohibition_elsewhere_does_not_launder_the_phrase(self):
        """The marker has to be in the SAME line."""
        content = (
            "Banned words: placeholder.\n"
            "<p>Lorem ipsum dolor sit amet</p>\n"
        )
        failures = drafts.check_text(
            content, {"no_banned_phrases": ["lorem ipsum"]}, path="index.html")
        self.assertTrue(any("lorem ipsum" in f for f in failures), failures)


class TestAFailedSubtaskOwesARevision(unittest.TestCase):
    """A failed subtask owes a revision, however it was failed.

    v2.2.74. A QC "fail" verdict emits the ``qc_fail`` event, so the CEO
    asks the COO to plan a revision. The deterministic auto-fail did not
    -- so a job whose part failed the machine check sat with a failed
    subtask and no revision ever planned. The job could neither finish
    nor fail.

    Live proof: the Rainshadow Coffee job. The Copywriter's copy deck
    was auto-failed at 21:32:24 and the job never moved again: the
    Engineer and the Integrator stayed blocked on a part that had
    already failed.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.task = Task.new(
            "job",
            spec={"brief": "Build the page.",
                  "deliverable_spec": {
                      "required_files": ["index.html", "styles.css", "app.js"],
                      "entry": "index.html",
                      "package_format": "zip"}},
            created_by="OWNER")
        self.store.save(self.task)
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="Build the landing page", final=True,
            spec={"brief": "Build the page.",
                  "output_path": f"jobs/{self.task.id}/index.html"})
        self.sub.transition(SubtaskState.RUNNING, by="Programmer")
        self.store.save_subtask(self.sub)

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

    def _ctx(self):
        class _State:
            calls: list = []

        return ToolContext(
            role="Programmer", company_id=self.cid, bus=self.bus,
            tasks=self.store, state=_State(), meter=None,
            current_task_id=self.task.id, current_subtask_id=self.sub.id,
        )

    def test_the_auto_fail_wakes_the_ceo_for_a_revision(self):
        import asyncio

        from agentkernel.tools import _send_message as _send_message_tool

        folder = (self.root / "companies" / self.cid / "workspace"
                  / "jobs" / self.task.id)
        folder.mkdir(parents=True, exist_ok=True)
        # the worker hands over a file that is NOT the whole set
        (folder / "index.html").write_text("<html></html>", encoding="utf-8")
        self.sub.deliverable_path = f"jobs/{self.task.id}/index.html"
        self.store.save_subtask(self.sub)

        out = asyncio.run(_send_message_tool.fn(
            {"to": "QC", "kind": "request",
             "body": {"text": "here it is",
                      "deliverable_path": f"jobs/{self.task.id}/index.html",
                      "subtask_id": self.sub.id},
             "task_id": self.task.id},
            self._ctx()))
        self.assertTrue(out.get("auto_failed"),
                        "the missing files must fail the hand-off: %s" % out)

        queue = self.bus.get_wakeup_queue("CEO")
        events = []
        while not queue.empty():
            events.append(queue.get_nowait())
        self.assertTrue(
            any(isinstance(e, dict) and e.get("event") == "qc_fail"
                for e in events),
            "a failed subtask must wake the CEO for a revision; the job "
            "would otherwise strand: %s" % events)


class TestTheDeliverableMustBeCompleteToShip(unittest.TestCase):
    """QC passing every final subtask is not enough -- the FILES the brief
    declared must be on disk.

    v2.2.75. The auto-deliver watchdog checked that each subtask's OWN
    file was on disk. It never checked the SET the customer asked for.

    Live proof: the Rainshadow Coffee job. The brief declared
    ``index.html`` + ``styles.css`` + ``app.js``. The plan degraded to a
    copy deck, and at 21:59:06 the watchdog delivered the job with
    ``copy-deck.md`` as the WHOLE deliverable. The customer was told the
    job shipped, and what shipped was not the landing page.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.spec = {
            "brief": "Build the page.",
            "deliverable_spec": {
                "required_files": ["index.html", "styles.css", "app.js"],
                "entry": "index.html",
                "package_format": "zip",
            },
        }
        self.task = Task.new("job", spec=self.spec, created_by="OWNER")
        self.store.save(self.task)
        self.folder = (self.root / "companies" / self.cid / "workspace"
                       / "jobs" / self.task.id)
        self.folder.mkdir(parents=True, exist_ok=True)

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

    def test_a_missing_declared_file_is_reported(self):
        from agentkernel.tools import missing_deliverable_files

        (self.folder / "copy-deck.md").write_text("a deck", encoding="utf-8")
        missing = missing_deliverable_files(self.cid, self.task.id, self.spec)
        self.assertEqual(
            {"index.html", "styles.css", "app.js"}, set(missing),
            "a job that produced a copy deck has produced NONE of the "
            "files the brief asked for")

    def test_a_complete_set_reports_nothing_missing(self):
        from agentkernel.tools import missing_deliverable_files

        for name in ("index.html", "styles.css", "app.js"):
            (self.folder / name).write_text("x", encoding="utf-8")
        self.assertEqual([], missing_deliverable_files(
            self.cid, self.task.id, self.spec))

    def test_a_brief_with_no_file_contract_is_unaffected(self):
        from agentkernel.tools import missing_deliverable_files

        self.assertEqual([], missing_deliverable_files(
            self.cid, self.task.id, {"brief": "Write a memo."}))

    def test_the_ceo_cannot_deliver_an_incomplete_set(self):
        import asyncio

        from agentkernel.tools import _update_task

        (self.folder / "copy-deck.md").write_text("a deck", encoding="utf-8")
        sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Writer", title="Writer",
            final=True,
            spec={"brief": "Build the page.",
                  "output_path": f"jobs/{self.task.id}/copy-deck.md"})
        sub.transition(SubtaskState.RUNNING, by="Writer")
        sub.transition(SubtaskState.IN_QC, by="Writer")
        sub.transition(SubtaskState.PASSED, by="QC")
        sub.deliverable_path = f"jobs/{self.task.id}/copy-deck.md"
        self.store.save_subtask(sub)

        class _State:
            calls: list = []

        ctx = ToolContext(
            role="CEO", company_id=self.cid, bus=self.bus, tasks=self.store,
            state=_State(), meter=None, current_task_id=self.task.id)
        out = asyncio.run(_update_task.fn(
            {"task_id": self.task.id, "status": "delivered"}, ctx))
        self.assertIn("error", out, out)
        self.assertIn("styles.css", out["error"])
        self.assertNotEqual(TaskState.DELIVERED.value,
                            self.store.get(self.task.id).state.value,
                            "the job must not ship without its files")


if __name__ == "__main__":
    unittest.main()
