"""A deliverable that is a SET of files is only ready when the SET is ready.

v2.2.58. Live symptom: the Tico Coffee Roasters landing page
(task ``f409f69e``), three attempts in a row, all with the same
verdict::

    deterministic check failed: the deliverable is missing the file
    'styles.css'; the deliverable is missing the file 'app.js'

What actually happened each time: the worker wrote ``index.html``, the
kernel handed it to the reviewer AT ONCE, and the reviewer's
deterministic check found the other two files missing -- while the
worker was still in its turn, about to write them.

So the job failed three times for a reason that was about to stop being
true, and the worker was never told it had simply not finished.

The kernel is the only thing that knows both facts -- that the brief
declared three files, and that two of them are not on disk -- so the
kernel is the thing that must wait. The hand-off to the reviewer waits
for the SET, on both routes:

* the automatic one (the kernel hands over when a file is written);
* the explicit one (the worker calls update_task(delivered)).

And the refusal names what is still missing, because a refusal that
only says "no" costs the worker another turn to learn nothing.

These tests fail on the old code.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


class _Stub:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class _SetHarness:
    """A subtask whose deliverable is a SET of three files."""

    def __init__(self, tmp: str, *, declare: bool = True, pin: bool = True):
        """``pin`` is whether the SUBTASK's spec carries an
        ``output_path``. A REVISION subtask usually does not: the COO
        writes the plan item and it carries the QC's feedback, not the
        original file name. That is the live shape."""
        self.root = Path(tmp)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        spec: dict[str, Any] = {
            "brief": "Build the landing page.",
        }
        if pin:
            spec["output_path"] = f"jobs/{self.task.id}/index.html"
        if declare:
            spec["deliverable_spec"] = {
                "required_files": ["index.html", "styles.css", "app.js"],
                "entry": "index.html",
                "contains": ["Shop the Roast"],
                "package_format": "zip",
            }
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="Build the page", final=True, spec=spec)
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(self.sub)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = "c1"
        self.qc_inbox = self.bus.subscribe("QC")
        self.worker_inbox = self.bus.subscribe("Programmer")
        self.written: set[str] = set()

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    def ctx(self) -> ToolContext:
        return ToolContext(
            role="Programmer", company_id="c1", bus=self.bus, tasks=self.store,
            state=_Stub(), meter=None, current_task_id=self.task.id,
            current_subtask_id=self.sub.id, turn_written_paths=self.written,
        )

    def write(self, name: str, content: str = "x") -> dict[str, Any]:
        from agentkernel.tools import _write_file
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_write_file.fn(
                {"path": f"jobs/{self.task.id}/{name}", "content": content},
                self.ctx()))
        finally:
            loop.close()

    def hand_over(self) -> dict[str, Any]:
        from agentkernel.tools import _update_task
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_update_task.fn(
                {"task_id": self.sub.id, "status": "delivered"}, self.ctx()))
        finally:
            loop.close()

    def qc_messages(self) -> list[dict]:
        out = []
        while not self.qc_inbox.empty():
            msg = self.qc_inbox.get_nowait()
            if isinstance(msg.body, dict):
                out.append(msg.body)
        return out


class TestTheHandOffWaitsForTheSet(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _SetHarness(self.tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self.tmp.cleanup()

    def test_the_reviewer_does_not_see_a_half_written_set(self) -> None:
        """The live symptom: the first file triggered the hand-off."""
        out = self.h.write("index.html", "<html><body>hi</body></html>")
        self.assertNotIn("qc_notified", out,
                         "the reviewer was asked to rule on a set that was "
                         "not written yet")
        self.assertEqual(self.h.qc_messages(), [],
                         "nothing may be sent to the reviewer before the "
                         "set is complete")

    def test_the_worker_is_told_what_is_still_missing(self) -> None:
        out = self.h.write("index.html", "<html><body>hi</body></html>")
        missing = out.get("missing_files")
        self.assertTrue(missing, "the worker must be told what is left")
        self.assertIn("styles.css", missing)
        self.assertIn("app.js", missing)
        self.assertNotIn("index.html", missing,
                         "the file that was just written is not missing")

    def test_the_hand_off_happens_when_the_set_is_complete(self) -> None:
        self.h.write("index.html", "<html><body>Shop the Roast</body></html>")
        out = self.h.write("styles.css", "body{}")
        out = self.h.write("app.js", "console.log(1)")
        self.assertIn("qc_notified", out,
                      "a complete set must reach the reviewer")
        self.assertTrue(self.h.qc_messages())

    def test_the_set_is_complete_in_any_order(self) -> None:
        self.h.write("app.js", "console.log(1)")
        self.h.write("index.html", "<html><body>Shop the Roast</body></html>")
        out = self.h.write("styles.css", "body{}")
        self.assertIn("qc_notified", out)

    def test_the_worker_may_still_write_the_other_files(self) -> None:
        """The refusal must not stop the worker from finishing."""
        self.h.write("index.html", "<html><body>hi</body></html>")
        out = self.h.write("styles.css", "body{}")
        self.assertNotIn("error", out, "writing a different file is legal")


class TestTheExplicitHandOffWaitsForTheSet(unittest.TestCase):
    """The route the worker takes by itself."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _SetHarness(self.tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self.tmp.cleanup()

    def test_an_incomplete_set_is_not_handed_over(self) -> None:
        self.h.write("index.html", "<html><body>hi</body></html>")
        out = self.h.hand_over()
        self.assertIn("error", out,
                      "the worker handed over a set that was not written")
        self.assertEqual(self.h.store.get_subtask(self.h.sub.id).state,
                         SubtaskState.RUNNING,
                         "the subtask must not move to in_qc")

    def test_the_refusal_names_the_missing_files(self) -> None:
        self.h.write("index.html", "<html><body>hi</body></html>")
        out = self.h.hand_over()
        self.assertIn("styles.css", out.get("error", ""))
        self.assertIn("app.js", out.get("error", ""))

    def test_a_complete_set_is_handed_over(self) -> None:
        self.h.write("index.html",
                     "<html><body><h1>Shop the Roast</h1></body></html>")
        self.h.write("styles.css", "body{color:#2b1b12}")
        self.h.write("app.js", "console.log('Tico Coffee Roasters');")
        out = self.h.hand_over()
        self.assertNotIn("error", out, f"the hand-over was refused: {out}")
        self.assertEqual(self.h.store.get_subtask(self.h.sub.id).state,
                         SubtaskState.IN_QC)


