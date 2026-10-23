"""One path, and one place that decides a hand-off is ready.

v2.2.90 and v2.2.91.

THE DEFECT (v2.2.90)
--------------------
The kernel resolves a deliverable under
``<data>/companies/<cid>/workspace/jobs/<task_id>/``. The worker's CWD is
the COMPANY ROOT, so the relative path ``jobs/<task_id>/index.html`` means
``<data>/companies/<cid>/jobs/<task_id>/index.html`` to the worker. Two
answers to "where does this file live".

And an ABSOLUTE path was worse: ``write_file`` did ``base / path``, and
pathlib DISCARDS ``base`` when the right-hand side is absolute. So an
absolute path wrote outside the workspace, where the kernel never looks.

Live proof: the Tico Coffee revision (``fd52ea79``). The revision
assignment still carried an absolute job path from the inherited brief,
the worker wrote to it three times (and hit ``FileNotFoundError`` once the
stale copy was deleted), and the kernel was reading a different folder the
whole time. The job could not ship.

THE DEFECT (v2.2.91)
--------------------
The kernel's auto hand-off checked that a web deliverable hangs together
before the reviewer saw it. The worker's OWN ``send_message(to="QC")`` did
not -- so a worker that handed the file over itself bypassed the rule.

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


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class _Harness:
    """A landing-page job: index.html + styles.css + app.js."""

    def __init__(self, tmp: str):
        self.root = Path(tmp)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = self.cid
        self.task = Task.new("job", spec={"brief": "Build the page."},
                              created_by="OWNER")
        self.store.save(self.task)
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="Build the landing page", final=True,
            spec={
                "brief": "Build the page.",
                "output_path": f"jobs/{self.task.id}/index.html",
                "package_format": "zip",
                "deliverable_spec": {
                    "required_files": ["index.html", "styles.css", "app.js"],
                    "entry": "index.html",
                },
            },
        )
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(self.sub)
        self.workspace = (self.root / "companies" / self.cid / "workspace")
        self.folder = self.workspace / "jobs" / self.task.id
        self.folder.mkdir(parents=True, exist_ok=True)

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def write_a_consistent_set(self) -> None:
        (self.folder / "index.html").write_text(
            "<html><body><div class=\"wrap\">"
            "<h1 class=\"title\">Tico</h1></div></body></html>",
            encoding="utf-8")
        (self.folder / "styles.css").write_text(
            ".wrap { max-width: 1100px; }\n.title { font-size: 3rem; }",
            encoding="utf-8")
        (self.folder / "app.js").write_text(
            "console.log('page');", encoding="utf-8")

    def write_an_inconsistent_set(self) -> None:
        """The live shape: the page and the stylesheet disagree."""
        (self.folder / "index.html").write_text(
            "<html><body><div class=\"container\">"
            "<h1 class=\"site-title\">Tico</h1></div></body></html>",
            encoding="utf-8")
        (self.folder / "styles.css").write_text(
            ".wrap { max-width: 1100px; }\n.wordmark-name { font-weight: 700; }",
            encoding="utf-8")
        (self.folder / "app.js").write_text(
            "console.log('page');", encoding="utf-8")

    def ctx(self, role: str = "Programmer") -> ToolContext:
        return ToolContext(
            role=role, company_id=self.cid, bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=self.sub.id, turn_written_paths=set(),
        )


class TestOnePath(unittest.TestCase):
    """v2.2.90: the kernel and the worker mean the same folder."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name)

    def tearDown(self):
        self.h.close()
        self._tmp.cleanup()

    def _write(self, path: str, content: str) -> dict:
        from agentkernel.tools import _write_file
        ctx = self.h.ctx()
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                _write_file.fn({"path": path, "content": content}, ctx))
        finally:
            loop.close()

    def test_an_absolute_path_outside_the_job_is_refused(self):
        """THE LIVE DEFECT: the worker wrote where the kernel does not read.

        The old layout -- ``<company>/jobs/<task>/`` -- is the one the
        worker's CWD makes look right. It is not where the kernel reads.
        """
        stale = (self.h.root / "companies" / self.h.cid / "jobs"
                 / self.h.task.id / "index.html")
        out = self._write(str(stale), "<html>draft</html>")
        self.assertIn("refused", out, out)
        self.assertIn(f"jobs/{self.h.task.id}/index.html", str(out),
                      "the refusal must name the ONE path that works")
        self.assertFalse(stale.exists(),
                         "the file must not be written outside the job folder")

    def test_an_absolute_path_inside_the_job_folder_is_accepted(self):
        """The same folder, said two ways, is the same folder."""
        target = self.h.folder / "index.html"
        out = self._write(str(target), "<html>draft</html>")
        self.assertNotIn("refused", out, out)
        self.assertNotIn("error", out, out)
        self.assertTrue(target.is_file(),
                        "the file must land where the kernel reads it")

    def test_a_bare_filename_still_lands_in_the_job_folder(self):
        """THE OLD CASE MUST KEEP WORKING."""
        out = self._write("index.html", "<html>draft</html>")
        self.assertNotIn("refused", out, out)
        self.assertTrue((self.h.folder / "index.html").is_file())

    def test_the_relative_job_path_still_works(self):
        """THE OLD CASE MUST KEEP WORKING."""
        out = self._write(f"jobs/{self.h.task.id}/index.html", "<html>d</html>")
        self.assertNotIn("refused", out, out)
        self.assertTrue((self.h.folder / "index.html").is_file())


