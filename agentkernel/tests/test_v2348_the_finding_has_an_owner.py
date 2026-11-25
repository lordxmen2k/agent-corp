"""THE FINDING HAS AN OWNER (v2.2.348).

Found LIVE on the build that ships (v2.2.347), 2026-11-25: the Beacon &
Form eval job (``9e63195d``) -- a brief that declares THREE files -- wrote
all three, and then could not ship for a reason that had nothing to do
with the file that was being handed over.

WHAT HAPPENED (the container's clock)

  11:46:57  the stylesheet piece PASSES the QC (5,706 bytes)
  11:50:42  the script piece writes its file (15,729 bytes)
  11:52:55  the kernel's own consistency check refuses the SCRIPT's
            hand-over -- "the stylesheet has a rule for 'app-footer' but
            nothing in the page uses that class" -- and it asks the
            SCRIPT's worker to fix it
  11:53:05  the same refusal, the same ask; the script piece stays
            `running` and the delivery gate keeps saying "a subtask QC
            has not ruled on yet"
  12:41     the runner gives up: the job shipped nothing

The defect is in the STYLESHEET -- two rules for classes the page never
uses -- and the stylesheet's piece had already PASSED. The script's
worker cannot fix it by changing the script. And the script piece's
hand-over was refused for ever, so the job could neither finish nor fail.

THE DEFECT IN THE KERNEL

There are TWO paths for ONE decision -- "does this deliverable hang
together?" -- and they disagree:

  * the BUS path (v2.2.174) scopes the problems to the files the PIECE
    owns, with ``problems_for_owned_files``;
  * the AUTO HAND-OFF path (v2.2.68) takes EVERY error in the set and
    refuses the hand-over on it.

So the rule the kernel already has -- "a finding that names a file is
that file's problem" -- was applied on one path and not on the other.
One rule, two readers, and they disagree. The same shape as the
"two contracts fighting over one function" of v2.2.347, with the
consequences split in the wrong place: the reader was split, and the
ASK went with the whole set.

THE FIX

1. The auto hand-off's problems are the PIECE's problems, read with the
   SAME reader the bus uses. A piece that owns one file of the set is
   not held hostage to a defect in another file; the reviewer is the
   judge of the set, and the reviewer has the whole package.
2. A worker may not rewrite a file its piece does not own. The
   write-once exception exists for the rejected draft, and it listed the
   WHOLE declared set -- so the script's worker rewrote the PAGE (another
   piece's file) and made the set disagreeer, not agreeer.

These tests fail on the old tree on the ASSERTION.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402

PAGE = (
    "<html><head><link rel=\"stylesheet\" href=\"styles.css\"></head>"
    "<body><main><h1>Invoice</h1><p>hi</p></main>"
    "<script src=\"app.js\"></script></body></html>"
)
#: The stylesheet has rules for two classes the page never uses. This is
#: the live defect, byte for byte in shape: the finding belongs to the
#: STYLESHEET.
STYLESHEET = (
    ".app-footer { color: #333333; }\n"
    ".app-title { font-size: 2rem; }\n"
)
SCRIPT = (
    "window.addEventListener('DOMContentLoaded', function () {"
    " window.BeaconFormChecker = {}; });\n"
)
FILES = {"index.html": PAGE, "styles.css": STYLESHEET, "app.js": SCRIPT}


class _Stub:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class _Harness:
    """A job with three declared files and a PIECE PER FILE, as the live job
    had: one piece per file, and ONE final piece -- the Integrator's, whose
    path is the job FOLDER -- that ships the set."""

    def __init__(self, tmp: str):
        self.root = Path(tmp)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.task.spec = {
            "brief": "Build the offline invoice checker.",
            "output_path": f"jobs/{self.task.id}/index.html",
            "deliverable_spec": {
                "required_files": ["index.html", "styles.css", "app.js"],
                "entry": "index.html",
            },
        }
        self.store.save(self.task)
        folder = self.folder()
        folder.mkdir(parents=True, exist_ok=True)
        for name, content in FILES.items():
            (folder / name).write_text(content, encoding="utf-8")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = "c1"
        self.subs: dict[str, Any] = {}
        for owner in ("index.html", "styles.css", "app.js"):
            self.subs[owner] = self._piece(owner, final=False)
        # The shipper: the piece whose path is the job FOLDER.
        self.subs["*"] = self._piece("*", final=True)

    def _piece(self, owner: str, *, final: bool) -> Any:
        path = (f"jobs/{self.task.id}/" if owner == "*"
                else f"jobs/{self.task.id}/{owner}")
        sub = Subtask.new(
            parent_id=self.task.id,
            assigned_to=("Integrator" if owner == "*" else "Programmer"),
            title=f"Write {owner}", final=final,
            spec={"brief": "Write ONE file: %s" % path, "output_path": path})
        sub.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(sub)
        return sub

    def folder(self) -> Path:
        return (self.root / "companies" / "c1" / "workspace" / "jobs"
                / self.task.id)

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    def ctx(self, owner: str) -> ToolContext:
        return ToolContext(
            role="Programmer", company_id="c1", bus=self.bus, tasks=self.store,
            state=_Stub(), meter=None, current_task_id=self.task.id,
            current_subtask_id=self.subs[owner].id, turn_written_paths=set(),
        )

    def hand_off(self, owner: str) -> tuple[dict[str, Any], set]:
        """Run the auto hand-off for the piece, and report what it said."""
        from agentkernel import tools

        sent = mock.MagicMock()
        sent.fn = mock.AsyncMock(return_value={"sent": True})
        ctx = self.ctx(owner)
        rel = f"jobs/{self.task.id}/{owner}"

        async def _run() -> dict[str, Any]:
            with mock.patch.object(tools, "_send_message", sent):
                return await tools._auto_hand_off_to_qc(ctx, self.subs[owner],
                                                       rel)

        loop = asyncio.new_event_loop()
        try:
            result = loop.run_until_complete(_run())
        finally:
            loop.close()
        return result, set(getattr(ctx, "turn_draft_rejected", set()) or set())


class TestAPieceIsNotHeldHostageToAnotherFile(unittest.TestCase):
    """The hand-over is refused for the PIECE's own problems, and no others."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _Harness(self.tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self.tmp.cleanup()

    def test_a_dead_rule_in_the_stylesheet_does_not_refuse_the_script(self) -> None:
        result, _rejected = self.h.hand_off("app.js")
        self.assertEqual(
            list(result.get("inconsistent") or []), [],
            "the script piece owns app.js; the dead rules are in "
            "styles.css, which its piece had already passed. The hand-over "
            "must not be refused over a file this piece does not own -- the "
            "live job sat in qc_review for an hour and shipped nothing.",
        )
        self.assertTrue(
            result.get("handed"),
            "the script piece's own file is fine: it must reach the reviewer, "
            "who is the judge of the set and has the whole package.",
        )

    def test_the_worker_may_not_rewrite_a_file_it_does_not_own(self) -> None:
        """A piece owns its files, even in the write-once exception."""
        _result, rejected = self.h.hand_off("styles.css")
        self.assertIn(
            f"jobs/{self.h.task.id}/styles.css", rejected,
            "the piece that owns the stylesheet may rewrite it: the "
            "kernel rejected that draft, and a fix-with-feedback loop is "
            "the ONE exception to write-once-per-turn.",
        )
        self.assertNotIn(
            f"jobs/{self.h.task.id}/index.html", rejected,
            "the page belongs to another piece. The live job's script "
            "worker rewrote the page and made the set disagreeer.",
        )
        self.assertNotIn(
            f"jobs/{self.h.task.id}/app.js", rejected,
            "the script belongs to another piece.",
        )

    def test_the_piece_that_owns_the_set_is_still_refused(self) -> None:
        """The piece that ships the set is answerable for the set."""
        result, _rejected = self.h.hand_off("*")
        problems = list(result.get("inconsistent") or [])
        self.assertEqual(
            len(problems), 2,
            "the piece that owns the FOLDER owns the whole set, so the "
            "set's dead rules are its problems -- that is the rule "
            "v2.2.68 was written for, and it must survive.",
        )


