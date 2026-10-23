"""A QC verdict is final for the WHOLE deliverable, not for one file of it.

The kernel's rule (v2.2.18): a QC verdict is final for the CONTENT it
judged. The content it judged is the WHOLE deliverable -- a landing
page is a SET (index.html + styles.css + app.js) and the QC is handed
the ENTRY (index.html).

The defect this file pins: only the ENTRY was hashed, so after the QC
passed the page the worker changed the stylesheet, the entry's hash did
not move, the verdict STOOD, and the job shipped with a stylesheet
nobody had ever looked at. The customer got a page that was never
reviewed.

So the fingerprint of a set covers every DECLARED file, and the piece's
spec -- read through the kernel's OWN contract reader -- says which
files the set has.

These tests fail on the old code.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


class _StubState:
    """The per-agent state the tools only ever write to."""


class _Harness:
    """A store + a bus + a job whose deliverable is a SET of files.

    The files live in the JOB's folder (``jobs/<task id>/``), which is
    where ``write_file`` puts them and where the kernel looks for them.
    """

    def __init__(self, tmp: str, declared: list[str] | None = None,
                 entry: str = "index.html"):
        self.root = Path(tmp)
        self.cid = "c1"
        self.entry_name = entry
        self.store = TaskStore(self.root / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)

        spec: dict = {}
        if declared:
            # The contract of record lives on the JOB's spec: the piece's
            # own spec is the COO's composition of it, and a composition
            # is a second copy -- copies drift (v2.2.64).
            spec = {"deliverable_spec": {"required_files": list(declared),
                                         "entry": entry}}
        self.task = Task.new("job", spec=spec, created_by="test")
        self.task.state = TaskState.IN_PROGRESS
        self.store.save(self.task)

        self.folder = (self.root / "companies" / self.cid / "workspace"
                       / "jobs" / self.task.id)
        self.folder.mkdir(parents=True, exist_ok=True)

        self.sub = Subtask.new(
            self.task.id, "Programmer", "the landing page",
            {"output_path": f"jobs/{self.task.id}/{entry}"}, final=True)
        self.sub.state = SubtaskState.IN_QC
        self.store.save_subtask(self.sub)

    def ctx(self, role: str = "QC") -> ToolContext:
        return ToolContext(
            role=role, company_id=self.cid, bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None,
            current_task_id=self.task.id,
            current_subtask_id=self.sub.id,
        )

    def write(self, name: str, text: str) -> Path:
        p = self.folder / name
        p.write_text(text, encoding="utf-8")
        return p

    def entry_path(self) -> str:
        return f"jobs/{self.task.id}/{self.entry_name}"

    def rule(self, verdict: str = "pass", notes: str = "looks good") -> dict:
        """The QC rules on the deliverable -- the kernel's ONE choke point."""
        from agentkernel.tools import _record_qc_verdict
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                _record_qc_verdict(self.sub, verdict, notes,
                                   self.entry_path(), self.ctx()))
        finally:
            # The kernel schedules the auto-deliver watchdog when every
            # final piece has passed; cancelling it keeps the run quiet.
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(
                    asyncio.gather(*pending, return_exceptions=True))
            loop.close()

    def close(self) -> None:
        self.bus.close()


class _SetHarness(unittest.TestCase):
    """A landing page: index.html + styles.css + app.js."""

    declared = ["index.html", "styles.css", "app.js"]

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self.tmp.name
        self.addCleanup(self._restore_env)
        self.h = _Harness(self.tmp.name, declared=self.declared)
        self.addCleanup(self.h.close)
        self.h.write("index.html", "<html><body>v1</body></html>")
        self.h.write("styles.css", ".hero { color: red; }")
        self.h.write("app.js", "console.log('v1');")

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old


class TestTheVerdictCoversTheWholeSet(_SetHarness):
    def test_a_change_to_the_stylesheet_invalidates_the_verdict(self):
        """THE REGRESSION: the stylesheet is part of what the QC judged.

        On the old code the verdict STOOD here: only index.html was
        hashed, and index.html had not changed. The job shipped with a
        stylesheet nobody had looked at.
        """
        first = self.h.rule()
        self.assertTrue(first.get("recorded"))
        self.assertFalse(first.get("already_ruled"))

        self.h.write("styles.css", ".hero { color: blue; }")

        second = self.h.rule()
        self.assertFalse(
            second.get("already_ruled"),
            "the stylesheet changed after the QC passed the page: the "
            "verdict must NOT stand, or the job ships a page nobody "
            "reviewed")

    def test_the_stored_fingerprint_covers_the_set(self):
        """The fingerprint is not the entry's hash and nothing more."""
        from agentkernel.tools import _content_hash

        self.h.rule()
        stored = self.h.sub.qc_content_hash
        self.assertTrue(stored)
        self.assertNotEqual(
            stored, _content_hash(self.h.folder / "index.html"),
            "the fingerprint is the ENTRY's hash alone: the rest of the "
            "set is not covered, so a change to it does not reopen the "
            "verdict")


