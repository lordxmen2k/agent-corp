"""A revision must be REDONE, and a cap must survive a restart.

v2.2.69. Both of these were found by watching the live Tico Coffee
landing page (job ``fd52ea79``) fail to ship for two hours.

**The revision could never complete.** The QC rejected the first
version. The COO planned a revision (piece ``02e98658``). The worker
never finished it. The stall watchdog kept re-dispatching that piece
with this note::

    "Your file is already written at that path. The QC was never told
     about it. Send it to the QC now."

But the file at that path was the version the QC had already FAILED.
The worker went into verification mode, found the old defects, and
ended its turn without writing. The kernel was telling the worker to
hand over the very file it had been asked to replace, so the revision
could not finish.

The test is a hash, for the same reason a verdict is tied to a hash:
**has the file changed since the QC ruled on it?** Unchanged -> the
work was not redone. Changed -> the worker wrote a new version and the
only thing left is the hand-off.

**The cap was not a cap.** The stall watchdog's re-ask count lived in
memory, so every restart reset it. The old landing-page job
(``690829a3``) was re-dispatched at 20:04 and again at 20:07, and
because the company's workers are a SHARED POOL it pulled the
Programmer off the job the customer was waiting for: the Programmer
burned 25 iterations and its whole 30-call tool cap on the zombie while
the live job sat idle.

These tests fail on the old code: the watchdog said "send it to the QC"
for a revision whose file had not changed, and the re-ask count was
gone after a restart.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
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
from agentkernel.tools import _content_hash_bytes  # noqa: E402


class _Harness:
    """A task with one FAILED piece and one REVISION piece."""

    def __init__(self, tmp: str, file_content: str = "<html>old</html>"):
        self.root = Path(tmp)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        self.job_rel = f"jobs/{self.task.id}/index.html"
        self.folder = self.root / "companies" / "c1" / "workspace" / "jobs" / self.task.id
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "index.html").write_text(file_content, encoding="utf-8")

        old_spec: dict[str, Any] = {
            "brief": "Build it.",
            "output_path": self.job_rel,
        }
        self.old = Subtask.new(parent_id=self.task.id, assigned_to="Programmer",
                               title="Build", final=True, spec=old_spec)
        self.old.transition(SubtaskState.RUNNING, by="test")
        self.old.transition(SubtaskState.IN_QC, by="Programmer")
        self.old.transition(SubtaskState.FAILED, by="QC", note="the CSS does "
                              "not match the markup", force=True)
        self.old.last_verdict = "fail"
        self.old.deliverable_path = self.job_rel
        self.old.qc_content_hash = _content_hash_bytes(
            file_content.encode("utf-8"))
        self.store.save_subtask(self.old)

        rev_spec: dict[str, Any] = {
            "brief": "REVISION. Fix the class mismatch.",
            "output_path": self.job_rel,
            "revision_of": self.old.id,
            "qc_feedback": "the CSS does not match the markup",
        }
        self.rev = Subtask.new(parent_id=self.task.id, assigned_to="Programmer",
                               title="Revision", final=True, spec=rev_spec)
        self.rev.transition(SubtaskState.RUNNING, by="test")
        self.store.save_subtask(self.rev)

        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = "c1"
        self.inbox = self.bus.subscribe("Programmer")

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    def rewrite_the_file(self, content: str) -> None:
        (self.folder / "index.html").write_text(content, encoding="utf-8")

    def reask(self) -> dict[str, Any]:
        """Run the watchdog's re-ask for this task and return the body."""
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(self.bus._publish_stall_recovery(
                self.task.id, "Programmer",
                reason="the worker never handed the file to the QC",
                redispatch=True, with_file=True))
        finally:
            loop.close()

    def worker_messages(self) -> list[dict]:
        out = []
        while not self.inbox.empty():
            msg = self.inbox.get_nowait()
            if isinstance(msg.body, dict):
                out.append(msg.body)
        return out


class TestARevisionWhoseFileDidNotChangeMustBeRedone(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name)

    def tearDown(self):
        self.h.close()
        self._tmp.cleanup()

    def test_the_worker_is_told_to_redo_the_work(self):
        self.h.reask()
        messages = self.h.worker_messages()
        self.assertTrue(messages, "the worker must be woken")
        note = str(messages[0].get("note") or "")
        self.assertIn("REVISION", note)
        self.assertIn("rejected", note.lower())

    def test_the_worker_is_not_told_to_hand_over_the_rejected_file(self):
        self.h.reask()
        note = str(self.h.worker_messages()[0].get("note") or "")
        self.assertNotIn("Send it to the QC now", note)

    def test_the_rejected_file_is_not_offered_as_the_hand_off(self):
        self.h.reask()
        body = self.h.worker_messages()[0]
        self.assertNotIn("deliverable_path", body)
        self.assertTrue(body.get("needs_rewrite"))

    def test_a_rewritten_file_may_be_handed_over(self):
        self.h.rewrite_the_file("<html>new and better</html>")
        self.h.reask()
        body = self.h.worker_messages()[0]
        self.assertEqual(self.h.job_rel, body.get("deliverable_path"))
        self.assertIn("Send it to the QC now", str(body.get("note") or ""))

    def test_a_first_attempt_is_not_treated_as_a_revision(self):
        """Without revision_of the note is the ordinary hand-off."""
        h = self.h
        h.rev.spec.pop("revision_of", None)
        h.store.save_subtask(h.rev)
        h.reask()
        body = h.worker_messages()[0]
        self.assertIn("Send it to the QC now", str(body.get("note") or ""))