class TestTheKernelAsksForTheMissingFiles(unittest.TestCase):
    """v2.2.59: the worker reads the note and ends its turn anyway."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _SetHarness(self.tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self.tmp.cleanup()

    def _worker_inbox(self) -> list[dict]:
        out = []
        while not self.h.worker_inbox.empty():
            msg = self.h.worker_inbox.get_nowait()
            if isinstance(msg.body, dict):
                out.append(msg.body)
        return out

    def test_the_worker_is_asked_for_the_missing_files(self) -> None:
        self.h.write("index.html", "<html><body>hi</body></html>")
        bodies = self._worker_inbox()
        self.assertTrue(bodies, "the kernel must ask the worker to finish "
                                "the set, not just refuse the hand-off")
        body = bodies[-1]
        self.assertIn("styles.css", str(body.get("missing_files")))
        self.assertIn("app.js", str(body.get("missing_files")))

    def test_the_ask_is_bounded(self) -> None:
        """A worker that cannot write the missing files must not spin."""
        from agentkernel.bus import MAX_SET_ASKS
        for _ in range(MAX_SET_ASKS + 3):
            self.h.write("index.html", "<html><body>hi</body></html>")
        asks = len(self._worker_inbox())
        self.assertLessEqual(asks, MAX_SET_ASKS,
                             "the kernel asked for the missing files more "
                             "than the cap allows")


class TestTheSetHasOneDeliverablePath(unittest.TestCase):
    """v2.2.64: a SET's deliverable path is its ENTRY, always.

    The live failure: the Engineer handed the QC
    ``jobs/<task>/styles.css`` and the QC reviewed the CSS FILE instead
    of the page -- and rejected the hand-off for misreporting the entry
    the brief had named in as many words. The customer would have been
    given a stylesheet.
    """

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _SetHarness(self.tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self.tmp.cleanup()

    def _write_the_whole_set(self) -> None:
        self.h.write("index.html", "<html><body>Shop the Roast</body></html>")
        self.h.write("styles.css", "body{color:#2b1b12}")
        self.h.write("app.js", "console.log('Tico');")

    def _resolve(self, reported: str) -> str:
        from agentkernel.tools import _resolve_deliverable_path
        return _resolve_deliverable_path(self.h.ctx(), self.h.sub, reported)

    def test_a_non_entry_file_is_corrected_to_the_entry(self) -> None:
        self._write_the_whole_set()
        got = self._resolve(f"jobs/{self.h.task.id}/styles.css")
        self.assertEqual(
            got, f"jobs/{self.h.task.id}/index.html",
            f"the deliverable of a set is its ENTRY, not a member of it "
            f"(got {got})")

    def test_the_entry_resolves_to_itself(self) -> None:
        self._write_the_whole_set()
        got = self._resolve(f"jobs/{self.h.task.id}/index.html")
        self.assertEqual(got, f"jobs/{self.h.task.id}/index.html")

    def test_the_correction_is_counted(self) -> None:
        self._write_the_whole_set()
        before = self.h.bus.crutch_counters.get("deliverable_path_corrected", 0)
        self._resolve(f"jobs/{self.h.task.id}/app.js")
        after = self.h.bus.crutch_counters.get("deliverable_path_corrected", 0)
        self.assertGreater(after, before,
                           "the correction was not counted, so the behaviour "
                           "is invisible")

    def test_a_single_file_deliverable_is_not_corrected(self) -> None:
        """The nineteen document briefs must not be affected."""
        h2 = _SetHarness(self.tmp.name, declare=False)
        try:
            from agentkernel.tools import _resolve_deliverable_path
            h2.write("index.html", "<html><body>hi</body></html>")
            got = _resolve_deliverable_path(
                h2.ctx(), h2.sub, f"jobs/{h2.task.id}/index.html")
            self.assertEqual(got, f"jobs/{h2.task.id}/index.html")
        finally:
            h2.close()


class TestTheRevisionSubtaskFindsTheEntryInTheBrief(unittest.TestCase):
    """v2.2.64: the live shape.

    The COO's REVISION subtask carries the QC's feedback, not the
    original file name -- so there is no pin. The resolver then fell
    through to whatever path the worker happened to report, and the QC
    was handed the CSS FILE to review instead of the page.
    """

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _SetHarness(self.tmp.name, pin=False)

    def tearDown(self) -> None:
        self.h.close()
        self.tmp.cleanup()

    def _write_the_whole_set(self) -> None:
        self.h.write("index.html", "<html><body>Shop the Roast</body></html>")
        self.h.write("styles.css", "body{color:#2b1b12}")
        self.h.write("app.js", "console.log('Tico');")

    def test_the_entry_comes_from_the_brief_not_the_plan(self) -> None:
        from agentkernel.tools import _resolve_deliverable_path
        self._write_the_whole_set()
        got = _resolve_deliverable_path(
            self.h.ctx(), self.h.sub, f"jobs/{self.h.task.id}/styles.css")
        self.assertEqual(
            got, f"jobs/{self.h.task.id}/index.html",
            f"the brief declares the entry; the plan does not, and the "
            f"customer must still get the page (got {got})")


class TestTheQcVerdictRecordsTheEntry(unittest.TestCase):
    """v2.2.64: the QC's verdict is recorded against the ENTRY.

    The live proof: the QC reviewed the right files and wrote a
    meticulous verdict -- and recorded
    ``deliverable_path: jobs/<task>/app.js``. The brief explicitly
    forbids misreporting a non-entry file as the package, and the
    customer would have been pointed at the wrong file.
    """

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _SetHarness(self.tmp.name, pin=False)

    def tearDown(self) -> None:
        self.h.close()
        self.tmp.cleanup()

    def _write_the_whole_set(self) -> None:
        self.h.write("index.html", "<html><body>Shop the Roast</body></html>")
        self.h.write("styles.css", "body{color:#2b1b12}")
        self.h.write("app.js", "console.log('Tico');")

    def _rule(self, reported: str) -> dict:
        from agentkernel.tools import _qc_verdict
        ctx = self.h.ctx()
        ctx.role = "QC"
        ctx.current_subtask_id = self.h.sub.id
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_qc_verdict.fn({
                "verdict": "pass",
                "notes": "the page is good",
                "deliverable_path": reported,
                "subtask_id": self.h.sub.id,
            }, ctx))
        finally:
            loop.close()

    def test_a_non_entry_file_is_corrected_to_the_entry(self) -> None:
        self._write_the_whole_set()
        out = self._rule(f"jobs/{self.h.task.id}/app.js")
        self.assertEqual(
            out.get("deliverable_path"),
            f"jobs/{self.h.task.id}/index.html",
            f"the verdict recorded the wrong file: {out}")

    def test_the_entry_is_recorded_as_is(self) -> None:
        self._write_the_whole_set()
        out = self._rule(f"jobs/{self.h.task.id}/index.html")
        self.assertEqual(out.get("deliverable_path"),
                         f"jobs/{self.h.task.id}/index.html")


class TestTheOtherNineteenBriefsAreUnaffected(unittest.TestCase):
    """A brief that declares no files hands over exactly as before."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _SetHarness(self.tmp.name, declare=False)

    def tearDown(self) -> None:
        self.h.close()
        self.tmp.cleanup()

    def test_a_single_file_deliverable_still_hands_over_at_once(self) -> None:
        out = self.h.write("index.html", "<html><body>hi</body></html>")
        self.assertIn("qc_notified", out,
                      "a deliverable that declares one file must not be "
                      "held back")


if __name__ == "__main__":
    unittest.main()
