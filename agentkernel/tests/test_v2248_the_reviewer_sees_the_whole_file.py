"""v2.2.248: THE REVIEWER SEES THE WHOLE FILE IT IS JUDGING.

    v2.2.150 said it: "a deliverable that arrives cut is a deliverable
    the model cannot judge -- it may read a fragment as if it were the
    whole file and rule 'there is no such rule in the stylesheet' about
    a rule that is there."

The reviewer has NO read_file: the kernel puts the file's text in the
request. So a file that arrives cut is a file the reviewer cannot judge
-- and it says so, in the reviewer's own words:

    "the review request for this subtask carried no deliverable_content
     ... I will not pass code I have not seen and I will not guess at
     its contents."

Live proof -- the LumiGreet job (8d350c8a), the v2.2.247 build: the
reviewer's notes on frontend/src/App.tsx, 52,987 bytes on disk, attached
as 40,201 characters and marked as a fragment -- because the per-file cap
was a third of the reviewer's window, while the window had room for the
whole thing.

These tests fail on the pre-fix tree.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "agentkernel"))

from agentkernel.tools import _attach_deliverable_content  # noqa: E402


class _Ctx:
    """The little the attach helper touches of a context."""

    def __init__(self, root: Path, cid: str, task_id: str):
        self.company_id = cid
        self.current_task_id = task_id
        self.current_subtask_id = ""
        self.bus = None
        self.tasks = None
        self.root = root


class TestTheReviewerSeesTheWholeFile(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.addCleanup(self._restore_env)
        self.cid = "c1"
        self.task_id = "task-1"
        self.folder = (self.root / "companies" / self.cid / "workspace"
                       / "jobs" / self.task_id)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.ctx = _Ctx(self.root, self.cid, self.task_id)

    def _restore_env(self) -> None:
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    def _write(self, name: str, size: int) -> None:
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x" * size, encoding="utf-8")

    def _body(self, entry: str, files: list[str]) -> dict[str, Any]:
        return {
            "text": "Deliverable ready for review.",
            "deliverable_path": f"jobs/{self.task_id}/{entry}",
            "deliverable_manifest": {
                "files": [{"path": name,
                           "size": (self.folder / name).stat().st_size}
                          for name in files],
            },
        }

    def test_a_fifty_three_kilobyte_file_arrives_whole(self) -> None:
        """THE FIX. The live case: App.tsx, 52,987 bytes.

        The reviewer has no read_file, so a cut file is a file it cannot
        judge -- and it fails the piece for a file it never saw.
        """
        self._write("App.tsx", 52987)
        self._write("index.html", 1751)
        body = _attach_deliverable_content(
            self._body("App.tsx", ["App.tsx", "index.html"]), self.ctx)
        content = body.get("deliverable_content") or ""
        self.assertEqual(len(content), 52987,
                         "the file under review was cut to %d chars"
                         % len(content))
        self.assertNotIn("CUT BY THE KERNEL", content,
                         "the file under review was marked as a fragment")

    def test_a_file_that_cannot_fit_is_still_a_marked_fragment(self) -> None:
        """THE FIX. The window still bounds the request.

        A file bigger than the window is still shown as a fragment, and
        the fragment says so: a cut file that does not say it is cut is
        worse than no file.
        """
        self._write("huge.ts", 400000)
        body = _attach_deliverable_content(
            self._body("huge.ts", ["huge.ts"]), self.ctx)
        content = body.get("deliverable_content") or ""
        self.assertLess(len(content), 400000, "the window did not bound it")
        self.assertIn("CUT BY THE KERNEL", content,
                      "the fragment does not say it is a fragment")

    def test_the_other_files_of_the_set_still_arrive(self) -> None:
        """THE FIX. The reviewer still sees the set the file belongs to."""
        self._write("App.tsx", 52987)
        self._write("index.html", 1751)
        self._write("sw.js", 4905)
        body = _attach_deliverable_content(
            self._body("App.tsx", ["App.tsx", "index.html", "sw.js"]),
            self.ctx)
        extra = body.get("deliverable_files_content") or {}
        self.assertIn("index.html", extra,
                      "the other files of the set did not arrive: %r"
                      % (sorted(extra),))
        self.assertIn("sw.js", extra,
                      "the other files of the set did not arrive: %r"
                      % (sorted(extra),))


if __name__ == "__main__":
    unittest.main()