class TestTheReaskCapSurvivesARestart(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name)

    def tearDown(self):
        self.h.close()
        self._tmp.cleanup()

    def test_the_count_is_persisted(self):
        bus = self.h.bus
        bus._stall_reask_count[self.h.task.id] = 2
        bus._save_state()
        state = json.loads(
            (self.h.root / "messages.kernel_state.json").read_text(encoding="utf-8"))
        self.assertEqual(2, state.get("stall_reask_count", {}).get(self.h.task.id))

    def test_a_new_bus_restores_the_count(self):
        bus = self.h.bus
        bus._stall_reask_count[self.h.task.id] = 2
        bus._save_state()
        bus2 = MessageBus(self.h.root / "messages.jsonl")
        try:
            self.assertEqual(2, bus2._stall_reask_count.get(self.h.task.id))
        finally:
            try:
                bus2.close()
            except Exception:  # noqa: BLE001
                pass

    def test_a_restart_does_not_reset_the_cap(self):
        """A cap that a restart resets is not a cap."""
        bus = self.h.bus
        bus._stall_reask_count[self.h.task.id] = 3
        bus._save_state()
        bus2 = MessageBus(self.h.root / "messages.jsonl")
        try:
            self.assertEqual(3, bus2._stall_reask_count.get(self.h.task.id))
        finally:
            try:
                bus2.close()
            except Exception:  # noqa: BLE001
                pass


class TestTheWatchdogNamesTheDefectInsteadOfTheWorkerHuntingForIt(unittest.TestCase):
    """v2.2.70.

    The live symptom: the Programmer was told "your file is already
    written, send it to the QC now" and then spent its whole turn
    re-deriving the same facts with ``run_python`` -- grepping class
    names out of both files by hand, 25 iterations in, still not
    writing. It had called ``check_deliverable`` once and got the right
    answer, and then ignored it, because the message it was holding
    said the work was DONE.

    So the message has to say the work is not done and name the
    defect. The worker should never have to find a fact the kernel
    already has.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name)

    def tearDown(self):
        self.h.close()
        self._tmp.cleanup()

    def _make_it_a_web_set(self, html: str, css: str) -> None:
        h = self.h
        h.folder.mkdir(parents=True, exist_ok=True)
        (h.folder / "index.html").write_text(html, encoding="utf-8")
        (h.folder / "styles.css").write_text(css, encoding="utf-8")
        # the piece now declares the whole set
        spec = dict(h.rev.spec)
        spec.pop("revision_of", None)
        spec["deliverable_spec"] = {
            "required_files": ["index.html", "styles.css"],
            "entry": "index.html",
        }
        h.rev.spec = spec
        h.store.save_subtask(h.rev)

    def test_a_broken_set_is_named_in_the_message(self):
        self._make_it_a_web_set(
            "<html><body><div class='container'>x</div></body></html>",
            ".wrap { max-width: 1100px; }",
        )
        self.h.reask()
        body = self.h.worker_messages()[0]
        note = str(body.get("note") or "")
        self.assertIn("does not hang together", note)
        self.assertIn("wrap", note)
        self.assertTrue(body.get("needs_rewrite"))

    def test_a_consistent_set_is_still_handed_over(self):
        self._make_it_a_web_set(
            "<html><body><div class='container'>x</div></body></html>",
            ".container { max-width: 1100px; }",
        )
        self.h.reask()
        body = self.h.worker_messages()[0]
        self.assertIn("Send it to the QC now", str(body.get("note") or ""))
        self.assertFalse(body.get("needs_rewrite"))

    def test_a_set_that_is_not_a_web_set_is_not_invented_a_problem(self):
        self._make_it_a_web_set(
            "<html><body>plain</body></html>",
            "body { margin: 0; }",
        )
        self.h.reask()
        body = self.h.worker_messages()[0]
        self.assertIn("Send it to the QC now", str(body.get("note") or ""))


if __name__ == "__main__":
    unittest.main()