class TestTheQCHandOffIsGated(unittest.TestCase):
    """v2.2.91: the worker cannot hand a broken page to the reviewer."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name)

    def tearDown(self):
        self.h.close()
        self._tmp.cleanup()

    def _send_to_qc(self) -> dict:
        from agentkernel.tools import _send_message
        ctx = self.h.ctx()
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_send_message.fn({
                "to": "QC",
                "kind": "request",
                "body": {
                    "text": "the page is ready",
                    "deliverable_path": f"jobs/{self.h.task.id}/index.html",
                },
            }, ctx))
        finally:
            loop.close()

    def test_an_inconsistent_deliverable_is_not_handed_to_the_reviewer(self):
        """THE DEFECT: the explicit hand-off bypassed the check."""
        self.h.write_an_inconsistent_set()
        out = self._send_to_qc()
        self.assertIn("refused", out, out)
        self.assertEqual("inconsistent_deliverable", out.get("refused"), out)
        self.assertTrue(out.get("problems"),
                        "the refusal must say what is wrong")

    def test_a_consistent_deliverable_is_handed_over(self):
        """THE OLD CASE MUST KEEP WORKING."""
        self.h.write_a_consistent_set()
        out = self._send_to_qc()
        self.assertNotIn("refused", out, out)
        self.assertNotIn("error", out, out)


class TestAReadIsContainedByTheCompany(unittest.TestCase):
    """v2.2.90: ``read_file`` did ``base / path`` -- and pathlib discards
    ``base`` for an absolute path, so a worker could name any file on the
    machine."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name)

    def tearDown(self):
        self.h.close()
        self._tmp.cleanup()

    def _read(self, path: str) -> dict:
        from agentkernel.tools import _read_file
        ctx = self.h.ctx()
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                _read_file.fn({"path": path}, ctx))
        finally:
            loop.close()

    def test_an_absolute_read_outside_the_company_is_refused(self):
        outside = Path(os.environ.get("SYSTEMROOT", "C:/Windows")) / "hosts"
        out = self._read(str(outside))
        self.assertIn("refused", out, out)
        self.assertNotIn("content", out, out)

    def test_an_absolute_read_inside_the_company_is_allowed(self):
        (self.h.folder / "notes.md").write_text("hello", encoding="utf-8")
        out = self._read(str(self.h.folder / "notes.md"))
        self.assertNotIn("refused", out, out)
        self.assertIn("hello", str(out.get("content") or ""))


