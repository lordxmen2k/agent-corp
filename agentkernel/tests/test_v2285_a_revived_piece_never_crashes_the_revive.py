"""A REVIVED PIECE NEVER CRASHES THE REVIVE. (v2.2.285)

Live proof -- the customer's own job, the LumiGreet job (``8d350c8a``).

One piece of that job -- ``f128b7ae`` -- has a SPEC THAT IS A STRING. It
is the model's own sentence, stored where a spec belongs::

    URGENT - the manifest still on disk is the OLD rejected revision.
    Overwrite it now with write_file(...)

The resume reads every piece's spec to work out which files the job
still OWES, and it read it like this::

    (getattr(sub, "spec", None) or {}).get("output_path")

A string has no ``.get``. So the read raised::

    AttributeError: 'str' object has no attribute 'get'

and the WHOLE REVIVE died -- every piece of every job in that company
stopped being revived. The exception was swallowed one level up, so the
customer's resume returned "resumed: true" and NOTHING HAPPENED. The
job sat with all 28 of its files on disk and could not be finished.

The reader that never raises already existed -- ``paths.piece_spec``
(v2.2.266) -- and this call site had simply never been moved onto it.

These checks fail on the old tree, on the ASSERTION and not on an
import.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agentkernel import tools  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


class _Ctx:
    """The little the revive reads off the context."""

    def __init__(self, company_id: str) -> None:
        self.company_id = company_id


#: The live piece's spec, verbatim in shape: the model's own sentence.
THE_STRING_SPEC = (
    "URGENT - the manifest still on disk is the OLD rejected revision. "
    "Overwrite it now with write_file(path=\"frontend/public/manifest.webmanifest\")."
)


class TestARevivedPieceNeverCrashesTheRevive(unittest.TestCase):
    """One bad record must not close a door for the customer."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.store = TaskStore(self.root / "tasks.json")
        self.bus.set_task_store(self.store)
        self.task = Task.new("job", spec={"brief": "the brief"},
                             created_by="OWNER")
        self.store.save(self.task)
        self.task_id = self.task.id
        self.company_id = "co-test"
        # The reviewer judged this file, and the file on disk is still
        # the rejected bytes -- so the rejection is still owed.
        self._real_hash = tools._file_content_hash
        tools._file_content_hash = lambda *a, **k: "the-rejected-bytes"

    def tearDown(self) -> None:
        tools._file_content_hash = self._real_hash
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        self.tmp.cleanup()

    # -- helpers ----------------------------------------------------------

    def _piece(self, piece_id: str, title: str, path: str,
               spec: object, created_at: float) -> Subtask:
        sub = Subtask.new(
            parent_id=self.task_id,
            assigned_to="Programmer",
            title=title,
            spec=spec,  # type: ignore[arg-type]
            final=True,
        )
        sub.id = piece_id
        sub.created_at = created_at
        sub.deliverable_path = path
        sub.last_verdict = "fail"
        sub.qc_file_hash = "the-rejected-bytes"
        sub.state = SubtaskState.SUPERSEDED
        self.store.save_subtask(sub)
        return sub

    # -- the check --------------------------------------------------------

    def test_a_string_spec_does_not_kill_the_revive(self) -> None:
        """The piece with the string spec is read; the others still are."""
        base = "jobs/%s/" % self.task_id
        # The bad one comes FIRST: the old reader died on it and never
        # reached the second one.
        self._piece("bad-1", "the manifest",
                    base + "frontend/public/manifest.webmanifest",
                    THE_STRING_SPEC, 1000.0)
        self._piece("good-1", "the home page", base + "frontend/index.html",
                    {"output_path": base + "frontend/index.html"}, 2000.0)

        try:
            revived = self.bus._revive_the_pieces_the_job_still_owes(
                _Ctx(self.company_id), self.task_id, self.store)
        except Exception as exc:  # noqa: BLE001
            self.fail(
                "the revive died on a piece whose spec is a string "
                "(%s: %s) -- one bad record must not stop the job from "
                "being resumed" % (type(exc).__name__, exc))
            return

        self.assertEqual(
            2, revived,
            "both pieces are still owed (the reviewer rejected the file "
            "and the bytes on disk are still the rejected ones), so both "
            "must come back -- the string spec must not cost the job "
            "the other piece")

    def test_the_string_spec_piece_is_revived_too(self) -> None:
        """A piece with a string spec is still a piece the job owes."""
        base = "jobs/%s/" % self.task_id
        sub = self._piece("bad-1", "the manifest",
                          base + "frontend/public/manifest.webmanifest",
                          THE_STRING_SPEC, 1000.0)

        try:
            revived = self.bus._revive_the_pieces_the_job_still_owes(
                _Ctx(self.company_id), self.task_id, self.store)
        except Exception as exc:  # noqa: BLE001
            self.fail("the revive died on a string spec: %s: %s"
                      % (type(exc).__name__, exc))
            return

        self.assertEqual(1, revived,
                         "the piece owns a file by its deliverable path, "
                         "so the job still owes it")
        after = self.store.get_subtask(sub.id)
        self.assertEqual(SubtaskState.FAILED, after.state,
                         "the piece comes back to life as FAILED, so the "
                         "planner replaces it")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