class TestTheOldCaseStillWorks(_SetHarness):
    def test_a_change_to_the_entry_still_invalidates_the_verdict(self):
        """The entry is part of the set too."""
        self.h.rule()
        self.h.write("index.html", "<html><body>v2</body></html>")
        second = self.h.rule()
        self.assertFalse(second.get("already_ruled"),
                         "the entry changed: the QC has to rule again")

    def test_nothing_changed_keeps_the_verdict(self):
        """The rule still stands: one verdict for one unchanged set."""
        self.h.rule()
        second = self.h.rule()
        self.assertTrue(
            second.get("already_ruled"),
            "the deliverable has not changed since it was judged: the "
            "verdict must stand")
        self.assertFalse(second.get("recorded"))

    def test_the_verdict_is_still_recorded_once(self):
        self.h.rule()
        self.assertEqual(self.h.sub.last_verdict, "pass")


class TestADocumentJobIsUnchanged(unittest.TestCase):
    """A piece that declares NO set keeps the plain content hash.

    The stored value has to be byte for byte what it was, so the
    verdicts already on disk stay comparable and nothing re-reviews for
    no reason.
    """

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self.tmp.name
        self.addCleanup(self._restore_env)
        self.h = _Harness(self.tmp.name, declared=None, entry="report.md")
        self.addCleanup(self.h.close)
        self.report = self.h.write("report.md", "# Report\n\nv1\n")

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def test_the_stored_value_is_the_plain_content_hash(self):
        from agentkernel.tools import _content_hash

        self.h.rule()
        self.assertEqual(
            self.h.sub.qc_content_hash, _content_hash(self.report),
            "a document job's fingerprint must stay the plain content "
            "hash of its file")

    def test_a_changed_document_still_opens_the_verdict(self):
        self.h.rule()
        self.h.write("report.md", "# Report\n\nv2\n")
        second = self.h.rule()
        self.assertFalse(second.get("already_ruled"))


class TestTheTwoSidesAgree(unittest.TestCase):
    """The writer and the reader must produce the SAME string.

    A fingerprint written by one side and compared by the other is
    worth nothing if the two sides can disagree.
    """

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self.tmp.name
        self.addCleanup(self._restore_env)
        self.h = _Harness(self.tmp.name,
                          declared=["index.html", "styles.css", "app.js"])
        self.addCleanup(self.h.close)
        self.h.write("index.html", "<html><body>v1</body></html>")
        self.h.write("styles.css", ".hero { color: red; }")
        self.h.write("app.js", "console.log('v1');")

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def test_the_verdict_and_the_readers_agree(self):
        from agentkernel.tools import _content_hash

        self.h.rule()
        stored = self.h.sub.qc_content_hash
        read = self.h.bus._file_hash(self.h.task.id, self.h.entry_path(),
                                     self.h.sub.spec)
        self.assertTrue(stored, "the verdict recorded no fingerprint")
        self.assertEqual(
            stored, read,
            "the verdict and the reader fingerprint the same deliverable "
            "differently, so every 'has this changed?' question is "
            "answered wrongly")
        self.assertNotEqual(
            stored, _content_hash(self.h.folder / "index.html"),
            "the fingerprint covers only the entry: the set is not "
            "fingerprinted at all")


class TestASetThatCannotBeReadFully(unittest.TestCase):
    """A file of the set that cannot be read must not lose the verdict."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self.tmp.name
        self.addCleanup(self._restore_env)
        self.h = _Harness(self.tmp.name,
                          declared=["index.html", "styles.css", "app.js"])
        self.addCleanup(self.h.close)
        self.h.write("index.html", "<html><body>v1</body></html>")
        self.h.write("styles.css", ".hero { color: red; }")
        # app.js is declared but NOT on disk: it cannot be read.

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def test_the_verdict_is_still_recorded(self):
        out = self.h.rule()
        self.assertTrue(out.get("recorded"),
                        "a set with an unreadable file must not lose the "
                        "verdict: %r" % out)
        self.assertTrue(self.h.sub.qc_content_hash)

    def test_another_file_of_the_set_still_changes_the_fingerprint(self):
        self.h.rule()
        before = self.h.sub.qc_content_hash
        self.h.write("styles.css", ".hero { color: blue; }")
        self.h.rule()
        self.assertNotEqual(
            before, self.h.sub.qc_content_hash,
            "the fingerprint did not move when a file of the set changed")


class TestOnlyTheDeclaredSetIsFingerprinted(unittest.TestCase):
    """The declared set comes from the piece's spec -- nothing is invented.

    A file that the contract does not name is not part of the
    deliverable, so changing it does not reopen the verdict. The set
    that IS declared does.
    """

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self.tmp.name
        self.addCleanup(self._restore_env)
        self.h = _Harness(self.tmp.name,
                          declared=["index.html", "styles.css"])
        self.addCleanup(self.h.close)
        self.h.write("index.html", "<html><body>v1</body></html>")
        self.h.write("styles.css", ".hero { color: red; }")
        # app.js is on disk but the contract does NOT declare it.
        self.h.write("app.js", "console.log('v1');")

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def test_an_undeclared_file_does_not_reopen_the_verdict(self):
        self.h.rule()
        self.h.write("app.js", "console.log('v2');")
        second = self.h.rule()
        self.assertTrue(
            second.get("already_ruled"),
            "app.js is not part of the declared deliverable: changing it "
            "is not a change to what the QC judged")

    def test_a_declared_file_reopens_the_verdict(self):
        self.h.rule()
        self.h.write("styles.css", ".hero { color: blue; }")
        second = self.h.rule()
        self.assertFalse(
            second.get("already_ruled"),
            "styles.css IS declared: the QC has to rule again")


if __name__ == "__main__":
    unittest.main()