class TestAnImageIsCheckedAsAnImage(unittest.TestCase):
    """v2.2.92: a poster that is not a poster must fail."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name)

    def tearDown(self):
        self.h.close()
        self._tmp.cleanup()

    def test_a_text_file_named_png_fails_the_deterministic_check(self):
        from agentkernel.tools import _run_deterministic_checks
        broken = self.h.folder / "poster.png"
        broken.write_text("this is not a picture", encoding="utf-8")
        failures = _run_deterministic_checks(
            f"jobs/{self.h.task.id}/poster.png", {"file_exists": True},
            company_id=self.h.cid, task_id=self.h.task.id)
        self.assertTrue(failures,
                        "a .png whose bytes are not a PNG must fail the check")


class TestTheReviewerSeesTheBeforeState(unittest.TestCase):
    """v2.2.98: a reviewer judging a CHANGE needs both sides of it.

    Live proof: the Tico Coffee revision rewrote the page instead of
    editing it. The reviewer's verdict was right -- "the requested
    change is not implemented and the page was rewritten instead of
    edited" -- but it had to be inferred from the new file alone. The
    change request had already snapshotted what the customer received,
    so the before-state was on disk all along.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name)
        # A change request that points at this piece.
        from agentkernel.changes import (
            STATUS_WORKING, ChangeRequest, ChangeRequestStore, store_path,
            version_dir,
        )
        self.crs = ChangeRequestStore(store_path(self.h.cid))
        self.cr = ChangeRequest(id="cr1", task_id=self.h.task.id,
                                kind="change", text="centre the hero",
                                requested_by="OWNER", created_at=1.0,
                                status=STATUS_WORKING, version=2,
                                subtask_id=self.h.sub.id)
        self.crs.add(self.cr)
        self.h.sub.spec["change_request"] = "cr1"
        self.h.store.save_subtask(self.h.sub)
        # The snapshot of what the customer received.
        v1 = version_dir(self.h.cid, self.h.task.id, 1)
        v1.mkdir(parents=True, exist_ok=True)
        (v1 / "index.html").write_text(
            "<html><body><div class=\"wrap\">APPROVED PAGE</div></body></html>",
            encoding="utf-8")
        (v1 / "styles.css").write_text(".wrap{color:#111}", encoding="utf-8")
        (v1 / "app.js").write_text("console.log('page');", encoding="utf-8")
        (self.h.folder / "index.html").write_text(
            "<html><body><div class=\"wrap\">REWRITTEN PAGE</div></body></html>",
            encoding="utf-8")
        (self.h.folder / "styles.css").write_text(".wrap{color:#111}",
                                                  encoding="utf-8")
        (self.h.folder / "app.js").write_text("console.log('page');",
                                              encoding="utf-8")

    def tearDown(self):
        self.h.close()
        self._tmp.cleanup()

    def _qc_request_body(self) -> dict:
        """The body the kernel actually published to the QC."""
        import json
        log = self.h.root / "messages.jsonl"
        bodies = []
        for line in log.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception:  # noqa: BLE001
                continue
            if str(msg.get("to_role") or msg.get("to") or "") == "QC":
                body = msg.get("body")
                if isinstance(body, dict):
                    bodies.append(body)
        self.assertTrue(bodies, "no QC request was published")
        return bodies[-1]

    def _send_to_qc(self) -> dict:
        from agentkernel.tools import _send_message
        ctx = self.h.ctx()
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_send_message.fn({
                "to": "QC",
                "kind": "request",
                "body": {
                    "text": "the page is ready",
                    "deliverable_path": f"jobs/{self.h.task.id}/index.html",
                },
            }, ctx))
        finally:
            loop.close()

    def test_the_reviewer_gets_the_previous_version(self):
        out = self._send_to_qc()
        self.assertTrue(out.get("sent"), out)
        body = self._qc_request_body()
        previous = body.get("deliverable_previous_content")
        self.assertIsNotNone(previous,
                             "the reviewer must get the before-state: %s" % body)
        self.assertIn("APPROVED PAGE", str(previous))

    def test_a_first_delivery_has_no_before_state(self):
        """There is no before-state for work that was done once."""
        from agentkernel.tools import _send_message
        self.h.sub.spec.pop("change_request", None)
        self.h.store.save_subtask(self.h.sub)
        ctx = self.h.ctx()
        loop = asyncio.new_event_loop()
        try:
            out = loop.run_until_complete(_send_message.fn({
                "to": "QC",
                "kind": "request",
                "body": {
                    "text": "the page is ready",
                    "deliverable_path": f"jobs/{self.h.task.id}/index.html",
                },
            }, ctx))
        finally:
            loop.close()
        self.assertTrue(out.get("sent"), out)
        body = self._qc_request_body()
        self.assertIsNone(body.get("deliverable_previous_content"))


if __name__ == "__main__":
    unittest.main()
