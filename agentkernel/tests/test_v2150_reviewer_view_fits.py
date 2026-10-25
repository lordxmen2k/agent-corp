"""v2.2.150: THE REVIEWER'S VIEW FITS IN THE REVIEWER'S WINDOW.

THE LIVE DEFECT
---------------
The drip-arcade brief on the deployed v2.2.148 build. The review
request was built and sent, and the reviewer said this about it:

    my copy of styles.css is truncated from the `.overlay {` rule
    onward. I have everything up to:
        .overlay { position: absolute; inset: 0; display: flex; ...
        justify-content: center; gap: 10px
    ...and nothing after that point.

The reviewer was right, and the cut was OURS.

The body the kernel built was **25,924 chars**. The window an event
body is rendered into is **24,000 chars** (``_MAX_EVENT_CHARS``). The
window cut 1,924 chars off the end -- and the cut landed in the middle
of the ``.overlay`` rule, byte-for-byte where the reviewer said its
copy stopped. The reviewer spent a turn asking the worker to paste the
rest of the file.

Why the body overflowed: the per-file caps (16,000 for the entry
point, 8,000 for the others) were sized for the OLD window, but they
only bound the NON-entry files. The drip-arcade deliverable's entry
point was the big one -- ``game.js`` at 14,083 chars -- so the caps
never bit, and the body grew to 25,924 chars against a 24,000 window.

THE RULE
--------
Two numbers, one place, sized against each other:

* the WINDOW an event body is rendered into (``agent.event_window``,
  the numbers in ``budgets.py``): the general window for an
  assignment, and the reviewer's window for a body that carries the
  deliverable; and
* the ATTACHMENT (``tools._attach_deliverable_content``): what the
  kernel puts in the body, cut to what the window can hold.

And the rule that makes the two safe together: **a cut file says it is
a cut.** A fragment that looks like a file is worse than no file -- the
reviewer may rule "there is no such rule in the stylesheet" about a
rule that IS there.

These tests fail on the pre-fix tree (v2.2.148).
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "agentkernel"))

from agentkernel import budgets  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.tools import _attach_deliverable_content  # noqa: E402

try:
    from agentkernel.agent import event_window  # noqa: E402
except ImportError:  # the pre-fix tree has no such answer
    def event_window(body: Any) -> int:  # type: ignore[misc]
        """The pre-fix window: one number for every event."""
        return 24000


class _Ctx:
    """The little the attach helper touches of a context."""

    def __init__(self, root: Path, cid: str, task_id: str):
        self.company_id = cid
        self.current_task_id = task_id
        self.current_subtask_id = ""
        self.bus = None
        self.tasks = None
        self.root = root


class TestTheReviewersViewFits(unittest.TestCase):
    """The attachment and the window are sized against each other."""

    # The drip-arcade deliverable, at its real sizes.
    GAME_JS = 14083
    INDEX_HTML = 1610
    STYLES_CSS = 4284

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
        (self.folder / name).write_text("x" * size, encoding="utf-8")

    def _body(self, entry: str, files: list[str],
              brief_chars: int = 0) -> dict[str, Any]:
        body: dict[str, Any] = {
            "text": "Deliverable ready for review.",
            "deliverable_path": f"jobs/{self.task_id}/{entry}",
            "deliverable_manifest": {
                "files": [{"path": name,
                           "size": (self.folder / name).stat().st_size}
                          for name in files],
            },
        }
        if brief_chars:
            # The live request carried the brief and the requirements.
            body["brief"] = "b" * brief_chars
            body["requirements"] = ["r" * 400] * 2
        return body

    def _drip_arcade(self) -> dict[str, Any]:
        """The live shape: a big ENTRY file and a real brief."""
        self._write("game.js", self.GAME_JS)
        self._write("index.html", self.INDEX_HTML)
        self._write("styles.css", self.STYLES_CSS)
        return self._body("game.js",
                           ["game.js", "index.html", "styles.css"],
                           brief_chars=5000)

    # -- the window ---------------------------------------------------

    def test_the_reviewer_gets_a_window_of_its_own(self) -> None:
        """A body that carries the deliverable is not cut at 24,000."""
        big = "y" * 60000
        event = Message.new(from_role="Programmer", to_role="QC",
                            kind=MessageKind.REQUEST,
                            body={"text": "ready", "deliverable_content": big})
        from agentkernel.agent import _format_event
        rendered = _format_event(event)
        self.assertIn(big[:2000], rendered,
                      "the deliverable was cut out of the review request")
        self.assertNotIn("[truncated", rendered,
                         "the review request was cut: the reviewer would "
                         "judge a fragment")

    def test_an_assignment_still_has_the_general_window(self) -> None:
        """The assignment's window did not move."""
        from agentkernel.agent import _format_event
        event = Message.new(from_role="COO", to_role="Programmer",
                            kind=MessageKind.REQUEST,
                            body={"text": "z" * 60000})
        rendered = _format_event(event)
        self.assertIn("[truncated", rendered,
                      "the general window stopped protecting the prompt")
        self.assertLessEqual(len(rendered), 24200,
                             "the general window grew")

    def test_the_window_and_the_attachment_are_one_number(self) -> None:
        """One place owns both numbers, so they cannot drift."""
        self.assertTrue(hasattr(budgets, "MAX_REVIEW_EVENT_CHARS"),
                        "the reviewer's window does not exist")
        self.assertGreater(budgets.MAX_REVIEW_EVENT_CHARS,
                           budgets.MAX_EVENT_CHARS)
        self.assertLessEqual(budgets.MAX_REVIEW_FILE_CHARS,
                             budgets.MAX_REVIEW_EVENT_CHARS)

    # -- the attachment ------------------------------------------------

    def test_the_attached_review_fits_the_window(self) -> None:
        """What the kernel attaches is what the window can hold.

        This is the LIVE case: the drip-arcade review, with its brief
        and its requirements. The pre-fix body was 25,924 chars against
        a 24,000 window, and the cut landed in the middle of
        styles.css.
        """
        body = self._drip_arcade()
        out = _attach_deliverable_content(body, self.ctx)
        window = event_window(out)
        rendered = json.dumps(out)
        self.assertLessEqual(
            len(rendered), window,
            f"the review body is {len(rendered)} chars and the window is "
            f"{window}: the tail would be cut off the end of the last "
            "file, and the reviewer would judge a fragment")

    def test_the_live_case_overflowed_before_the_fix(self) -> None:
        """The live numbers, on the old window, really did overflow."""
        body = self._drip_arcade()
        out = _attach_deliverable_content(body, self.ctx)
        rendered = json.dumps(out)
        self.assertGreater(
            len(rendered), 24000,
            "the reproduction does not overflow the old window, so it does "
            "not reproduce the defect")
        self.assertGreater(len(rendered), 24000,
                           "the pre-fix body did not overflow")

    def test_a_fit_set_is_shown_whole(self) -> None:
        """Files that fit are shown WHOLE -- not cut to a legacy cap."""
        self._write("index.html", 12000)
        self._write("styles.css", 12000)
        self._write("game.js", 12000)
        body = self._body("game.js", ["game.js", "index.html", "styles.css"])
        out = _attach_deliverable_content(body, self.ctx)
        extra = out.get("deliverable_files_content") or {}
        self.assertEqual(len(out.get("deliverable_content") or ""), 12000,
                         "the entry file was cut even though the window "
                         "had room for it")
        for name in ("index.html", "styles.css"):
            shown = extra.get(name) or ""
            self.assertEqual(len(shown), 12000,
                             f"{name} was cut to {len(shown)} chars even "
                             "though the window had room for it")
            self.assertNotIn("CUT BY THE KERNEL", shown,
                             f"{name} was marked as a fragment")

    def test_a_file_that_does_not_fit_says_it_is_cut(self) -> None:
        """A fragment must never look like a whole file."""
        self._write("index.html", 1000)
        self._write("huge.css", 900000)
        body = self._body("index.html", ["index.html", "huge.css"])
        out = _attach_deliverable_content(body, self.ctx)
        extra = out.get("deliverable_files_content") or {}
        shown = extra.get("huge.css") or ""
        self.assertTrue(shown, "the file was not attached at all")
        self.assertLess(len(shown), 900000, "the file was not cut")
        self.assertIn("CUT BY THE KERNEL", shown,
                      "a cut file was shown without saying it was cut")
        self.assertIn("900000", shown,
                      "the cut file does not say how big the file really is")

    def test_the_marker_names_the_file_and_the_real_size(self) -> None:
        """The marker is specific: which file, and how much of it."""
        self._write("index.html", 1000)
        self._write("huge.css", 500000)
        body = self._body("index.html", ["index.html", "huge.css"])
        out = _attach_deliverable_content(body, self.ctx)
        extra = out.get("deliverable_files_content") or {}
        shown = extra.get("huge.css") or ""
        self.assertIn("huge.css", shown,
                      "the marker does not name the file it cut")
        self.assertIn("FRAGMENT", shown,
                      "the marker does not say it is a fragment")


if __name__ == "__main__":
    unittest.main()