class TestTheSetDecisionAnswersForThePiece(unittest.TestCase):
    """The ONE decision is made for the PIECE -- so it answers for the piece.

    The live job was refused TWICE for the same defect, on two doors: the
    kernel's automatic hand-off, and the worker's own ``send_message`` to
    the QC. The second door asks the same question through
    ``set_completion_action``, and that decision has to answer for the
    piece too.
    """

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _Harness(self.tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self.tmp.cleanup()

    def _action(self, owner: str) -> tuple[str, list[str]]:
        from agentkernel.tools import set_completion_action

        sub = self.h.subs[owner]
        return set_completion_action(
            "c1", self.h.task.id, sub.spec, tasks=self.h.store,
            subtask_id=sub.id)

    def test_the_script_piece_is_not_told_about_the_stylesheet(self) -> None:
        action, items = self._action("app.js")
        self.assertEqual(
            (action, items), ("ok", []),
            "the set decision is made for the PIECE, so it must answer "
            "about the piece's own files. The live job was refused here "
            "for ever over a stylesheet the script's worker did not own.",
        )

    def test_the_piece_that_owns_the_set_is_still_told(self) -> None:
        action, items = self._action("*")
        self.assertEqual(
            action, "inconsistent",
            "the piece that owns the FOLDER owns the whole set, so the "
            "set's dead rules are its problems -- that rule must survive.",
        )
        self.assertEqual(len(items), 2)


if __name__ == "__main__":
    unittest.main()
