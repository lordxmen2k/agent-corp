"""v2.2.149: THE REVIEWER SEES THE WHOLE DELIVERABLE, ON EVERY PATH.

THE LIVE DEFECT
---------------
The stress run on the deployed v2.2.148 build ran the drip-arcade brief
and the job's own record says what happened.

The piece was handed over TWICE.

The **auto hand-over** sent the reviewer the manifest, the package and
all three files. Then the **stall recovery** sent a second request with
the entry point and nothing else -- no file list, no other files -- so
the reviewer was judging a third of a three-file deliverable. That is
v2.2.55's rule ("the reviewer must see the WHOLE deliverable") broken
on one path.

And the manifest it did get described the package as it was when the
worker handed over, which was nine minutes before the worker's last
write. So the reviewer saw a file list that did not describe the files
it was judging, and it failed the piece over a **stale archive** -- and
told the worker to rebuild it.

Rebuilding the archive is the KERNEL's job. It does it again when the
job ships (v2.2.71), so the customer never receives stale bytes -- but a
worker told to rebuild the archive burns its budget looking for a job
that does not exist (the live failure in ``changes.py``: "a brief that
tells a worker to ... regenerate ``deliverable.zip`` and its manifest is
not describing the CONTENT of the deliverable -- it is describing work
the kernel does").

THE RULE
--------
There is ONE builder for what the reviewer is shown, and every path that
asks for a review uses it:

* the package is rebuilt NOW, so the file list describes the files as
  they are at the moment of the review;
* every file's TEXT is read NOW and goes with the list; and
* the reviewer is told what the archive is -- the kernel's, and not part
  of what the customer judges.

A SECOND DEFECT, FOUND WHILE WRITING THE FIX
---------------------------------------------
The first draft of the builder cleared the request and refilled it from
the attach helper. The helper returns the REQUEST ITSELF when it could
not read the file -- the file is missing, or the reported path is not a
file -- so clearing it and updating it from itself emptied the request.
The reviewer would have got no text, no path and no file list: exactly
the "there is nothing here to review" that v2.2.135 worked to remove.

So the request is replaced only when the helper really read a file.
``test_a_missing_file_does_not_wipe_the_request`` holds that line, and
it was proved to have teeth: with the guard removed it is the ONE test
in this file that fails.

These tests fail on the pre-fix tree (v2.2.148).
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "agentkernel"))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext, _send_message  # noqa: E402

BRIEF = (
    "Build the Tico Coffee landing page. It must open and work by "
    "double-clicking index.html from disk (file://)\n"
    "\n"
    "Deliverable contract:\n"
    "  files: index.html, styles.css, app.js\n"
    "  entry: index.html\n"
    "  package: zip\n"
)


class _StubState:
    """The little the send_message tool touches of the agent state."""

    def get(self, *_a: Any, **_k: Any) -> Any:
        return None

    def set(self, *_a: Any, **_k: Any) -> None:
        return None


class _Job:
    """A job with a three-file deliverable, and a piece that owns it."""

    def __init__(self, tmp: str):
        self.root = Path(tmp)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("the landing page", spec={"text": BRIEF},
                             created_by="test")
        self.store.save(self.task)
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="Build the page", final=True,
            spec={"brief": BRIEF,
                  "assignment": "Write the three files.",
                  "output_path": f"jobs/{self.task.id}/index.html"})
        self.store.save_subtask(self.sub)
        self.folder = (self.root / "companies" / self.cid / "workspace" / "jobs"
                       / self.task.id)
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "index.html").write_text(
            "<html><body>Shop</body></html>", encoding="utf-8")
        (self.folder / "styles.css").write_text("body{color:#111}", encoding="utf-8")
        (self.folder / "app.js").write_text("console.log('Shop');", encoding="utf-8")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = self.cid
        self.qc = self.bus.subscribe("QC")

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    def tool_ctx(self) -> ToolContext:
        return ToolContext(
            role="Programmer", company_id=self.cid, bus=self.bus,
            tasks=self.store, state=_StubState(), meter=None,
            current_task_id=self.task.id, current_subtask_id=self.sub.id)


class TestTheReviewerSeesTheWholeDeliverable(unittest.TestCase):
    """The reviewer's view is ONE thing, whatever path asked for it."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.job = _Job(self.tmp.name)
        self.addCleanup(self.job.close)

    def _stall_request(self) -> dict[str, Any]:
        """The stall recovery's re-request for a review."""
        self.job.sub.transition(SubtaskState.IN_QC, by="kernel",
                                note="handed over")
        self.job.sub.deliverable_path = f"jobs/{self.job.task.id}/index.html"
        self.job.store.save_subtask(self.job.sub)
        asyncio.run(self.job.bus._publish_stall_recovery(
            self.job.task.id, "QC", reason="the reviewer did not answer"))
        msg = self.job.qc.get_nowait()
        return dict(msg.body or {})

    def test_the_stall_recovery_shows_the_whole_set(self) -> None:
        """THE defect: the second request carried the entry point only."""
        body = self._stall_request()
        manifest = body.get("deliverable_manifest") or {}
        listed = [f.get("path") for f in (manifest.get("files") or [])]
        self.assertIn(
            "styles.css", listed,
            f"the reviewer was not shown the file list: {listed}")
        self.assertIn(
            "app.js", listed,
            f"the reviewer was not shown the file list: {listed}")
        extra = body.get("deliverable_files_content")
        self.assertIsInstance(
            extra, dict,
            "the reviewer was shown the entry point and none of the other "
            "files -- a third of a three-file deliverable")
        self.assertIn("styles.css", extra or {})
        self.assertIn("app.js", extra or {})

    def test_the_file_list_describes_the_files_as_they_are(self) -> None:
        """The package is rebuilt NOW, so the list is not a stale snapshot."""
        body = self._stall_request()
        manifest = body.get("deliverable_manifest") or {}
        listed = {f.get("path"): f.get("size")
                  for f in (manifest.get("files") or [])}
        self.assertTrue(listed, "the reviewer was shown no file list at all")
        for name, size in listed.items():
            path = self.job.folder / str(name)
            self.assertTrue(path.is_file(),
                            f"the list names a file that is not there: {name}")
            self.assertEqual(
                path.stat().st_size, size,
                f"the list describes {name} as {size} bytes and the file is "
                f"{path.stat().st_size} bytes -- the reviewer would judge a "
                "file that is not the deliverable")

    def test_the_reviewer_is_told_the_package_is_the_kernels(self) -> None:
        """The archive is not the deliverable, and rebuilding it is not
        the worker's job."""
        body = self._stall_request()
        note = str(body.get("package_note") or "")
        self.assertIn("KERNEL", note,
                      "the reviewer was not told who owns the package")
        self.assertIn("Do not ask for the package to be rebuilt", note,
                      "the reviewer may still ask the worker to do the "
                      "kernel's work")

    def test_the_workers_own_hand_over_shows_the_whole_set(self) -> None:
        """The worker hands the job over itself: the same reviewer's view."""
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(_send_message.fn({
                "to": "QC", "kind": "request",
                "body": {"text": "ready",
                         "deliverable_path":
                             f"jobs/{self.job.task.id}/index.html",
                         "subtask_id": self.job.sub.id},
            }, self.job.tool_ctx()))
        finally:
            loop.close()
        msg = self.job.qc.get_nowait()
        body = dict(msg.body or {})
        extra = body.get("deliverable_files_content")
        self.assertIsInstance(
            extra, dict,
            "the reviewer was shown the entry point and none of the other "
            "files -- a third of a three-file deliverable")
        self.assertIn("styles.css", extra or {})
        self.assertIn("app.js", extra or {})

    def test_a_stale_copy_of_a_file_is_replaced(self) -> None:
        """The reviewer's copy is read NOW, not carried over.

        The same job folder, re-read at the moment of the review: a
        reviewer that is handed a file's text from before the last write
        is judging the wrong file.
        """
        (self.job.folder / "styles.css").write_text(
            "body{color:#f00}", encoding="utf-8")
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(_send_message.fn({
                "to": "QC", "kind": "request",
                "body": {"text": "ready",
                         "deliverable_path":
                             f"jobs/{self.job.task.id}/index.html",
                         "subtask_id": self.job.sub.id,
                         "deliverable_files_content": {
                             "styles.css": "body{color:#000} /* STALE */"},
                         },
            }, self.job.tool_ctx()))
        finally:
            loop.close()
        msg = self.job.qc.get_nowait()
        body = dict(msg.body or {})
        extra = body.get("deliverable_files_content") or {}
        self.assertNotIn(
            "STALE", str(extra.get("styles.css") or ""),
            "the reviewer was handed a copy of the file from before its "
            "last write")
        self.assertIn(
            "#f00", str(extra.get("styles.css") or ""),
            "the reviewer was not handed the file as it is now")

    def test_a_missing_file_does_not_wipe_the_request(self) -> None:
        """A file that is NOT there must not empty the review request.

        The attach helper returns the request itself when it could not
        read the file. Replacing the request with a copy of itself must
        not clear it -- or the reviewer gets no text, no path and no file
        list, and can only rule "there is nothing here to review".
        """
        (self.job.folder / "index.html").unlink()
        body = self._stall_request()
        self.assertTrue(
            str(body.get("text") or "").strip(),
            "the review request was emptied: the reviewer would get "
            "nothing to judge")
        self.assertTrue(
            body.get("deliverable_path"),
            "the review request lost the path it named")


if __name__ == "__main__":
    unittest.main()
